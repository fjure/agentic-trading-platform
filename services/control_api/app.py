"""Lokaler HTTP-Transport; der kanonische Vertrag liegt unter contracts/http.

Keine Brokerfactory, Credentials oder implizite Datenbankkonfiguration. Ein Launcher
injiziert Auth und den persistenten Backendport; ohne Backend bleibt alles gesperrt.
"""

from __future__ import annotations

import hmac
import json
import re
import secrets
from typing import Annotated, Literal, Protocol

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from services.control_api.auth import AuthDenied, LocalAuth
from services.control_api.cursors import CursorExpired

_KEY = re.compile(r"[A-Za-z0-9._:-]{16,128}\Z")
_TRACE = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})\Z")
_CODES = frozenset(
    {
        "OK",
        "ABSTAIN_MISSING_EVIDENCE",
        "ABSTAIN_INVALID_RESPONSE",
        "ABSTAIN_UNAVAILABLE",
        "RISK_STALE_MARKET",
        "RISK_SESSION_CLOSED",
        "RISK_POLICY_INCOMPLETE",
        "RISK_LIMIT_EXCEEDED",
        "RISK_CAPABILITY_UNCONFIRMED",
        "RISK_PROPOSAL_EXPIRED",
        "RISK_RECONCILIATION_REQUIRED",
        "MODE_NOT_PAPER",
        "PAUSED_NEW",
        "KILL_SWITCH_ACTIVE",
        "HEALTH_CHECK_FAILED",
        "BROKER_STATUS_UNKNOWN",
        "TEMPORARILY_UNAVAILABLE",
        "VERSION_CONFLICT",
        "PRECONDITION_REQUIRED",
        "IDEMPOTENCY_CONFLICT",
        "CURSOR_EXPIRED",
        "INVALID_REQUEST",
    }
)
Fraction = Annotated[str, Field(pattern=r"^(0(\.[0-9]{1,18})?|1(\.0{1,18})?)$")]
Stamp = Annotated[str, Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")]
Trace = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Reason = Annotated[str, Field(min_length=1, max_length=500)]


class DTO(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Activate(DTO):
    activationCode: Annotated[str, Field(min_length=32, max_length=256)]


class ControlReason(DTO):
    reason: Reason


class SetMode(ControlReason):
    mode: Literal["DISABLED", "REPLAY", "SHADOW", "PAPER"]


class PolicyUpdate(DTO):
    maxPositionsPerInstrument: Annotated[int, Field(ge=1)]
    maxOpenPositions: Annotated[int, Field(ge=1)]
    maxPositionEquityFraction: Fraction
    maxDailyLossFraction: Fraction


class Policy(PolicyUpdate):
    version: Annotated[int, Field(ge=1)]
    simulationOnly: Literal[True]
    effectiveAt: Stamp
    changedAt: Stamp
    changedBy: str
    auditEventId: str


class Mode(DTO):
    mode: Literal["DISABLED", "REPLAY", "SHADOW", "PAPER"]
    pauseNew: bool
    killSwitch: bool
    health: Literal["HEALTHY", "DEGRADED", "UNAVAILABLE"]
    reconciliation: Literal["CURRENT", "PENDING", "MISMATCH"]
    changedAt: Stamp
    traceId: Trace


class RuntimeHealth(DTO):
    status: Literal["HEALTHY", "DEGRADED", "UNAVAILABLE"]
    checks: dict[
        Literal["DATABASE", "BROKER", "MARKET", "DECISION", "EXECUTION", "WATCHDOG"],
        Literal["HEALTHY", "DEGRADED", "UNAVAILABLE"],
    ] = Field(min_length=1)


class Backend(Protocol):
    def read_mode(self, trace_id: str) -> dict: ...
    def read_policy(self) -> tuple[dict, str]: ...
    def mutate(
        self,
        operation: str,
        payload: dict,
        actor_id: str,
        key: str,
        trace_id: str,
        if_match: str | None = None,
    ) -> tuple[int, dict, dict]: ...


def _trace(request: Request) -> str:
    values = request.headers.getlist("traceparent")
    match = _TRACE.fullmatch(values[0]) if len(values) == 1 else None
    if match and match[1] != "0" * 32 and match[2] != "0" * 16:
        return match[1]
    return secrets.token_hex(16)


def problem(status: int, code: str, trace_id: str) -> JSONResponse:
    code = code if code in _CODES else "TEMPORARILY_UNAVAILABLE"
    if not isinstance(trace_id, str) or not re.fullmatch(r"[0-9a-f]{32}", trace_id):
        trace_id = secrets.token_hex(16)
    slug, title = {
        "HEALTH_CHECK_FAILED": ("control-refused", "Control action refused"),
        "KILL_SWITCH_ACTIVE": ("control-refused", "Control action refused"),
        "IDEMPOTENCY_CONFLICT": (
            "idempotency-conflict",
            "Idempotency key reused with different payload",
        ),
        "VERSION_CONFLICT": ("version-conflict", "Policy version conflict"),
        "PRECONDITION_REQUIRED": ("precondition-required", "If-Match required"),
        "TEMPORARILY_UNAVAILABLE": ("temporarily-unavailable", "Dependency unavailable"),
    }.get(code, (code.lower().replace("_", "-"), code.replace("_", " ").capitalize()))
    return JSONResponse(
        {
            "type": "https://agentic-trading-lab.invalid/problems/" + slug,
            "title": title,
            "status": status,
            "code": code,
            "traceId": trace_id,
        },
        status_code=status,
        media_type="application/problem+json",
        headers={"Retry-After": "1"} if status == 503 else None,
    )


def _header(request: Request, name: str) -> str | None:
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise AuthDenied(400, "INVALID_REQUEST")
    return values[0] if values else None


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


async def _body(request: Request, model: type[DTO]) -> dict:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 16384:
            raise AuthDenied(400, "INVALID_REQUEST")
    try:
        data = json.loads(
            body,
            object_pairs_hook=_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
        )
        return model.model_validate(data).model_dump()
    except (ValueError, RecursionError, ValidationError):
        raise AuthDenied(400, "INVALID_REQUEST") from None


def create_app(
    *,
    auth: LocalAuth | None = None,
    backend: Backend | None = None,
    supervisor=None,
    events=None,
    health=None,
    delivery_observer=None,
    demo=None,
    preferences=None,
    fake_portfolio=None,
    investment_analyses=None,
    strategy_evidence=None,
    portfolio_explanation=False,
    setup=None,
    trading_profile=None,
    paper=None,
    research=None,
    backtesting=None,
    readiness=None,
    collection=None,
    quant_lab=None,
    agent_research=None,
    agent_provider_setup=None,
    agent_quant_approval=None,
) -> FastAPI:
    from services.control_api.agent_research_routes import (
        OPERATIONS,
        AgentResearchError,
        agent_research_path,
        agent_research_problem,
        portfolio_research_path,
        register_agent_research_routes,
    )
    from services.control_api.investment_activity_routes import (
        ACTIVITY_PATH,
        activity_problem,
        register_activity_route,
    )
    from services.control_api.investment_analysis_routes import (
        analysis_path,
        analysis_problem,
        register_analysis_routes,
    )
    from services.control_api.investment_portfolio_routes import (
        PORTFOLIO_PATH,
        portfolio_problem,
        portfolio_source_reader,
        register_portfolio_route,
    )
    from services.control_api.investment_preferences_routes import (
        PREFERENCES_PATH,
        preferences_problem,
        register_preferences_routes,
    )
    from services.control_api.investment_strategy_routes import (
        register_strategy_routes,
        strategy_path,
        strategy_problem,
    )
    from services.control_api.investment_task_routes import (
        register_task_routes,
        task_path,
        task_problem,
    )
    from services.control_api.paper_commands import PaperCommandError
    from services.control_api.paper_guided_dto import guided_path
    from services.control_api.paper_guided_routes import guided_problem
    from services.control_api.paper_routes import paper_problem, register_paper_routes
    from services.control_api.quant_lab_routes import (
        quant_lab_path,
        quant_lab_problem,
        register_quant_lab_routes,
    )

    auth = auth if auth is not None else LocalAuth()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    quant_scope_key = secrets.token_bytes(32)
    research_scope_key = secrets.token_bytes(32)

    def public_problem(request, status, code):
        if request.url.path == ACTIVITY_PATH:
            if status == 400 and request.headers.getlist("origin") not in ([], [auth.origin]):
                status = 403
            return activity_problem(status, request.state.trace_id)
        if guided_path(request.url.path):
            origins = request.headers.getlist("origin")
            allowed = ([], [auth.origin]) if request.method in {"GET", "HEAD"} else ([auth.origin],)
            if status == 400 and origins not in allowed:
                status = 403
            return guided_problem(status, code, request.state.trace_id)
        if task_path(request.url.path):
            if status == 400 and request.headers.getlist("origin") not in ([], [auth.origin]):
                status = 403
            return task_problem(status, request.state.trace_id)
        if strategy_path(request.url.path):
            if status == 400 and request.headers.getlist("origin") not in ([], [auth.origin]):
                status = 403
            return strategy_problem(status, request.state.trace_id)
        if analysis_path(request.url.path):
            origins = request.headers.getlist("origin")
            allowed = ([], [auth.origin]) if request.method in {"GET", "HEAD"} else ([auth.origin],)
            if status == 400 and origins not in allowed:
                status = 403
            return analysis_problem(status, code, request.state.trace_id)
        if request.url.path == PORTFOLIO_PATH:
            origins = request.headers.getlist("origin")
            if status == 400 and origins not in ([], [auth.origin]):
                status = 403
            return portfolio_problem(status, request.state.trace_id)
        if request.url.path == PREFERENCES_PATH:
            origins = request.headers.getlist("origin")
            allowed = ([], [auth.origin]) if request.method in {"GET", "HEAD"} else ([auth.origin],)
            if status == 400 and origins not in allowed:
                status = 403
            return preferences_problem(status, code, request.state.trace_id)
        if agent_research_path(request.url.path):
            origins = request.headers.getlist("origin")
            valid_origins = ([], [auth.origin]) if request.method in {"GET", "HEAD"} else (
                [auth.origin],
            )
            if status == 400 and origins not in valid_origins:
                status = 403
            code = {400: "INVALID_REQUEST", 401: "UNAUTHORIZED", 403: "FORBIDDEN",
                    503: "UNAVAILABLE"}.get(status, code)
            operation = next(op for op in OPERATIONS if op.portfolio) if portfolio_research_path(
                request.url.path
            ) else None
            return agent_research_problem(status, code, request.state.trace_id, operation)
        if quant_lab_path(request.url.path):
            if status == 400 and request.headers.getlist("origin") not in ([], [auth.origin]):
                status = 403
            code = {
                400: "INVALID_REQUEST",
                401: "UNAUTHORIZED",
                403: "FORBIDDEN",
                503: "UNAVAILABLE",
            }.get(status, code)
            return quant_lab_problem(status, code, request.state.trace_id)
        if request.url.path.startswith(("/api/v1/research/data-readiness/",
                                        "/api/v1/research/collection/")):
            from services.control_api.readiness_routes import readiness_problem
            if status == 401:
                code = "UNAUTHORIZED"
            elif status == 403 or (
                status == 400 and request.headers.getlist("origin") not in ([], [auth.origin])
            ):
                status, code = 403, "FORBIDDEN"
            elif code == "TEMPORARILY_UNAVAILABLE":
                code = "UNAVAILABLE"
            return readiness_problem(status, code, request.state.trace_id)
        if request.url.path.startswith("/api/v1/research/backtests/"):
            from services.control_api.backtest_routes import backtest_problem
            if status == 401:
                code = "UNAUTHORIZED"
            elif status == 403 or (
                status == 400 and request.headers.getlist("origin") not in ([], [auth.origin])
            ):
                status, code = 403, "FORBIDDEN"
            elif code == "TEMPORARILY_UNAVAILABLE":
                code = "UNAVAILABLE"
            return backtest_problem(status, code, request.state.trace_id)
        if request.url.path.startswith("/api/v1/research/"):
            from services.control_api.research_routes import research_problem
            if status == 401:
                code = "UNAUTHORIZED"
            elif status == 403 or (
                status == 400 and request.headers.getlist("origin") not in ([], [auth.origin])
            ):
                status, code = 403, "FORBIDDEN"
            elif code == "TEMPORARILY_UNAVAILABLE":
                code = "UNAVAILABLE"
            return research_problem(status, code, request.state.trace_id)
        if request.url.path.startswith("/api/v1/paper/"):
            if status == 401:
                code = "AUTHENTICATION_REQUIRED"
            elif status == 400 and request.headers.getlist("origin") not in ([], [auth.origin]):
                status, code = 403, "ORIGIN_REJECTED"
            return paper_problem(status, code, request.state.trace_id)
        return problem(status, code, request.state.trace_id)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        request.state.trace_id = _trace(request)
        try:
            auth.guard(request, write=request.method not in {"GET", "HEAD"})
            operational_probe = (
                request.method == "GET" and request.url.path in {"/health", "/ready"}
            )
            if not operational_probe and (
                request.url.path != "/api/v1/session" or request.method != "POST"
            ):
                token = request.cookies.get("atl_session", "")
                request.state.actor_id = auth.authenticate(token)
                if quant_lab_path(request.url.path) or strategy_path(request.url.path):
                    request.state.quant_scope = hmac.digest(
                        quant_scope_key, token.encode("ascii"), "sha256"
                    ).hex()
                if (agent_research_path(request.url.path) or task_path(request.url.path)
                        or request.url.path == ACTIVITY_PATH):
                    request.state.agent_research_scope = hmac.digest(
                        research_scope_key, token.encode("ascii"), "sha256"
                    ).hex()
            response = await call_next(request)
        except AuthDenied as exc:
            response = public_problem(request, exc.status, exc.code)
        except Exception:
            response = public_problem(request, 503, "TEMPORARILY_UNAVAILABLE")
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        response.headers.setdefault(
            "traceparent", "00-" + request.state.trace_id + "-" + secrets.token_hex(8) + "-00"
        )
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith("/api/v1/research/"):
            return public_problem(request, 400, "INVALID_REQUEST")
        if request.url.path.startswith("/api/v1/paper/"):
            return public_problem(request, 400, "INVALID_REQUEST")
        return problem(exc.status_code, "INVALID_REQUEST", request.state.trace_id)

    @app.exception_handler(CursorExpired)
    async def cursor_error(request: Request, _exc: CursorExpired):
        return problem(410, "CURSOR_EXPIRED", request.state.trace_id)

    @app.exception_handler(PaperCommandError)
    async def paper_command_error(request: Request, exc: PaperCommandError):
        return public_problem(request, exc.status, exc.code)

    def port() -> Backend:
        if backend is None:
            raise AuthDenied(503, "TEMPORARILY_UNAVAILABLE")
        return backend

    async def health_value() -> dict:
        try:
            value = await run_in_threadpool(health) if health is not None else {}
            result = RuntimeHealth.model_validate(value).model_dump()
            if "DATABASE" not in result["checks"]:
                raise ValueError
            return result
        except Exception:
            return {"status": "UNAVAILABLE", "checks": {"DATABASE": "UNAVAILABLE"}}

    @app.get("/health", operation_id="getRuntimeHealth")
    async def runtime_health():
        value = await health_value()
        # This endpoint proves process liveness, never a trading permission.
        return {"status": "HEALTHY", "checks": value["checks"]}

    @app.get("/ready", operation_id="getRuntimeReadiness")
    async def runtime_readiness():
        value = await health_value()
        ready = value["checks"]["DATABASE"] == "HEALTHY"
        return JSONResponse(value, status_code=200 if ready else 503)

    def key(request: Request) -> str:
        value = _header(request, "Idempotency-Key")
        if value is None or not _KEY.fullmatch(value):
            raise AuthDenied(400, "INVALID_REQUEST")
        return value

    portfolio_source = portfolio_source_reader(fake_reader=fake_portfolio, demo=demo, paper=paper)
    register_portfolio_route(app, read=portfolio_source)
    register_strategy_routes(app, demo=demo, paper=paper, evidence_reader=strategy_evidence)
    register_analysis_routes(
        app, store=investment_analyses, read_source=portfolio_source,
        body_reader=_body, key_reader=key, explanation=portfolio_explanation,
    )
    register_task_routes(app, analyses=investment_analyses, agent_research=agent_research)
    register_activity_route(app, analyses=investment_analyses, preferences=preferences, demo=demo,
                            paper=paper, agent_research=agent_research)
    register_preferences_routes(
        app, preferences=preferences, demo=demo, body_reader=_body, key_reader=key,
    )

    @app.post("/api/v1/session", operation_id="activateLocalSession")
    async def activate(request: Request):
        idem = key(request)
        data = await _body(request, Activate)
        token = auth.activate(data["activationCode"], idem)
        response = Response(status_code=204)
        auth.set_cookie(response, token)
        return response

    @app.get("/api/v1/mode", operation_id="getMode")
    async def get_mode(request: Request):
        body = await run_in_threadpool(port().read_mode, request.state.trace_id)
        return JSONResponse(Mode.model_validate(body).model_dump())

    @app.get("/api/v1/risk-policy", operation_id="getRiskPolicy")
    async def get_policy():
        body, etag = await run_in_threadpool(port().read_policy)
        if not re.fullmatch(r'"[A-Za-z0-9._:-]+"', etag):
            raise ValueError("invalid internal etag")
        return JSONResponse(Policy.model_validate(body).model_dump(), headers={"ETag": etag})

    def register(path: str, method: str, operation: str, model: type[DTO]):
        async def mutate(request: Request):
            idem = key(request)
            data = await _body(request, model)
            match = _header(request, "If-Match")
            status, body, headers = await run_in_threadpool(
                port().mutate,
                operation,
                data,
                request.state.actor_id,
                idem,
                request.state.trace_id,
                match,
            )
            if status != 200:
                if status not in {400, 409, 412, 428, 503}:
                    raise ValueError("invalid internal status")
                return problem(
                    status,
                    body.get("code", "TEMPORARILY_UNAVAILABLE"),
                    body.get("traceId", request.state.trace_id),
                )
            result_model = Policy if operation == "updateRiskPolicy" else Mode
            value = result_model.model_validate(body).model_dump()
            safe_headers = {}
            if "ETag" in headers:
                if not re.fullmatch(r'"[A-Za-z0-9._:-]+"', headers["ETag"]):
                    raise ValueError("invalid internal etag")
                safe_headers["ETag"] = headers["ETag"]
            return JSONResponse(value, headers=safe_headers)

        app.add_api_route(path, mutate, methods=[method], operation_id=operation)

    register("/api/v1/mode", "PUT", "setMode", SetMode)
    register("/api/v1/control/pause", "POST", "pauseNewEntries", ControlReason)
    register("/api/v1/control/resume", "POST", "resumeNewEntries", ControlReason)
    register("/api/v1/control/kill", "POST", "activateKillSwitch", ControlReason)
    register("/api/v1/risk-policy", "PUT", "updateRiskPolicy", PolicyUpdate)

    def query(request: Request, name: str) -> str | None:
        values = request.query_params.getlist(name)
        if len(values) > 1:
            raise AuthDenied(400)
        return values[0] if values else None

    def read_port():
        if supervisor is None:
            raise AuthDenied(503, "TEMPORARILY_UNAVAILABLE")
        return supervisor

    @app.get("/api/v1/snapshot", operation_id="getSupervisorSnapshot")
    async def snapshot(request: Request):
        body = await run_in_threadpool(read_port().snapshot, request.state.trace_id)
        return JSONResponse(body)

    @app.get("/api/v1/events", operation_id="streamSupervisorEvents")
    async def stream(request: Request):
        from fastapi.responses import StreamingResponse

        from services.control_api.streaming import event_stream, frame

        if events is None:
            raise AuthDenied(503, "TEMPORARILY_UNAVAILABLE")
        header = _header(request, "Last-Event-ID")
        supplied = query(request, "cursor")
        selected = header if header is not None else supplied
        if selected is not None and not 1 <= len(selected) <= 256:
            raise AuthDenied(400)
        prepared = await run_in_threadpool(events.prepare, selected)
        initial = await run_in_threadpool(events.poll, prepared)
        # Validate framing before opening HTTP 200; no header injection or NaN.
        for item in initial[0]:
            frame(item)
        return StreamingResponse(
            event_stream(
                request,
                events,
                prepared,
                initial,
                auth,
                request.cookies.get("atl_session", ""),
                request.state.trace_id,
                delivery_observer=delivery_observer,
            ),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )

    def register_history(resource: str, operation: str):
        async def page(request: Request):
            supplied = query(request, "cursor")
            if supplied is not None and not 1 <= len(supplied) <= 256:
                raise AuthDenied(400)
            raw_limit = query(request, "limit")
            if raw_limit is not None and (
                not re.fullmatch(r"[0-9]{1,3}", raw_limit) or not 1 <= int(raw_limit) <= 200
            ):
                raise AuthDenied(400)
            trace_filter = query(request, "traceId") if resource == "audit" else None
            if trace_filter is not None and not re.fullmatch(r"[0-9a-f]{32}", trace_filter):
                raise AuthDenied(400)
            body = await run_in_threadpool(
                read_port().page,
                resource,
                supplied,
                int(raw_limit) if raw_limit is not None else 50,
                trace_filter,
            )
            return JSONResponse(body)

        app.add_api_route("/api/v1/" + resource, page, methods=["GET"], operation_id=operation)

    for resource, operation in (
        ("market-states", "listMarketStates"),
        ("decisions", "listDecisions"),
        ("proposals", "listProposals"),
        ("risk-decisions", "listRiskDecisions"),
        ("orders", "listOrders"),
        ("audit", "listAuditEvents"),
        ("runs", "listAgentRuns"),
        ("costs", "listApiCosts"),
    ):
        register_history(resource, operation)
    from services.control_api.extension_routes import register_extensions

    register_extensions(app, body_reader=_body, key_reader=key, demo=demo,
                        setup=setup, trading_profile=trading_profile, paper=paper)
    register_paper_routes(app, paper=paper, body_reader=_body, key_reader=key)
    from services.control_api.research_routes import register_research_routes
    register_research_routes(app, research=research, body_reader=_body, key_reader=key)
    from services.control_api.backtest_routes import register_backtest_routes
    register_backtest_routes(app, backtesting=backtesting, body_reader=_body, key_reader=key)
    register_quant_lab_routes(
        app, handler=quant_lab, body_reader=_body, key_reader=key,
        scope_reader=lambda request: request.state.quant_scope,
    )

    def agent_port(operation, params, query, payload, **authority):
        handler = agent_research
        if (operation.operation_id == "decideAgentQuantApproval"
                and payload["action"] == "APPROVE_AND_START"):
            handler = agent_quant_approval
        if handler is None:
            raise AgentResearchError(503, "PROVIDER_UNAVAILABLE")
        return handler(operation, params, query, payload, **authority)

    register_agent_research_routes(
        app, handler=agent_port, body_reader=_body, key_reader=key,
        scope_reader=lambda request: request.state.agent_research_scope,
        setup_handler=agent_provider_setup,
    )
    from services.control_api.readiness_routes import register_readiness_routes
    register_readiness_routes(app, readiness=readiness, body_reader=_body, key_reader=key)
    from services.control_api.collection_routes import register_collection_routes
    register_collection_routes(app, collection=collection, body_reader=_body, key_reader=key)
    return app


app = create_app()
