"""Only portable deterministic findings cross the authenticated Research relay."""

PURPOSE = "PORTFOLIO_EXPLANATION_V1"
PROJECTOR = "portfolio-explanation-projector-v1"
_CODES = {
    "CASH_OBSERVED": {"AVAILABLE", "STALE"},
    "EXPOSURE_OBSERVED": {"AVAILABLE", "STALE"},
    "VALUATION_COMPLETE": {"AVAILABLE"},
    "CONCENTRATION_OBSERVED": {"AVAILABLE", "STALE"},
    "VALUATION_NOT_AVAILABLE": {"UNAVAILABLE"},
    "PERFORMANCE_HISTORY_NOT_AVAILABLE": {"UNAVAILABLE"},
    "STALE_EVIDENCE": {"STALE"},
    "RECONCILIATION_REQUIRED": {"UNAVAILABLE"},
    "QUALITY_CURRENT": {"AVAILABLE"},
}
_PREVIEW = "createPortfolioProcessingPreview"
_DECIDE = "decidePortfolioProcessing"


def requires_projection(operation, payload):
    return operation == _PREVIEW or (operation == _DECIDE and payload["action"] == "SEND")


def subject(analysis, *, include_projection):
    revision = analysis["version"]
    result = {"version": revision}
    if not include_projection:
        return result
    findings = []
    for insight in analysis["insights"]:
        availability = insight["availability"]
        code = next(
            (code for code in insight["reasonCodes"] if availability in _CODES.get(code, ())),
            None,
        )
        if code is not None:
            findings.append(
                {
                    "findingReference": {
                        "kind": "PORTFOLIO_ANALYSIS",
                        "id": insight["insightId"],
                        "version": revision,
                    },
                    "code": code,
                    "availability": insight["availability"],
                    "unit": "NONE",
                    "value": None,
                }
            )
    result["projection"] = {
        "purpose": PURPOSE,
        "projectorVersion": PROJECTOR,
        "schemaVersion": "1",
        "methodVersion": analysis["methodVersion"],
        "findings": findings,
    }
    return result
