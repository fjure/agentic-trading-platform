"""Private Paper-role persistence for guided previews and single-use commands."""

import json
from uuid import uuid4

from sqlalchemy import text

from services.control_api.paper_guided_dto import GuidedPaperError

_ERROR_STATUS = {
    "INVALID_REQUEST": 422,
    "RESOURCE_NOT_FOUND": 404,
}


def _read(connection, statement, params):
    result = connection.execute(text(statement), params).scalar_one_or_none()
    if result is None:
        raise GuidedPaperError(503, "CAPABILITY_UNAVAILABLE")
    if "error" in result:
        code = result["error"]
        raise GuidedPaperError(_ERROR_STATUS.get(code, 409), code)
    return result


class PaperGuidedStore:
    def __init__(self, engine):
        self.engine = engine

    @staticmethod
    def _basis(connection, actor, trace_id, symbol):
        return _read(
            connection,
            "SELECT public.paper_guided_basis(:actor,:trace,:symbol)",
            {"actor": actor, "trace": trace_id, "symbol": symbol},
        )

    def read_basis(self, actor, trace_id, symbol):
        with self.engine.begin() as connection:
            return self._basis(connection, actor, trace_id, symbol)

    def create_preview(self, actor, key, trace_id, request, build):
        """The callback builds the wire receipt from the pinned local basis."""
        preview_id = str(uuid4())
        params = {"actor": actor, "key": key, "trace": trace_id}
        with self.engine.begin() as connection:
            prior = _read(
                connection,
                "SELECT public.paper_guided_preview_begin(:actor,:trace,:key)",
                params,
            )
            if prior:
                if prior["request"] != request:
                    raise GuidedPaperError(409, "IDEMPOTENCY_CONFLICT")
                return prior["response"]

            basis = self._basis(connection, actor, trace_id, request["terms"]["symbol"])
            response = build(basis, preview_id)
            return _read(
                connection,
                "SELECT public.paper_guided_preview_put(:actor,:trace,:key,CAST(:id AS uuid),"
                "CAST(:request AS jsonb),CAST(:response AS jsonb),CAST(:basis AS jsonb))",
                {
                    **params,
                    "id": preview_id,
                    "request": json.dumps(request),
                    "response": json.dumps(response),
                    "basis": json.dumps(basis),
                },
            )

    def confirm(self, actor, key, trace_id, request, recheck):
        """Lock, recheck and hand off to the existing queue in one transaction."""
        params = {"actor": actor, "key": key, "trace": trace_id, "request": json.dumps(request)}
        with self.engine.begin() as connection:
            checked = _read(
                connection,
                "SELECT public.paper_guided_confirm_begin("
                ":actor,:trace,:key,CAST(:request AS jsonb))",
                params,
            )
            if "operation" in checked:
                return checked["operation"]
            recheck(checked["basis"], checked["request"], checked["response"])
            return _read(
                connection,
                "SELECT public.paper_guided_confirm_finish("
                ":actor,:trace,:key,CAST(:request AS jsonb))",
                params,
            )

    def read_operation(self, actor, trace_id, operation_id):
        """Return None only when the operation has no guided binding."""
        with self.engine.begin() as connection:
            return (
                _read(
                    connection,
                    "SELECT public.paper_guided_operation(:actor,:trace,CAST(:id AS uuid))",
                    {"actor": actor, "trace": trace_id, "id": operation_id},
                )
                or None
            )
