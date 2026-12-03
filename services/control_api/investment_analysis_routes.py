"""Session-bound portfolio analysis and deterministic findings routes."""

import re
from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from packages.domain.models import utc_string
from services.control_api.auth import AuthDenied
from services.control_api.investment_portfolio import NAMESPACES, fingerprint, project
from services.control_api.investment_preferences_routes import ContextReference, _Closed

ANALYSES_PATH = "/api/v1/experience/portfolio-analyses"
INSIGHTS_PATH = "/api/v1/experience/insights"
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_MAX_ANALYSIS_POSITIONS = 20
_PROBLEMS = {
    401: ("SESSION_REQUIRED", "Lokale Sitzung erforderlich"),
    403: ("REQUEST_FORBIDDEN", "Anfrage abgelehnt"),
    404: ("RESOURCE_NOT_FOUND", "Portfolioanalyse oder Quelle nicht verfügbar"),
    409: ("VERSION_CONFLICT", "Der Portfolio-Datenstand hat sich geändert"),
    422: ("INVALID_REQUEST", "Ungültige Portfolioanalyse-Anfrage"),
    429: ("CAPABILITY_UNAVAILABLE", "Zu viele Anfragen"),
    503: ("CAPABILITY_UNAVAILABLE", "Portfolioanalyse derzeit nicht verfügbar"),
}


class AnalysisRequest(_Closed):
    contextReference: ContextReference
    snapshotId: Annotated[str, Field(min_length=1, max_length=128, pattern=_ID.pattern)]
    expectedSnapshotVersion: Annotated[int, Field(ge=1, le=2**63 - 1)]


def analysis_path(path: str) -> bool:
    return path in {INSIGHTS_PATH, ANALYSES_PATH} or path.startswith(ANALYSES_PATH + "/")


def analysis_problem(status: int, code: str, trace: str) -> JSONResponse:
    status = 422 if status == 400 else status
    status = status if status in _PROBLEMS else 503
    default_code, title = _PROBLEMS[status]
    public_code = (
        "IDEMPOTENCY_CONFLICT" if status == 409 and code == "IDEMPOTENCY_CONFLICT" else default_code
    )
    return JSONResponse(
        {
            "type": f"urn:atl:experience:{public_code.lower()}",
            "title": title,
            "status": status,
            "code": public_code,
            "traceId": trace,
        },
        status_code=status,
        media_type="application/problem+json",
    )


def _insight_query(request: Request):
    items = request.query_params.multi_items()
    query = dict(items)
    context, demo_id, snapshot_id = (
        query.get(key) for key in ("context", "demoRunId", "snapshotId")
    )
    if (
        len(items) != len(query)
        or query.keys() - {"context", "demoRunId", "snapshotId"}
        or context not in NAMESPACES
        or (context == "DEMO") != (demo_id is not None)
        or (demo_id is not None and not _ID.fullmatch(demo_id))
        or snapshot_id is None
        or not _ID.fullmatch(snapshot_id)
    ):
        raise AuthDenied(422, "INVALID_REQUEST")
    return context, demo_id, snapshot_id


def register_analysis_routes(app, *, store, read_source, body_reader, key_reader, explanation):
    from services.control_api.investment_analysis_store import AnalysisStoreError
    from services.control_api.investment_insights import build_insights

    def require_store():
        if store is None:
            raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")

    def view(context, demo_id, snapshot_id, actor, trace, expected=None):
        try:
            source = read_source(context, demo_id, actor, trace)
        except LookupError:
            raise AuthDenied(404, "RESOURCE_NOT_FOUND") from None
        projected, _, count = project(source, context, demo_id, 0, _MAX_ANALYSIS_POSITIONS)
        if projected["snapshotId"] != snapshot_id or (
            expected is not None and projected["snapshotVersion"] != expected
        ):
            raise AuthDenied(409, "VERSION_CONFLICT")
        if count is not None and count > _MAX_ANALYSIS_POSITIONS:
            projected["positions"] = None
        return projected

    @app.get(INSIGHTS_PATH, operation_id="getInvestmentInsights")
    async def insights(request: Request):
        context, demo_id, snapshot_id = _insight_query(request)
        current = await run_in_threadpool(
            view,
            context,
            demo_id,
            snapshot_id,
            request.state.actor_id,
            request.state.trace_id,
        )
        return JSONResponse(build_insights(current))

    @app.post(ANALYSES_PATH, operation_id="createInvestmentPortfolioAnalysis")
    async def create(request: Request):
        if request.query_params:
            raise AuthDenied(422, "INVALID_REQUEST")
        require_store()
        key = key_reader(request)
        payload = await body_reader(request, AnalysisRequest)
        reference = payload["contextReference"]
        if reference.get("demoRunId") is None:
            reference.pop("demoRunId", None)
        actor, trace = request.state.actor_id, request.state.trace_id
        request_hash = fingerprint(payload)
        try:
            previous = await run_in_threadpool(store.replay, actor, key, request_hash)
            if previous is not None:
                return JSONResponse(previous, status_code=201)
            try:
                current = await run_in_threadpool(
                    view,
                    reference["context"],
                    reference.get("demoRunId"),
                    payload["snapshotId"],
                    actor,
                    trace,
                    payload["expectedSnapshotVersion"],
                )
            except AuthDenied as error:
                if error.status == 409:
                    previous = await run_in_threadpool(store.replay, actor, key, request_hash)
                    if previous is not None:
                        return JSONResponse(previous, status_code=201)
                raise
            report = build_insights(current)
            proposal = {
                "schemaVersion": "1",
                "analysisId": f"analysis:{uuid4()}",
                "version": 1,
                "contextReference": report["contextReference"],
                "snapshotId": report["snapshotId"],
                "snapshotVersion": report["snapshotVersion"],
                "methodVersion": report["methodVersion"],
                "createdAt": utc_string(datetime.now(UTC)),
                "insights": report["insights"],
                "sourceReferences": current["sourceReferences"],
                "traceId": trace,
                "externalExplanationAvailability": "REQUIRES_DECISION"
                if explanation
                else "UNAVAILABLE",
                "reasonCodes": [
                    "PROCESSING_GRANT_REQUIRED" if explanation else "CAPABILITY_UNAVAILABLE"
                ],
            }
            accepted = await run_in_threadpool(store.create, actor, key, request_hash, proposal)
        except AnalysisStoreError as error:
            return analysis_problem(error.status, error.code, trace)
        return JSONResponse(accepted, status_code=201)

    @app.get(ANALYSES_PATH + "/{analysisId}", operation_id="getInvestmentPortfolioAnalysis")
    async def read_analysis(request: Request, analysisId: str):
        if request.query_params or not _ID.fullmatch(analysisId):
            raise AuthDenied(422, "INVALID_REQUEST")
        require_store()
        try:
            result = await run_in_threadpool(store.read, request.state.actor_id, analysisId)
        except AnalysisStoreError as error:
            return analysis_problem(error.status, error.code, request.state.trace_id)
        if result is None:
            raise AuthDenied(404, "RESOURCE_NOT_FOUND")
        return JSONResponse(result)
