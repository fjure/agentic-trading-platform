"""Private fixed Paper command backend, reachable only on the control network."""

from __future__ import annotations

import secrets
import threading
import time
from typing import Annotated, Literal

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from packages.backtesting.jobs import BacktestError
from services.control_api import paper_dto as dto
from services.control_api import paper_guided_dto as guided_dto
from services.control_api.app import _body, _trace
from services.control_api.auth import AuthDenied
from services.control_api.investment_strategy_evidence import HISTORY_PATH, read_strategy_evidence
from services.control_api.paper_commands import PaperCommandError, PaperCommands
from services.control_api.paper_dto import DTO, Trace, Version, identity
from services.control_api.quant_lab_dto import HEX, SCOPE_HEADER
from services.control_api.quant_lab_routes import (
    quant_lab_path,
    quant_lab_problem,
    register_quant_lab_routes,
    service_handler,
)

from .common import write_status
from .paper import check_identity


class Context(DTO):
    actorId: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,255}$")]
    key: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{16,128}$")]
    traceId: Trace


class Command(Context):
    operation: Literal[
        "VERIFY_CONNECTION",
        "PREPARE_LEDGER",
        "START",
        "PAUSE",
        "STOP",
        "KILL",
        "PLACE_LIMIT_ORDER",
        "CANCEL_ORDER",
    ]
    payload: dict
    orderId: str | None


class RotationComplete(DTO):
    generation: Version


class ProfileContext(Context):
    payload: dict


class GuidedBasisContext(DTO):
    actorId: Literal["local-operator"]
    symbol: Literal["SPY", "QQQ"]
    traceId: Trace


_ActivityStamp = Annotated[str, Field(
    pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z$",
)]


class PaperActivityContext(DTO):
    actorId: Literal["local-operator"]
    traceId: Trace
    limit: Annotated[int, Field(ge=1, le=100)]
    kind: Literal["PAPER_OPERATION", "ORDER", "FILL", "RECONCILIATION", "CONTROL"] | None = None
    anchor: _ActivityStamp
    since: _ActivityStamp | None = None
    until: _ActivityStamp | None = None
    before_at: _ActivityStamp | None = None
    before_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")] | None = None
    watermark: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


def create_private_paper_app(commands, *, research=None, backtesting=None, readiness=None,
                             collection=None, quant_lab=None, guided=None, activity=None):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False)

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        headers = request.scope.get("headers", ())
        hosts = [value for key, value in headers if key.lower() == b"host"]
        if hosts != [b"paper-api:8012"] or any(
            key.lower() in {b"origin", b"forwarded"} or key.lower().startswith(b"x-forwarded-")
            for key, _ in headers
        ):
            if quant_lab_path(request.url.path):
                return quant_lab_problem(403, "FORBIDDEN", _trace(request))
            return JSONResponse({"code": "INVALID_REQUEST"}, status_code=400)
        try:
            request.state.trace_id = _trace(request)
            request.state.actor_id = "local-operator"
            response = await call_next(request)
        except Exception:
            if quant_lab_path(request.url.path):
                response = quant_lab_problem(503, "UNAVAILABLE", request.state.trace_id)
            else:
                response = JSONResponse({"code": "TEMPORARILY_UNAVAILABLE"}, status_code=503)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(PaperCommandError)
    async def command_error(_request, error):
        return JSONResponse({"code": error.code}, status_code=error.status)

    @app.exception_handler(AuthDenied)
    async def invalid_body(_request, _error):
        return JSONResponse({"code": "INVALID_REQUEST"}, status_code=400)

    @app.exception_handler(ValueError)
    async def invalid_value(_request, _error):
        return JSONResponse({"code": "INVALID_REQUEST"}, status_code=400)

    @app.exception_handler(HTTPException)
    async def missing(_request, _error):
        return JSONResponse({"code": "INVALID_REQUEST"}, status_code=400)

    @app.get("/status")
    async def status(request: Request):
        import re

        trace = request.query_params.get("trace", "")
        if not re.fullmatch(r"[0-9a-f]{32}", trace):
            raise ValueError()
        return await run_in_threadpool(commands.read_status, trace)

    @app.get("/snapshot")
    async def snapshot(request: Request):
        values = dto.read_query(request.query_params.multi_items(), private=True)
        return await run_in_threadpool(commands.read_snapshot, values["trace"])

    @app.get("/investment-portfolio")
    async def investment_portfolio(request: Request):
        values = dto.read_query(request.query_params.multi_items(), private=True)
        return await run_in_threadpool(commands.read_investment_portfolio, values["trace"])

    def add_page(resource):
        async def page(request: Request):
            values = dto.read_query(request.query_params.multi_items(), private=True, paged=True)
            return await run_in_threadpool(getattr(commands, "read_" + resource),
                                          values["limit"], values["cursor"], values["trace"])

        app.add_api_route("/" + resource, page, methods=["GET"])

    for resource in ("orders", "fills", "operations"):
        add_page(resource)

    @app.get("/traces/{trace_id}")
    async def trace_view(request: Request, trace_id: str):
        dto.read_query(request.query_params.multi_items())
        dto.read_query([("trace", trace_id)], private=True)
        return await run_in_threadpool(commands.read_trace, trace_id)

    @app.get("/operations/{operation_id}")
    async def operation(request: Request, operation_id: str):
        identity(operation_id)
        if guided is not None:
            try:
                value = await run_in_threadpool(
                    guided.store.read_operation, request.state.actor_id, request.state.trace_id,
                    operation_id,
                )
            except guided_dto.GuidedPaperError as error:
                if error.status == 404:
                    raise PaperCommandError(404, "OPERATION_NOT_FOUND") from error
                raise
            if value is not None:
                return value
        return await run_in_threadpool(commands.read_operation, operation_id, secrets.token_hex(16))

    @app.post("/guided/basis")
    async def guided_basis(request: Request):
        value = await _body(request, GuidedBasisContext)
        if guided is None:
            raise guided_dto.GuidedPaperError(503, "CAPABILITY_UNAVAILABLE")
        return await run_in_threadpool(
            guided.read_basis, value["actorId"], value["traceId"], value["symbol"],
        )

    @app.post("/investment-activity")
    async def activity_projection(request: Request):
        from services.runtime.paper_activity import PaperActivityError

        values = await _body(request, PaperActivityContext)
        if activity is None:
            raise PaperCommandError(503, "TEMPORARILY_UNAVAILABLE")
        actor, trace = values.pop("actorId"), values.pop("traceId")
        try:
            return await run_in_threadpool(activity.read, actor, trace, **values)
        except PaperActivityError as error:
            if error.status == 409:
                raise PaperCommandError(409, "VERSION_CONFLICT") from error
            raise PaperCommandError(400, "INVALID_REQUEST") from error

    async def guided_command(request, command, model):
        body = await _body(request, ProfileContext)
        if body["actorId"] != request.state.actor_id:
            raise guided_dto.GuidedPaperError(403, "REQUEST_FORBIDDEN")
        if guided is None:
            raise guided_dto.GuidedPaperError(503, "CAPABILITY_UNAVAILABLE")
        try:
            payload = guided_dto.validate(model, body["payload"])
        except ValueError as error:
            raise guided_dto.GuidedPaperError(422, "INVALID_REQUEST") from error
        return await run_in_threadpool(
            command, body["actorId"], body["key"], body["traceId"], payload,
        )

    @app.post("/guided/previews")
    async def guided_preview(request: Request):
        return await guided_command(
            request, guided.preview if guided else None, guided_dto.PREVIEW_REQUEST,
        )

    @app.post("/guided/confirm")
    async def guided_confirm(request: Request):
        return await guided_command(
            request, guided.confirm if guided else None, guided_dto.CONFIRM_REQUEST,
        )

    @app.get("/trading-profile")
    async def profile(request: Request):
        import re

        trace = request.query_params.get("trace", "")
        if not re.fullmatch(r"[0-9a-f]{32}", trace):
            raise ValueError()
        return await run_in_threadpool(commands.read_profile, trace)

    @app.put("/trading-profile")
    async def save_profile(request: Request):
        value = await _body(request, ProfileContext)
        return await run_in_threadpool(commands.save_profile, value["payload"], value["actorId"],
                                       value["key"], value["traceId"])

    @app.post("/commands")
    async def enqueue(request: Request):
        value = await _body(request, Command)
        result = await run_in_threadpool(
            commands.enqueue,
            value["operation"],
            value["payload"],
            value["actorId"],
            value["key"],
            value["traceId"],
            value["orderId"],
        )
        return JSONResponse(result, status_code=202)

    @app.post("/rotation/begin")
    async def rotation_begin(request: Request):
        value = await _body(request, Context)
        generation = await run_in_threadpool(
            commands.rotation_begin,
            value["actorId"],
            value["key"],
            value["traceId"],
        )
        return {"generation": generation}

    @app.post("/rotation/complete")
    async def rotation_complete(request: Request):
        value = await _body(request, RotationComplete)
        return {
            "completed": await run_in_threadpool(commands.rotation_complete, value["generation"])
        }

    from services.control_api.research_routes import register_research_routes
    def research_key(request):
        values = request.headers.getlist("idempotency-key")
        import re
        if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9._:-]{16,128}", values[0]):
            raise ValueError("INVALID_REQUEST")
        return values[0]
    register_research_routes(app, research=research, body_reader=_body, key_reader=research_key)
    from services.control_api.backtest_routes import register_backtest_routes
    register_backtest_routes(app, backtesting=backtesting, body_reader=_body,
                             key_reader=research_key)

    def quant_scope(request):
        if "cookie" in request.headers or "authorization" in request.headers:
            return None
        values = request.headers.getlist(SCOPE_HEADER)
        return values[0] if len(values) == 1 else None

    @app.get(HISTORY_PATH)
    async def strategy_evidence(request: Request):
        trace = request.state.trace_id
        scope = quant_scope(request)
        if scope is None or not HEX.fullmatch(scope):
            return quant_lab_problem(403, "FORBIDDEN", trace)
        pairs = request.query_params.multi_items()
        query = dict(pairs)
        if len(pairs) != 2 or set(query) != {"strategyId", "version"}:
            return quant_lab_problem(400, "INVALID_REQUEST", trace)
        version = query["version"]
        if not (version.isascii() and version.isdecimal() and 1 <= len(version) <= 16):
            return quant_lab_problem(400, "INVALID_REQUEST", trace)
        if quant_lab is None:
            return quant_lab_problem(503, "UNAVAILABLE", trace)
        try:
            return await run_in_threadpool(
                read_strategy_evidence, quant_lab.storage, query["strategyId"], int(version),
                actor=request.state.actor_id,
            )
        except BacktestError as error:
            return quant_lab_problem(error.status, error.code, trace)

    register_quant_lab_routes(
        app, handler=service_handler(quant_lab), body_reader=_body, key_reader=research_key,
        scope_reader=quant_scope,
    )
    from services.control_api.readiness_routes import register_readiness_routes
    register_readiness_routes(app, readiness=readiness, body_reader=_body, key_reader=research_key)
    from services.control_api.collection_routes import register_collection_routes
    register_collection_routes(app, collection=collection, body_reader=_body,
                               key_reader=research_key)
    return app


def run_private_paper_api(engine):
    import uvicorn

    commands = PaperCommands(engine)
    from services.control_api.research_service import ResearchService
    from services.runtime.config import database_engine
    from services.runtime.paper_activity import PaperActivity
    from services.runtime.paper_guided import GuidedPaper
    from services.runtime.paper_guided_store import PaperGuidedStore

    research_engine = database_engine("api", deployment="paper", isolated_research=True)
    from services.control_api.collection_service import CollectionPlanService
    from services.runtime.backtesting import (
        configured_quant_lab_service,
        configured_readiness_service,
        configured_service,
    )

    quant_lab = configured_quant_lab_service(research_engine)
    def evidence(actor, strategy, version):
        return read_strategy_evidence(quant_lab.storage, strategy, version, actor=actor)

    application = create_private_paper_app(
        commands, research=ResearchService(research_engine),
        backtesting=configured_service(research_engine),
        readiness=configured_readiness_service(research_engine),
        collection=CollectionPlanService(research_engine),
        quant_lab=quant_lab, guided=GuidedPaper(PaperGuidedStore(engine), evidence=evidence),
        activity=PaperActivity(engine),
    )

    def health_loop():
        while True:
            try:
                write_status("api", check_identity(engine, "api"))
            except Exception:
                write_status("api", "UNAVAILABLE")
            try:
                from packages.observability.research import observe_jobs
                with research_engine.connect() as connection:
                    aggregates = observe_jobs(connection)
                application.state.research_metrics.export_local(aggregates=aggregates)
            except Exception:
                # Research telemetry never changes control health or safety admission.
                pass
            time.sleep(5)

    threading.Thread(target=health_loop, daemon=True).start()
    stop_preparation = threading.Event()
    preparation = None
    if quant_lab is not None:
        from services.runtime.quant_preparation import prepare_next_quant

        def preparation_loop():
            while not stop_preparation.is_set():
                try:
                    prepare_next_quant(quant_lab)
                except Exception:
                    # The transaction rolls back and the durable handoff can be retried.
                    pass
                stop_preparation.wait(5)

        preparation = threading.Thread(target=preparation_loop, daemon=True)
        preparation.start()
    try:
        uvicorn.run(
            application,
            host="0.0.0.0",
            port=8012,
            access_log=False,
            log_config=None,
            proxy_headers=False,
        )
    finally:
        stop_preparation.set()
        if preparation is not None:
            preparation.join(timeout=5)
        research_engine.dispose()
