"""Immutable local portfolio analyses and actor-scoped idempotency receipts."""

import hashlib
import json
import re

from sqlalchemy import text

_ACTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_KEY = re.compile(r"[A-Za-z0-9._:-]{16,128}")
_HASH = re.compile(r"[0-9a-f]{64}")


class AnalysisStoreError(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code
        super().__init__(code)


def _actor(actor: str) -> dict:
    if not isinstance(actor, str) or not _ACTOR.fullmatch(actor):
        raise AnalysisStoreError(403, "REQUEST_FORBIDDEN")
    return {"actor": actor}


def _receipt_params(actor: str, key: str, request_hash: str) -> dict:
    params = _actor(actor)
    if (
        not isinstance(key, str)
        or not _KEY.fullmatch(key)
        or not isinstance(request_hash, str)
        or not _HASH.fullmatch(request_hash)
    ):
        raise AnalysisStoreError(400, "INVALID_REQUEST")
    return params | {
        "key_hash": hashlib.sha256(key.encode("ascii")).hexdigest(),
        "request_hash": request_hash,
    }


class InvestmentAnalysisStore:
    def __init__(self, ledger):
        self.ledger = ledger

    def _call(self, sql: str, params: dict) -> dict | None:
        try:
            with self.ledger.transaction() as tx:
                result = tx.connection.execute(text(sql), params).scalar_one()
        except Exception:
            raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE") from None
        if result is None:
            return None
        if not isinstance(result, dict):
            raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE")
        code = result.get("error")
        if code in ("IDEMPOTENCY_CONFLICT", "VERSION_CONFLICT"):
            raise AnalysisStoreError(409, code)
        if code == "INVALID_REQUEST":
            raise AnalysisStoreError(400, code)
        if code is not None:
            raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE")
        return result

    def read(self, actor: str, analysis_id: str) -> dict | None:
        params = _actor(actor)
        if not isinstance(analysis_id, str) or not _ID.fullmatch(analysis_id):
            raise AnalysisStoreError(400, "INVALID_REQUEST")
        return self._call(
            "SELECT investment_experience.read_analysis(:actor,:analysis_id)",
            params | {"analysis_id": analysis_id},
        )

    def replay(self, actor: str, key: str, request_hash: str) -> dict | None:
        return self._call(
            "SELECT investment_experience.replay_analysis(:actor,:key_hash,:request_hash)",
            _receipt_params(actor, key, request_hash),
        )

    def create(self, actor: str, key: str, request_hash: str, analysis: dict) -> dict:
        params = _receipt_params(actor, key, request_hash)
        try:
            document = json.dumps(
                analysis, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
        except (TypeError, ValueError, OverflowError):
            raise AnalysisStoreError(400, "INVALID_REQUEST") from None
        result = self._call(
            "SELECT investment_experience.create_analysis("
            ":actor,:key_hash,:request_hash,CAST(:document AS jsonb))",
            params | {"document": document},
        )
        if result is None:
            raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE")
        return result
