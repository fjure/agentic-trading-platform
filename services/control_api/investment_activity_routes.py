"""Read-only activity over explicitly chosen existing sources."""

import json
import re
from datetime import UTC, datetime

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from packages.domain.models import utc_string
from services.control_api.agent_research_routes import (
    RESEARCH_ACTIVITY,
    AgentResearchError,
    _validator,
)
from services.control_api.auth import AuthDenied
from services.control_api.investment_analysis_store import AnalysisStoreError
from services.control_api.investment_portfolio import NAMESPACES, fingerprint
from services.control_api.investment_preferences_store import PreferencesError
from services.control_api.investment_task_routes import _TaskPages
from services.control_api.paper_commands import PaperCommandError

ACTIVITY_PATH = "/api/v1/experience/activity"
ACTIVITY_KINDS = frozenset(
    {
        "ANALYSIS",
        "RUN",
        "REPORT",
        "PAPER_OPERATION",
        "ORDER",
        "FILL",
        "RECONCILIATION",
        "CONTROL",
        "PREFERENCES",
    }
)
_PAPER_KINDS = ("PAPER_OPERATION", "ORDER", "FILL", "RECONCILIATION", "CONTROL")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_LIMIT = re.compile(r"[1-9][0-9]?|100")
_CURSOR = re.compile(r"[A-Za-z0-9_-]{1,1024}")
_UTC = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", re.ASCII)
_PROBLEMS = {
    401: "SESSION_REQUIRED",
    403: "REQUEST_FORBIDDEN",
    404: "RESOURCE_NOT_FOUND",
    409: "CURSOR_EXPIRED",
    422: "INVALID_REQUEST",
    429: "CAPABILITY_UNAVAILABLE",
    503: "CAPABILITY_UNAVAILABLE",
}


def activity_problem(status, trace):
    status = 422 if status == 400 else status
    status = status if status in _PROBLEMS else 503
    code = _PROBLEMS[status]
    return JSONResponse(
        {
            "type": f"urn:atl:experience:{code.lower()}",
            "title": "Aktivitätsquelle nicht verfügbar",
            "status": status,
            "code": code,
            "traceId": trace,
        },
        status_code=status,
        media_type="application/problem+json",
    )


def _stamp(value):
    if not isinstance(value, str) or not _UTC.fullmatch(value):
        raise ValueError("activity time")
    return datetime.fromisoformat(value)


def _query(request):
    items = request.query_params.multi_items()
    values = dict(items)
    context, demo, kind, cursor = (
        values.get(key) for key in ("context", "demoRunId", "kind", "cursor")
    )
    limit = values.get("limit", "20")
    if (
        len(items) != len(values)
        or values.keys() - {"context", "demoRunId", "kind", "cursor", "limit", "from", "to"}
        or context not in {*NAMESPACES, "RESEARCH"}
        or (context == "DEMO") != (demo is not None)
        or (demo is not None and not _ID.fullmatch(demo))
        or (kind is not None and kind not in ACTIVITY_KINDS)
        or (cursor is not None and not _CURSOR.fullmatch(cursor))
        or not _LIMIT.fullmatch(limit)
    ):
        raise AuthDenied(422, "INVALID_REQUEST")
    try:
        since = _stamp(values["from"]) if "from" in values else None
        until = _stamp(values["to"]) if "to" in values else None
        if since is not None and until is not None and since >= until:
            raise ValueError("activity range")
    except ValueError as exc:
        raise AuthDenied(422, "INVALID_REQUEST") from exc
    return context, demo, kind, int(limit), since, until, cursor


def _coverage(kind, availability="AVAILABLE", reason=None):
    return {
        "sourceKind": kind,
        "availability": availability,
        "reasonCodes": [reason] if reason else [],
    }


def _key(row):
    return _stamp(row["occurredAt"]), row["activityId"]


def _in_range(row, since, until, before):
    point = _key(row)
    return (
        (since is None or point[0] >= since)
        and point[0] < until
        and (before is None or point < before)
    )


def _activity(identifier, when, context, kind, title, source, status, actor, action=None):
    return {
        "activityId": identifier,
        "occurredAt": when,
        "contextReference": context,
        "kind": kind,
        "title": title,
        "sourceReference": source,
        "reasonCodes": [],
        "sourceStatus": status,
        "actorId": actor,
        "allowedActions": [{"kind": action, "resource": source, "reasonCodes": []}]
        if action
        else [],
    }


def _local(
    analyses, preferences, demo, actor, reference, kind, limit, since, until, before, position
):
    context = reference["context"]
    before = (_stamp(before[0]), before[1]) if before else None
    due = (utc_string(before[0]), before[1]) if before else (utc_string(until), "-")
    rows, coverage = [], []
    watermark = None
    run = None
    if context == "DEMO":
        if demo is None:
            raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
        try:
            run = demo.get_run(reference["demoRunId"], actor=actor)
        except AuthDenied as exc:
            if position:
                raise AuthDenied(409, "CURSOR_EXPIRED") from exc
            raise
        if (
            not run
            or run["runId"] != reference["demoRunId"]
            or run.get("simulationOnly") is not True
        ):
            raise AuthDenied(404, "RESOURCE_NOT_FOUND")
        watermark = fingerprint([run["runId"], run["status"], run["updatedAt"]])
    store = preferences if kind in (None, "ANALYSIS", "PREFERENCES") else None
    marker_args = (
        actor,
        context,
        reference.get("demoRunId"),
        kind,
        utc_string(since) if since else None,
        utc_string(until),
    )
    try:
        local_marker = store.activity_watermark(*marker_args) if store is not None else None
    except PreferencesError as exc:
        raise AuthDenied(409 if position else 503, "CAPABILITY_UNAVAILABLE") from exc
    watermark = fingerprint([watermark, local_marker])
    if position and position["watermark"] != watermark:
        raise AuthDenied(409, "CURSOR_EXPIRED")
    if kind in (None, "ANALYSIS"):
        try:
            if analyses is None:
                raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE")
            data = analyses.list_recent(
                actor,
                context=context,
                demo_run_id=reference.get("demoRunId"),
                after=due,
                limit=limit + 1,
            )
            if any(row["contextReference"] != reference for row in data):
                raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE")
        except AnalysisStoreError as exc:
            if position:
                raise AuthDenied(409, "CURSOR_EXPIRED") from exc
            coverage.append(_coverage("ANALYSIS", "UNAVAILABLE", "CAPABILITY_UNAVAILABLE"))
        else:
            for row in data:
                source = {
                    "kind": "PORTFOLIO_ANALYSIS",
                    "id": row["analysisId"],
                    "version": row["version"],
                }
                item = _activity(
                    row["analysisId"],
                    row["createdAt"],
                    reference,
                    "ANALYSIS",
                    "Lokale Portfolioanalyse gespeichert",
                    source,
                    "COMPLETED",
                    actor,
                    "OPEN_TASK",
                )
                if _in_range(item, since, until, before):
                    rows.append(item)
            coverage.append(_coverage("ANALYSIS"))
    if run and kind in (None, "RUN"):
        source = {"kind": "RUN", "id": run["runId"], "version": None}
        item = _activity(
            "demo:" + run["runId"],
            run["updatedAt"],
            reference,
            "RUN",
            "Gespeicherter Demolauf",
            source,
            run["status"],
            actor,
            "OPEN_RUN",
        )
        if _in_range(item, since, until, before):
            rows.append(item)
        coverage.append(_coverage("RUN"))
    if kind in (None, "PREFERENCES"):
        try:
            if preferences is None:
                raise PreferencesError(503, "CAPABILITY_UNAVAILABLE")
            entries = preferences.list_activity(
                actor,
                context,
                reference.get("demoRunId"),
                since,
                until,
                before,
                limit + 1,
            )
        except PreferencesError as exc:
            if position:
                raise AuthDenied(409, "CURSOR_EXPIRED") from exc
            coverage.append(_coverage("PREFERENCES", "UNAVAILABLE", "CAPABILITY_UNAVAILABLE"))
        else:
            for entry in entries:
                source = {
                    "kind": "EVIDENCE",
                    "id": "investment-preferences",
                    "version": entry["version"],
                }
                event = _activity(
                    entry["id"],
                    utc_string(datetime.fromisoformat(entry["stamp"])),
                    reference,
                    "PREFERENCES",
                    "Anzeigepräferenzen gespeichert",
                    source,
                    "SAVED",
                    actor,
                )
                if _in_range(event, since, until, before):
                    rows.append(event)
            coverage.append(_coverage("PREFERENCES"))
    available_sources = [
        source["sourceKind"] for source in coverage if source["availability"] == "AVAILABLE"
    ]
    if position and position["availableSources"] != available_sources:
        raise AuthDenied(409, "CURSOR_EXPIRED")
    if store is not None:
        try:
            if store.activity_watermark(*marker_args) != local_marker:
                raise AuthDenied(409, "CURSOR_EXPIRED")
        except PreferencesError as exc:
            raise AuthDenied(409 if position else 503, "CAPABILITY_UNAVAILABLE") from exc
    return rows, coverage, {"watermark": watermark, "availableSources": available_sources}


def register_activity_route(app, *, analyses, preferences, demo, paper, agent_research):
    pages = _TaskPages()

    def paper_source(actor, trace, kind, limit, since, until, before, position):
        if kind == "ANALYSIS":
            return [], [_coverage(kind, "UNAVAILABLE", "SOURCE_REVISION_UNAVAILABLE")], None, False
        if kind is not None and kind not in _PAPER_KINDS:
            return [], [_coverage(kind, "NOT_APPLICABLE")], None, False
        relevant = _PAPER_KINDS if kind is None else (kind,)
        if since is not None and since >= until:
            return [], [_coverage(kind, "NOT_APPLICABLE") for kind in relevant], None, False
        try:
            if paper is None:
                raise PaperCommandError(503, "TEMPORARILY_UNAVAILABLE")
            before_at, before_id = before or (None, None)
            result = paper.read_activity(
                actor,
                trace,
                limit=limit,
                kind=kind,
                anchor=utc_string(until),
                since=utc_string(since) if since else None,
                until=utc_string(until),
                before_at=before_at,
                before_id=before_id,
                watermark=position["watermark"] if position else None,
            )
            if result["accountGeneration"] is None:
                raise PaperCommandError(503, "TEMPORARILY_UNAVAILABLE")
        except PaperCommandError as error:
            if position or error.status == 409:
                raise AuthDenied(409, "CURSOR_EXPIRED") from error
            return (
                [],
                [_coverage(kind, "UNAVAILABLE", "CAPABILITY_UNAVAILABLE") for kind in relevant],
                None,
                False,
            )
        state = {"watermark": result["watermark"], "generation": result["accountGeneration"]}
        if position and state != position:
            raise AuthDenied(409, "CURSOR_EXPIRED")
        return result["items"], [_coverage(kind) for kind in relevant], state, result["hasMore"]

    def combined_page(actor, trace, reference, kind, limit, since, until, position):
        before = position["before"] if position else None
        rows, coverage, paper_state, local_state, more = [], [], None, None, False
        context = reference["context"]
        if context == "ALPACA_PAPER" and kind != "PREFERENCES":
            paper_rows, paper_coverage, paper_state, more = paper_source(
                actor,
                trace,
                kind,
                limit,
                since,
                until,
                before,
                position["paper"] if position else None,
            )
            if position and paper_state != position["paper"]:
                raise AuthDenied(409, "CURSOR_EXPIRED")
            rows.extend(paper_rows)
            coverage.extend(paper_coverage)
            if kind is None:
                # Local analysis documents have no verifiable Paper account generation.
                coverage.append(_coverage("ANALYSIS", "UNAVAILABLE", "SOURCE_REVISION_UNAVAILABLE"))
        if context != "ALPACA_PAPER" or kind in (None, "PREFERENCES"):
            local_rows, local_coverage, local_state = _local(
                analyses,
                preferences,
                demo,
                actor,
                reference,
                "PREFERENCES" if context == "ALPACA_PAPER" else kind,
                limit,
                since,
                until,
                before,
                position["local"] if position else None,
            )
            rows.extend(local_rows)
            coverage.extend(local_coverage)
        rows.sort(key=_key, reverse=True)
        next = None
        if rows and (more or len(rows) > limit):
            last = rows[min(len(rows), limit) - 1]
            next = {
                "before": [last["occurredAt"], last["activityId"]],
                "paper": paper_state,
                "local": local_state,
            }
        return rows[:limit], coverage, next

    def research_page(request, kind, limit, since, until, position):
        relevant = ("RUN", "REPORT") if kind is None else (kind,)
        if kind is not None and kind not in {"RUN", "REPORT"}:
            return [], [_coverage(kind, "NOT_APPLICABLE")], None
        if since is not None and since >= until:
            return [], [_coverage(kind, "NOT_APPLICABLE") for kind in relevant], None
        query = {"limit": limit, "to": utc_string(until)}
        if since:
            query["from"] = utc_string(since)
        if kind:
            query["kind"] = kind
        if position:
            query["cursor"] = position
        try:
            if agent_research is None:
                raise AgentResearchError(503, "PROVIDER_UNAVAILABLE")
            status, result = agent_research(
                RESEARCH_ACTIVITY,
                {},
                query,
                None,
                actor=request.state.actor_id,
                key=None,
                trace=request.state.trace_id,
                scope=request.state.agent_research_scope,
            )
            if status != 200:
                raise AgentResearchError(status, result["code"])
        except AgentResearchError as error:
            if position or error.status == 409:
                raise AuthDenied(409, "CURSOR_EXPIRED") from error
            if error.status in (401, 403, 404, 422):
                raise AuthDenied(error.status, error.code) from error
            return (
                [],
                [_coverage(kind, "UNAVAILABLE", "CAPABILITY_UNAVAILABLE") for kind in relevant],
                None,
            )
        return (
            result["items"],
            result.get("coverage", [_coverage(kind) for kind in relevant]),
            result["nextCursor"],
        )

    @app.get(ACTIVITY_PATH, operation_id="listInvestmentActivity")
    async def activity(request: Request):
        context, demo_id, kind, limit, since, until, cursor = _query(request)
        actor, trace, scope = (
            request.state.actor_id,
            request.state.trace_id,
            request.state.agent_research_scope,
        )
        binding = json.dumps(
            [
                actor,
                scope,
                context,
                demo_id,
                kind,
                limit,
                utc_string(since) if since else None,
                utc_string(until) if until else None,
            ],
            separators=(",", ":"),
        ).encode("ascii")
        now = datetime.now(UTC)
        snapshot, opened, expires, position = pages.read(cursor, binding, now)
        until = min(until, _stamp(opened)) if until else _stamp(opened)
        reference = {
            "context": context,
            "namespace": "research" if context == "RESEARCH" else NAMESPACES[context],
        }
        if demo_id:
            reference["demoRunId"] = demo_id
        if context == "RESEARCH":
            rows, coverage, next = await run_in_threadpool(
                research_page, request, kind, limit, since, until, position
            )
        else:
            rows, coverage, next = await run_in_threadpool(
                combined_page, actor, trace, reference, kind, limit, since, until, position
            )
        if not coverage and kind:
            coverage = [_coverage(kind, "NOT_APPLICABLE")]
        result = {
            "schemaVersion": "1",
            "snapshotId": snapshot,
            "observedAt": utc_string(now),
            "contextReference": reference,
            "items": rows,
            "coverage": coverage,
            "nextCursor": pages.cursor(binding, snapshot, opened, expires, next) if next else None,
        }
        if not _validator("InvestmentActivityPageV1").is_valid(result):
            raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
        points = [_key(row) for row in rows]
        if (
            len(rows) > limit
            or len({point[1] for point in points}) != len(rows)
            or points != sorted(points, reverse=True)
            or any(
                row["contextReference"] != reference
                or (kind and row["kind"] != kind)
                or not _in_range(row, since, until, None)
                for row in rows
            )
        ):
            raise AuthDenied(503, "CAPABILITY_UNAVAILABLE")
        return JSONResponse(result)
