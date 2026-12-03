"""Closed projection and explanation wire policy for one portfolio model purpose."""

import json
import re

from .content_policy import safe_result_content

PURPOSE = "PORTFOLIO_EXPLANATION_V1"
DATA_CLASSES = ("MINIMIZED_PORTFOLIO_FINDINGS",)
ENVELOPE = "portfolio-explanation-v1"
PROJECTOR = "portfolio-explanation-projector-v1"
STEP = "portfolio-explanation"
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}", flags=re.ASCII)
_FACTS = {
    "CASH_OBSERVED": "CASH_EVIDENCE",
    "EXPOSURE_OBSERVED": "EXPOSURE_EVIDENCE",
    "CONCENTRATION_OBSERVED": "CONCENTRATION_EVIDENCE",
}
_STATES = {
    "VALUATION_COMPLETE": ("AVAILABLE", "VALUATION_EVIDENCE"),
    "VALUATION_NOT_AVAILABLE": ("UNAVAILABLE", "MISSING_VALUATION"),
    "PERFORMANCE_HISTORY_NOT_AVAILABLE": ("UNAVAILABLE", "MISSING_HISTORY"),
    "STALE_EVIDENCE": ("STALE", "OLDER_EVIDENCE"),
    "RECONCILIATION_REQUIRED": ("UNAVAILABLE", "RECONCILIATION_GAP"),
    "QUALITY_CURRENT": ("AVAILABLE", "QUALITY_EVIDENCE"),
}
_TEMPLATES = _FACTS | {code: item[1] for code, item in _STATES.items()}

INSTRUCTIONS = (
    "Wähle und ordne höchstens sechs der freigegebenen Portfolio-Befunde für eine "
    "kurze Erklärung. Gib ausschließlich die strukturierte Auswahl im Antwortschema aus. "
    "Verwende nur die wörtliche findingReference.id und die passende Vorlage dieses Befunds. "
    "Die Befunde enthalten nur Status und Herkunft. Erzeuge keine Zahlen, Prognosen, "
    "Handlungs- oder Kaufempfehlungen. "
    "CASH_OBSERVED=CASH_EVIDENCE; EXPOSURE_OBSERVED=EXPOSURE_EVIDENCE; "
    "CONCENTRATION_OBSERVED=CONCENTRATION_EVIDENCE; VALUATION_COMPLETE=VALUATION_EVIDENCE; "
    "VALUATION_NOT_AVAILABLE=MISSING_VALUATION; PERFORMANCE_HISTORY_NOT_AVAILABLE=MISSING_HISTORY; "
    "STALE_EVIDENCE=OLDER_EVIDENCE; RECONCILIATION_REQUIRED=RECONCILIATION_GAP; "
    "QUALITY_CURRENT=QUALITY_EVIDENCE."
)
SCHEMA_JSON = json.dumps({
    "type": "object",
    "additionalProperties": False,
    "required": ["schemaVersion", "explanations"],
    "properties": {
        "schemaVersion": {"type": "string", "enum": ["1"]},
        "explanations": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["findingId", "template"],
                "properties": {
                    "findingId": {"type": "string", "maxLength": 128},
                    "template": {"type": "string", "enum": sorted(_TEMPLATES.values())},
                },
            },
        },
    },
}, separators=(",", ":"), ensure_ascii=False)


def _unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate explanation field")
    return result


def _identity(value):
    return type(value) is str and _ID.fullmatch(value) is not None and safe_result_content(value)


def _positive_revision(value):
    return type(value) is int and 1 <= value <= 2**53 - 1


def _finding(value):
    if type(value) is not dict or value.keys() != {
        "findingReference", "code", "availability", "unit", "value",
    }:
        return None
    reference = value["findingReference"]
    if (
        type(reference) is not dict or reference.keys() != {"kind", "id", "version"}
        or reference["kind"] != "PORTFOLIO_ANALYSIS"
        or not _identity(reference["id"]) or not _positive_revision(reference["version"])
    ):
        return None
    code, availability, unit, amount = (
        value["code"], value["availability"], value["unit"], value["value"],
    )
    if type(code) is not str or unit != "NONE" or amount is not None:
        return None
    if code in _FACTS:
        template = _FACTS[code]
        if availability not in ("AVAILABLE", "STALE"):
            return None
    elif code in _STATES:
        expected_status, template = _STATES[code]
        if availability != expected_status:
            return None
    else:
        return None
    return reference["id"], template, reference["version"]


def _manifest(content):
    if type(content) is not bytes or not 1 <= len(content) <= 16384:
        return None
    try:
        value = json.loads(content.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return None
    if (
        type(value) is not dict or value.keys() != {
            "purpose", "projectorVersion", "schemaVersion", "methodVersion", "findings",
        }
        or value["purpose"] != PURPOSE or value["projectorVersion"] != PROJECTOR
        or value["schemaVersion"] != "1" or not _identity(value["methodVersion"])
        or type(value["findings"]) is not list or not 1 <= len(value["findings"]) <= 30
    ):
        return None
    templates, revision = {}, None
    for raw in value["findings"]:
        finding = _finding(raw)
        if finding is None:
            return None
        finding_id, template, version = finding
        if finding_id in templates or revision not in (None, version):
            return None
        templates[finding_id] = template
        revision = version
    return templates


def valid_projection(content: bytes, classes: tuple[str, ...] | None = None) -> bool:
    """Validate only deterministic, bounded evidence and never rewrite consented bytes."""
    return (classes in (None, DATA_CLASSES)) and _manifest(content) is not None


def valid_result(output: object, projection: bytes) -> bool:
    """Accept exact references and their fixed templates; no generated free text."""
    return _valid_bound_result(output, _manifest(projection))


def result_validator(projection: bytes):
    """Retain only the approved IDs/templates after bytes leave the supervisor."""
    templates = _manifest(projection)
    return lambda output: _valid_bound_result(output, templates)


def _valid_bound_result(output, templates):
    if (
        templates is None or type(output) is not dict
        or output.keys() != {"schemaVersion", "explanations"}
        or output["schemaVersion"] != "1"
        or type(output["explanations"]) is not list or not 1 <= len(output["explanations"]) <= 6
    ):
        return False
    seen = set()
    for item in output["explanations"]:
        if type(item) is not dict or item.keys() != {"findingId", "template"}:
            return False
        finding_id = item["findingId"]
        if (
            not _identity(finding_id) or finding_id in seen
            or finding_id not in templates or templates[finding_id] != item["template"]
        ):
            return False
        seen.add(finding_id)
    return True
