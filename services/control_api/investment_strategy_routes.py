"""Authenticated strategy register, stored evidence and explicit Paper check."""

import re
from datetime import UTC, datetime

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from packages.backtesting.investment_strategy_catalog import StrategyCatalog
from packages.backtesting.jobs import BacktestError
from packages.backtesting.strategies import StrategyVersionUnavailable
from packages.domain.models import utc_string
from services.control_api.auth import AuthDenied
from services.control_api.investment_portfolio import NAMESPACES, fingerprint
from services.control_api.investment_portfolio_routes import PortfolioPages, _query

STRATEGIES_PATH = "/api/v1/experience/strategies"
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_SYMBOL = re.compile(r"[A-Za-z0-9._:-]{1,32}")
_VERSION = re.compile(r"[1-9][0-9]{0,15}")
_PROBLEMS = {
    401: ("SESSION_REQUIRED", "Lokale Sitzung erforderlich"),
    403: ("REQUEST_FORBIDDEN", "Anfrage abgelehnt"),
    404: ("RESOURCE_NOT_FOUND", "Strategieversion nicht verfügbar"),
    409: ("CURSOR_EXPIRED", "Das Register wurde geändert. Bitte neu laden."),
    422: ("INVALID_REQUEST", "Ungültige Strategieanfrage"),
    429: ("CAPABILITY_UNAVAILABLE", "Zu viele Anfragen"),
    503: ("CAPABILITY_UNAVAILABLE", "Strategieregister derzeit nicht verfügbar"),
}


def strategy_path(path: str) -> bool:
    return path == STRATEGIES_PATH or path.startswith(STRATEGIES_PATH + "/")


def strategy_problem(status: int, trace: str) -> JSONResponse:
    status = 422 if status == 400 else status
    status = status if status in _PROBLEMS else 503
    code, title = _PROBLEMS[status]
    return JSONResponse(
        {
            "type": f"urn:atl:experience:{code.lower()}",
            "title": title,
            "status": status,
            "code": code,
            "traceId": trace,
        },
        status_code=status,
        media_type="application/problem+json",
    )


def _detail_query(request, strategy_id, raw_version):
    items = request.query_params.multi_items()
    query = dict(items)
    instrument, evidence_id = query.get("instrument"), query.get("evidenceId")
    if (
        len(items) != len(query)
        or query.keys() - {"instrument", "evidenceId"}
        or not _ID.fullmatch(strategy_id)
        or strategy_id in {".", ".."}
        or not _VERSION.fullmatch(raw_version)
        or (instrument is None) != (evidence_id is None)
        or (instrument is not None and not _SYMBOL.fullmatch(instrument))
        or (evidence_id is not None and not _ID.fullmatch(evidence_id))
    ):
        raise AuthDenied(422, "INVALID_REQUEST")
    return int(raw_version), instrument, evidence_id


def _report_reference(row):
    return {"kind": "REPORT", "id": row["reportId"], "version": row["resultVersion"]}


def register_strategy_routes(app, *, demo, paper, evidence_reader):
    from services.control_api.investment_strategy_eligibility import (
        check_strategy_paper_eligibility,
    )

    catalogue = StrategyCatalog()
    pages = PortfolioPages()

    @app.get(STRATEGIES_PATH, operation_id="listInvestmentStrategies")
    async def list_strategies(request: Request):
        context, demo_id, limit, cursor = _query(request)
        actor = request.state.actor_id
        reference = {"context": context, "namespace": NAMESPACES[context]}
        if demo_id is not None:
            if demo is None:
                raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
            try:
                run = await run_in_threadpool(demo.get_run, demo_id, actor=actor)
            except AuthDenied as error:
                if error.status in (400, 404):
                    raise AuthDenied(404, "RESOURCE_NOT_FOUND") from None
                raise
            if run is None or run.get("runId") != demo_id:
                raise AuthDenied(404, "RESOURCE_NOT_FOUND")
            reference["demoRunId"] = demo_id
        binding = (actor, context, demo_id, limit)
        offset, expected = pages.read(binding, cursor) if cursor is not None else (0, None)
        observed = utc_string(datetime.now(UTC))
        items = await run_in_threadpool(catalogue.list, observed)
        digest = fingerprint(
            [
                reference,
                [{k: v for k, v in row.items() if k != "observedAt"} for row in items],
            ]
        )
        if expected is not None and (expected != digest or offset >= len(items)):
            raise AuthDenied(409, "CURSOR_EXPIRED")
        next_offset = offset + limit
        return JSONResponse(
            {
                "schemaVersion": "1",
                "observedAt": observed,
                "snapshotId": "strategies:" + digest,
                "contextReference": reference,
                "items": items[offset:next_offset],
                "nextCursor": pages.cursor(binding, next_offset, digest)
                if next_offset < len(items)
                else None,
            }
        )

    @app.get(STRATEGIES_PATH + "/{id}/versions/{version}", operation_id="getInvestmentStrategy")
    async def strategy_details(request: Request, id: str, version: str):
        strategy_version, instrument, evidence_id = _detail_query(request, id, version)
        trace = request.state.trace_id
        try:
            view = await run_in_threadpool(
                catalogue.read,
                id,
                strategy_version,
                utc_string(datetime.now(UTC)),
            )
        except StrategyVersionUnavailable:
            raise AuthDenied(404, "RESOURCE_NOT_FOUND") from None
        try:
            if evidence_reader is None:
                raise BacktestError(503, "UNAVAILABLE")
            rows = await run_in_threadpool(
                evidence_reader,
                id,
                strategy_version,
                actor=request.state.actor_id,
                scope=request.state.quant_scope,
                trace=trace,
            )
            view["evidenceAvailability"] = "AVAILABLE"
        except BacktestError:
            rows = []
            view["evidenceAvailability"] = "UNAVAILABLE"
        view["historicalEvidence"] = rows
        view["resultReferences"] = [_report_reference(row) for row in rows if row["reportId"]]
        if instrument is not None:
            matches = [
                _report_reference(row)
                for row in rows
                if row["resultId"] == evidence_id
                and row["reportId"] is not None
                and row["instrument"] == instrument
                and row["status"] == "COMPLETE"
            ]
            proof = (
                matches[0] if len(matches) == 1 and view["researchStatus"] == "AVAILABLE" else None
            )
            eligibility, check = await run_in_threadpool(
                check_strategy_paper_eligibility,
                paper,
                strategy_id=id,
                version=strategy_version,
                symbol=instrument,
                registered_symbols=tuple(view["instrumentReferences"]),
                evidence=proof,
                trace_id=trace,
            )
            if view["evidenceAvailability"] == "UNAVAILABLE":
                check["status"] = "UNAVAILABLE"
                check["reasonCodes"] = ["CAPABILITY_UNAVAILABLE"]
            view["paperEligibility"] = eligibility
            view["paperCheck"] = check
            if eligibility is not None:
                view["allowedActions"].append(
                    {
                        "kind": "PREPARE_PAPER_ORDER",
                        "resource": {"kind": "STRATEGY", "id": id, "version": strategy_version},
                        "reasonCodes": [],
                    }
                )
        return JSONResponse(view)
