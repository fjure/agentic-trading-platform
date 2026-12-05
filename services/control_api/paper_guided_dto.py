"""Closed public transport for the guided Paper request family."""

import json
from functools import cache
from pathlib import Path

from jsonschema import Draft202012Validator
from pydantic import RootModel

from services.control_api.paper_commands import PaperCommandError
from services.control_api.retrospective_dto import FORMATS

BASIS_ROUTE = "/api/v1/paper/order-preview-basis"
PREVIEW_ROUTE = "/api/v1/paper/order-previews"
CONFIRM_ROUTE = "/api/v1/paper/guided-order-requests"
BASIS_MODEL = "PaperLimitPreviewBasisV1"
PREVIEW_REQUEST = "PaperLimitPreviewRequestV1"
PREVIEW_MODEL = "PaperLimitPreviewV1"
CONFIRM_REQUEST = "PaperGuidedLimitOrderRequestV1"

_SCHEMA = (
    Path(__file__).resolve().parents[2] / "contracts/schemas/investment-experience-v1.schema.json"
)
_CODES = {
    401: "SESSION_REQUIRED",
    403: "REQUEST_FORBIDDEN",
    404: "RESOURCE_NOT_FOUND",
    409: "VERSION_CONFLICT",
    422: "INVALID_REQUEST",
    429: "CAPABILITY_UNAVAILABLE",
    503: "CAPABILITY_UNAVAILABLE",
}
_CONFLICTS = frozenset(
    {
        "CONTEXT_MISMATCH",
        "IDEMPOTENCY_CONFLICT",
        "PREVIEW_CONSUMED",
        "PREVIEW_EXPIRED",
        "RISK_PRECHECK_BLOCKED",
        "RISK_PRECHECK_UNAVAILABLE",
        "SNAPSHOT_INCONSISTENT",
        "STALE_EVIDENCE",
        "STRATEGY_INELIGIBLE",
        "VERSION_CONFLICT",
    }
)
RELAY_ERROR_CODES = frozenset(_CODES.values()) | _CONFLICTS
RELAY_ERROR_STATUSES = frozenset(_CODES) | {400}


class GuidedBody(RootModel[dict]):
    pass


class GuidedPaperError(PaperCommandError):
    def __init__(self, status, code):
        super().__init__(status, "TEMPORARILY_UNAVAILABLE")
        self.code = code if code in RELAY_ERROR_CODES else "CAPABILITY_UNAVAILABLE"


def guided_path(path):
    return path in {PREVIEW_ROUTE, CONFIRM_ROUTE, BASIS_ROUTE} or path.startswith(BASIS_ROUTE + "/")


@cache
def _document():
    return json.loads(_SCHEMA.read_text(encoding="utf-8"))


@cache
def _validator(model):
    return Draft202012Validator(
        {"$ref": f"#/components/schemas/{model}", "components": _document()["components"]},
        format_checker=FORMATS,
    )


def validate(model, value):
    if not isinstance(value, dict) or not _validator(model).is_valid(value):
        raise ValueError(f"Invalid guided Paper {model}")
    return value


def public_problem(status, code, trace):
    status = 422 if status == 400 else status
    status = status if status in _CODES else 503
    if status != 409 or code not in _CONFLICTS:
        code = _CODES[status]
    return status, {
        "type": "urn:atl:experience:" + code.lower(),
        "title": "Paper-Anfrage nicht verfügbar",
        "status": status,
        "code": code,
        "traceId": trace,
    }
