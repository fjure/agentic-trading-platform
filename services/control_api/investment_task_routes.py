"""Read-only Investment Experience routes over existing owned task sources."""

import base64
import binascii
import hmac
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from packages.domain.models import utc_string
from services.control_api.agent_research_routes import OPERATIONS, AgentResearchError
from services.control_api.auth import AuthDenied
from services.control_api.investment_analysis_store import AnalysisStoreError
from services.control_api.investment_portfolio import NAMESPACES
from services.control_api.investment_task_projection import (
    RESEARCH_CONTEXT,
    local_analysis,
    research_run,
)

TASK_PATH = "/api/v1/experience/tasks"
_LIST_RUNS = next(op for op in OPERATIONS if op.operation_id == "listResearchAgentRuns")
_GET_RUN = next(op for op in OPERATIONS if op.operation_id == "getAgentRun")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_LIMIT = re.compile(r"[1-9][0-9]?|100")
_CURSOR = re.compile(r"[A-Za-z0-9_-]{1,1024}")
_PROBLEMS = {
    401: ("SESSION_REQUIRED", "Lokale Sitzung erforderlich"),
    403: ("REQUEST_FORBIDDEN", "Anfrage abgelehnt"),
    404: ("RESOURCE_NOT_FOUND", "Auftrag nicht verfügbar"),
    409: ("CURSOR_EXPIRED", "Bitte Aufgabenliste neu laden"),
    422: ("INVALID_REQUEST", "Ungültige Auftragsanfrage"),
    429: ("CAPABILITY_UNAVAILABLE", "Zu viele Anfragen"),
    503: ("CAPABILITY_UNAVAILABLE", "Aufgabenquelle derzeit nicht verfügbar"),
}


def task_path(path):
    return path == TASK_PATH or path.startswith(TASK_PATH + "/")


def task_problem(status, trace):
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


def _context(request, *, listing):
    items = request.query_params.multi_items()
    query = dict(items)
    allowed = {"context", "demoRunId"} | ({"cursor", "limit"} if listing else set())
    context, demo = query.get("context"), query.get("demoRunId")
    limit, cursor = query.get("limit", "20"), query.get("cursor")
    if (
        len(items) != len(query)
        or query.keys() - allowed
        or (context not in {*NAMESPACES, "RESEARCH"} and (listing or context is not None))
        or (context == "DEMO") != (demo is not None)
        or (demo is not None and not _ID.fullmatch(demo))
        or not _LIMIT.fullmatch(limit)
        or (cursor is not None and not _CURSOR.fullmatch(cursor))
    ):
        raise AuthDenied(422, "INVALID_REQUEST")
    return context, demo, int(limit), cursor


def _context_reference(context, demo):
    if context == "RESEARCH":
        return RESEARCH_CONTEXT
    reference = {"context": context, "namespace": NAMESPACES[context]}
    if demo is not None:
        reference["demoRunId"] = demo
    return reference


class _TaskPages:
    def __init__(self):
        self._key = secrets.token_bytes(32)

    def _signature(self, binding, payload):
        return hmac.digest(self._key, binding + b"\x00" + payload, "sha256")

    def cursor(self, binding, snapshot, opened, expires, position):
        payload = json.dumps([snapshot, opened, expires, position], separators=(",", ":")).encode(
            "ascii"
        )
        return (
            base64.urlsafe_b64encode(payload + self._signature(binding, payload))
            .decode()
            .rstrip("=")
        )

    def read(self, token, binding, now):
        if token is None:
            return (
                str(uuid4()),
                utc_string(now),
                int((now + timedelta(minutes=5)).timestamp()),
                None,
            )
        try:
            value = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            payload, signature = value[:-32], value[-32:]
            if base64.urlsafe_b64encode(value).decode().rstrip(
                "="
            ) != token or not hmac.compare_digest(signature, self._signature(binding, payload)):
                raise ValueError
            snapshot, opened, expires, position = json.loads(payload)
            if expires <= now.timestamp():
                raise ValueError
        except (ValueError, TypeError, binascii.Error) as exc:
            raise AuthDenied(409, "CURSOR_EXPIRED") from exc
        return snapshot, opened, expires, position


def register_task_routes(app, *, analyses, agent_research):
    pages = _TaskPages()

    def research(request, operation, *, params=None, query=None):
        if agent_research is None:
            raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
        try:
            status, value = agent_research(
                operation,
                params or {},
                query or {},
                None,
                actor=request.state.actor_id,
                key=None,
                trace=request.state.trace_id,
                scope=request.state.agent_research_scope,
            )
        except AgentResearchError as exc:
            raise AuthDenied(exc.status, exc.code) from exc
        if status != 200:
            raise AuthDenied(status, value["code"])
        return value

    def analysis(request, method, *args, **kwargs):
        if analyses is None:
            raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
        try:
            return getattr(analyses, method)(request.state.actor_id, *args, **kwargs)
        except AnalysisStoreError as exc:
            raise AuthDenied(exc.status, exc.code) from exc

    @app.get(TASK_PATH, operation_id="listInvestmentTasks")
    async def list_tasks(request: Request):
        context, demo, limit, cursor = _context(request, listing=True)
        binding = json.dumps(
            [request.state.actor_id, request.state.agent_research_scope, context, demo, limit],
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("ascii")
        now = datetime.now(UTC)
        observed = utc_string(now)
        snapshot, opened, expires, position = pages.read(cursor, binding, now)
        reference = _context_reference(context, demo)
        if context == "RESEARCH":
            query = {"limit": limit, **({"cursor": position} if position else {})}
            data = await run_in_threadpool(research, request, _LIST_RUNS, query=query)
            data_rows = data["items"]
            next_position = data.get("nextCursor")
            project = research_run
        else:
            data = await run_in_threadpool(
                analysis,
                request,
                "list_recent",
                context=context,
                demo_run_id=demo,
                after=tuple(position) if position else None,
                limit=limit + 1,
            )
            data_rows = data[:limit]
            if any(row["contextReference"] != reference for row in data_rows):
                raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
            next_position = (
                [data[limit - 1]["createdAt"], data[limit - 1]["analysisId"]]
                if len(data) > limit
                else None
            )
            project = local_analysis
        if cursor and any(
            datetime.fromisoformat(row["createdAt"]) > datetime.fromisoformat(opened)
            for row in data_rows
        ):
            raise AuthDenied(409, "CURSOR_EXPIRED")
        return JSONResponse(
            {
                "schemaVersion": "1",
                "snapshotId": snapshot,
                "observedAt": observed,
                "contextReference": reference,
                "items": [project(row, observed) for row in data_rows],
                "nextCursor": pages.cursor(binding, snapshot, opened, expires, next_position)
                if next_position
                else None,
            }
        )

    @app.get(TASK_PATH + "/{taskId}", operation_id="getInvestmentTask")
    async def get_task(request: Request, taskId: str):
        context, demo, _, _ = _context(request, listing=False)
        if not _ID.fullmatch(taskId):
            raise AuthDenied(422, "INVALID_REQUEST")
        observed = utc_string(datetime.now(UTC))
        if taskId.startswith("analysis:") and context != "RESEARCH":
            row = await run_in_threadpool(analysis, request, "read", taskId)
            if (
                row is not None
                and row["analysisId"] == taskId
                and (
                    context is None or row["contextReference"] == _context_reference(context, demo)
                )
            ):
                return JSONResponse(local_analysis(row, observed))
        elif context in {None, "RESEARCH"}:
            try:
                run_id = str(UUID(taskId))
            except ValueError:
                run_id = None
            if run_id == taskId:
                row = await run_in_threadpool(research, request, _GET_RUN, params={"id": run_id})
                if row["runId"] == run_id:
                    return JSONResponse(research_run(row, observed))
        raise AuthDenied(404, "RESOURCE_NOT_FOUND")
