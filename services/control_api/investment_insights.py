"""Deterministic observations of a single, already projected ledger snapshot."""

from copy import deepcopy
from decimal import ROUND_HALF_EVEN, Decimal, localcontext

from services.control_api.investment_portfolio import fingerprint

METHOD_VERSION = "portfolio-insights-v1"
_WEIGHT_METHOD = "verified-invested-market-value-v1"
_WEIGHT_FRACTION = Decimal("0.000000000000000001")
_MAX_WEIGHT_POSITIONS = 19
_VALUATION_MISSING = "VALUATION_NOT_AVAILABLE"
_HISTORICAL_METRICS = ("dailyReturn", "totalReturn", "drawdown")


def _refs(*groups: list[dict]) -> list[dict]:
    indexed = {}
    for group in groups:
        for ref in group:
            indexed.setdefault((ref["kind"], ref["id"], ref["version"]), ref)
    return list(indexed.values())[:100]


def _finding(
    view: dict,
    name: str,
    title: str,
    explanation: str,
    availability: str,
    reason_codes: list[str],
    *,
    metrics: tuple[dict, ...] = (),
    refs: list[dict] | None = None,
    limitations: tuple[str, ...] = (),
    method: str = METHOD_VERSION,
) -> dict:
    snapshot_ref = {
        "kind": "SNAPSHOT",
        "id": view["snapshotId"],
        "version": view["portfolioLedgerVersion"],
    }
    refs = _refs(
        [snapshot_ref],
        view["sourceReferences"],
        refs or [],
        *(metric["sourceReferences"] for metric in metrics),
    )
    return {
        "insightId": "insight:" + fingerprint([view["snapshotId"], method, name]),
        "methodVersion": method,
        "title": title,
        "explanation": explanation,
        "availability": availability,
        "reasonCodes": list(dict.fromkeys(reason_codes))[:32],
        "periodStart": None,
        "periodEnd": view["asOf"],
        "metrics": deepcopy(list(metrics)),
        "inputReferences": refs,
        "limitations": list(limitations),
        "allowedActions": [
            {
                "kind": "OPEN_PORTFOLIO",
                "resource": snapshot_ref,
                "reasonCodes": [],
            }
        ],
    }


def _quality(view: dict) -> dict:
    status, code, explanation = {
        "CURRENT": ("AVAILABLE", "QUALITY_CURRENT", "Der Ledger meldet einen bestätigten Stand."),
        "STALE": ("STALE", "STALE_EVIDENCE", "Die vorhandenen Belege sind veraltet."),
        "INCONSISTENT": (
            "UNAVAILABLE",
            "SNAPSHOT_INCONSISTENT",
            "Die Quellrevisionen stimmen nicht überein.",
        ),
        "UNAVAILABLE": (
            "UNAVAILABLE",
            "LEDGER_NOT_PREPARED",
            "Für diesen Abruf fehlt eine belegte Finanzbasis.",
        ),
    }[view["quality"]]
    reasons = list(view["blockers"])
    if view["quality"] != "UNAVAILABLE" or not reasons:
        reasons.insert(0, code)
    limitation = "Der Bewertungsstand stammt aus dem Ledger. Der Abruf ist keine neue Bewertung."
    if view["reconciliation"] == "REQUIRED":
        reasons.append("RECONCILIATION_REQUIRED")
        limitation += " Der Brokerabgleich ist offen."
    return _finding(
        view,
        "quality",
        "Datenqualität",
        explanation,
        status,
        reasons,
        limitations=(limitation,),
    )


def _balances(view: dict) -> tuple[dict, ...]:
    definitions = (
        (
            "cash",
            "Bestätigtes Cash",
            "CASH_OBSERVED",
            "Cash aus dem gewählten Ledger. Offene Verpflichtungen wurden hier nicht abgezogen.",
        ),
        (
            "exposure",
            "Bestätigtes Exposure",
            "EXPOSURE_OBSERVED",
            "Exposure laut Ledger. Daraus folgt keine Aussage über künftige Verluste.",
        ),
    )
    findings = []
    for name, title, code, explanation in definitions:
        metric = view["metrics"][name]
        status = metric["availability"]
        reason_codes = list(metric["reasonCodes"])
        if metric["value"] is not None:
            reason_codes.insert(0, code)
        findings.append(
            _finding(
                view,
                name,
                title,
                explanation
                if status != "UNAVAILABLE"
                else "Für diese Kennzahl fehlt ein belegter USD-Wert.",
                status,
                reason_codes,
                metrics=(metric,),
            )
        )
    return tuple(findings)


def _performance(view: dict) -> dict:
    metrics = tuple(view["metrics"][name] for name in _HISTORICAL_METRICS)
    if all(metric["availability"] == "AVAILABLE" for metric in metrics):
        return _finding(
            view,
            "history",
            "Historische Performance",
            "Renditen und Drawdown aus den belegten Zeitreihen der gewählten Quelle.",
            "AVAILABLE",
            [],
            metrics=metrics,
        )
    return _finding(
        view,
        "history",
        "Historische Performance",
        "Die Quelle belegt Tagesrendite, Gesamtrendite und Drawdown nicht vollständig.",
        "UNAVAILABLE",
        ["PERFORMANCE_HISTORY_NOT_AVAILABLE"],
        metrics=metrics,
        limitations=(
            "Aus Beständen, aktuellen Kursen oder fehlenden Flüssen entsteht keine Zeitreihe.",
        ),
    )


def _bound_usd(metric: dict, view: dict, ledger: set[tuple]) -> bool:
    refs = {
        (ref["id"], ref["version"]) for ref in metric["sourceReferences"] if ref["kind"] == "LEDGER"
    }
    return (
        metric["availability"] == "AVAILABLE"
        and metric["currency"] == metric["unit"] == "USD"
        and metric["value"] is not None
        and metric["asOf"] == view["asOf"]
        and bool(refs)
        and refs == ledger
        and "nativeAmount" not in metric
    )


def _ratio(numerator: Decimal, denominator: Decimal, as_of: str, refs: list[dict]) -> dict:
    with localcontext() as ctx:
        ctx.prec = 80
        value = (numerator / denominator).quantize(_WEIGHT_FRACTION, rounding=ROUND_HALF_EVEN)
    return {
        "unit": "RATIO",
        "currency": "USD",
        "availability": "AVAILABLE",
        "value": format(value.normalize(), "f"),
        "reasonCodes": [],
        "asOf": as_of,
        "methodVersion": _WEIGHT_METHOD,
        "sourceReferences": refs,
    }


def _weights(view: dict) -> tuple[dict, ...]:
    unavailable = _finding(
        view,
        "weights",
        "Positionsgewichte und Konzentration",
        "Für eine zuverlässige Gewichtung fehlen belegte Werte aller Positionen oder der Nenner.",
        "UNAVAILABLE",
        [_VALUATION_MISSING],
        limitations=(
            "Erforderlich sind zeitgleiche USD-Marktwerte und ein positiver Gesamtmarktwert.",
        ),
        method=_WEIGHT_METHOD,
    )
    positions = view["positions"]
    denominator_metric = view["metrics"]["marketValue"]
    ledger = {
        (ref["id"], ref["version"])
        for ref in view["sourceReferences"]
        if ref["kind"] == "LEDGER" and ref["version"] == view["portfolioLedgerVersion"]
    }
    if (
        view["quality"] != "CURRENT"
        or view["asOf"] is None
        or not ledger
        or not positions
        or len(positions) > _MAX_WEIGHT_POSITIONS
        or not _bound_usd(denominator_metric, view, ledger)
    ):
        return (unavailable,)

    valued = []
    seen_positions = set()
    for position in positions:
        market = position["marketValue"]
        source_refs = [
            ref
            for ref in market["sourceReferences"]
            if ref["kind"] == "POSITION"
            and ref["version"] == position["ledgerVersion"]
            and ref in position["sourceReferences"]
        ]
        if len(source_refs) != 1 or not _bound_usd(market, view, ledger):
            return (unavailable,)
        position_id = source_refs[0]["id"]
        if position_id in seen_positions:
            return (unavailable,)
        seen_positions.add(position_id)
        valued.append((position, market, Decimal(market["value"]), source_refs))
    denominator = Decimal(denominator_metric["value"])
    with localcontext() as ctx:
        ctx.prec = 80
        total = sum(amount for _, _, amount, _ in valued)
    if denominator <= 0 or denominator != total or any(amount < 0 for _, _, amount, _ in valued):
        return (unavailable,)

    limitations = ("Nenner ist der USD-Marktwert aller gehaltenen Positionen ohne Cash.",)
    largest = max(amount for _, _, amount, _ in valued)
    all_refs = _refs(view["sourceReferences"], *(entry[3] for entry in valued))
    aggregate = _finding(
        view,
        "weights",
        "Größtes Positionsgewicht",
        "Der größte Anteil ergibt sich aus der höchsten Positionsbewertung geteilt durch den "
        "Gesamtmarktwert. Ein Anteil von 1 entspricht 100 Prozent.",
        "AVAILABLE",
        ["CONCENTRATION_OBSERVED", "VALUATION_COMPLETE"],
        metrics=(_ratio(largest, denominator, view["asOf"], all_refs), denominator_metric),
        method=_WEIGHT_METHOD,
        limitations=limitations,
    )
    detailed = []
    for position, market, numerator, source_refs in valued:
        symbol = position["instrument"]
        refs = _refs(view["sourceReferences"], source_refs)
        detailed.append(
            _finding(
                view,
                "weight:" + source_refs[0]["id"],
                f"Positionsgewicht · {symbol}",
                "Positionsmarktwert geteilt durch den belegten Gesamtmarktwert.",
                "AVAILABLE",
                ["CONCENTRATION_OBSERVED"],
                metrics=(
                    _ratio(numerator, denominator, view["asOf"], refs),
                    market,
                    denominator_metric,
                ),
                method=_WEIGHT_METHOD,
                limitations=limitations,
            )
        )
    return (aggregate, *detailed)


def build_insights(view: dict) -> dict:
    """Use the complete projected position set, or an explicit unknown set on overflow."""
    findings = [_quality(view), *_balances(view), *_weights(view), _performance(view)]
    if view["positions"] is not None and len(view["positions"]) >= 2:
        findings.append(
            _finding(
                view,
                "holdings-overlap",
                "Mögliche Überschneidungen",
                "Überlappen die zugrunde liegenden Anlagen? Ohne belegte Fondsbestände bleibt "
                "das eine offene Forschungsfrage.",
                "UNAVAILABLE",
                ["METHOD_INPUTS_UNAVAILABLE"],
                limitations=(
                    "Keine Aufschlüsselung, Gewichtung oder Quote ohne passende Holdingsdaten.",
                ),
            )
        )
    return {
        "schemaVersion": "1",
        "contextReference": deepcopy(view["contextReference"]),
        "snapshotId": view["snapshotId"],
        "snapshotVersion": view["snapshotVersion"],
        "observedAt": view["observedAt"],
        "methodVersion": METHOD_VERSION,
        "insights": findings,
    }
