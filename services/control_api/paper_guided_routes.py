"""Authenticated guided Paper HTTP boundary over the fixed private Paper port."""

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from services.control_api import paper_dto as paper_dto
from services.control_api import paper_guided_dto as dto
from services.control_api.auth import AuthDenied
from services.control_api.paper_commands import PaperCommandError


def guided_problem(status, code, trace):
    status, body = dto.public_problem(status, code, trace)
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def register_guided_paper_routes(app, *, paper, body_reader, key_reader):
    async def execute(request, method, response_model, status, *args):
        trace = request.state.trace_id
        try:
            if paper is None:
                raise dto.GuidedPaperError(503, "CAPABILITY_UNAVAILABLE")
            value = await run_in_threadpool(getattr(paper, method), *args, trace)
            result = (
                paper_dto.Operation.model_validate(value).model_dump(exclude_unset=True)
                if response_model is None
                else dto.validate(response_model, value)
            )
            if response_model == dto.BASIS_MODEL and result["symbol"] != args[0]:
                raise ValueError("unexpected basis symbol")
            if response_model == dto.PREVIEW_MODEL and any(
                result[name] != expected for name, expected in args[0].items()
            ):
                raise ValueError("unexpected preview binding")
            if response_model is None and (
                result["operationType"] != "PLACE_LIMIT_ORDER"
                or result["idempotencyKey"] != args[2]
            ):
                raise ValueError("unexpected guided operation receipt")
            return JSONResponse(result, status_code=status)
        except PaperCommandError as error:
            return guided_problem(error.status, error.code, trace)
        except Exception:
            return guided_problem(503, "CAPABILITY_UNAVAILABLE", trace)

    @app.get(dto.BASIS_ROUTE + "/{symbol}", operation_id="getPaperLimitPreviewBasis")
    async def basis(request: Request, symbol: str):
        if symbol not in {"SPY", "QQQ"} or request.scope["query_string"]:
            return guided_problem(422, "INVALID_REQUEST", request.state.trace_id)
        return await execute(
            request,
            "read_guided_basis",
            dto.BASIS_MODEL,
            200,
            symbol,
            request.state.actor_id,
        )

    def command(payload_model, method, response_model, status):
        async def route(request: Request):
            try:
                if request.scope["query_string"]:
                    raise ValueError("unexpected query")
                key = key_reader(request)
                body = await body_reader(request, dto.GuidedBody)
                payload = dto.validate(payload_model, body)
            except AuthDenied as error:
                return guided_problem(error.status, error.code, request.state.trace_id)
            except (TypeError, ValueError):
                return guided_problem(422, "INVALID_REQUEST", request.state.trace_id)
            return await execute(
                request,
                method,
                response_model,
                status,
                payload,
                request.state.actor_id,
                key,
            )

        return route

    for path, operation, handler in (
        (
            dto.PREVIEW_ROUTE,
            "createPaperLimitPreview",
            command(dto.PREVIEW_REQUEST, "preview_guided_limit", dto.PREVIEW_MODEL, 201),
        ),
        (
            dto.CONFIRM_ROUTE,
            "createPaperGuidedLimitOrderRequest",
            command(dto.CONFIRM_REQUEST, "confirm_guided_limit", None, 202),
        ),
    ):
        app.add_api_route(path, handler, methods=["POST"], operation_id=operation)
