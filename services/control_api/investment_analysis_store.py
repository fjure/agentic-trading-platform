"""Immutable local portfolio analyses and actor-scoped idempotency receipts."""

import hashlib
import json
import re
from datetime import datetime

from sqlalchemy import text

_ACTOR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_KEY = re.compile(r"[A-Za-z0-9._:-]{16,128}")
_HASH = re.compile(r"[0-9a-f]{64}")
_UTC_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z")
_CONTEXTS = "DEMO", "FAKE", "ALPACA_PAPER"
_LIST_LIMIT = 101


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


def _seek(after: tuple[str, str] | None) -> tuple[str | None, str | None]:
    if after is None:
        return None, None
    if isinstance(after, tuple) and len(after) == 2:
        stamp, analysis_id = after
        if (
            isinstance(stamp, str) and _UTC_STAMP.fullmatch(stamp)
            and isinstance(analysis_id, str) and _ID.fullmatch(analysis_id)
        ):
            try:
                datetime.fromisoformat(stamp)
            except ValueError:
                pass
            else:
                return stamp, analysis_id
    raise AnalysisStoreError(400, "INVALID_REQUEST")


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

    def list_recent(
        self,
        actor: str,
        *,
        context: str | None = None,
        demo_run_id: str | None = None,
        after: tuple[str, str] | None = None,
        limit: int = 20,
    ) -> list[dict]:
        params = _actor(actor)
        if (
            (context is not None and context not in _CONTEXTS)
            or (demo_run_id is not None and (
                context != "DEMO" or not isinstance(demo_run_id, str)
                or not _ID.fullmatch(demo_run_id)
            ))
            or type(limit) is not int or not 1 <= limit <= _LIST_LIMIT
        ):
            raise AnalysisStoreError(400, "INVALID_REQUEST")
        before_time, before_id = _seek(after)
        try:
            with self.ledger.transaction() as tx:
                result = tx.connection.execute(
                    text("SELECT investment_experience.list_recent_analyses("
                         ":actor,:context,:demo_id,:before_time,:before_id,:limit)"),
                    params | {
                        "context": context, "demo_id": demo_run_id, "before_time": before_time,
                        "before_id": before_id, "limit": limit,
                    },
                ).scalar_one()
        except Exception:
            raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE") from None
        if not isinstance(result, list) or len(result) > limit or any(
            not isinstance(row, dict) for row in result
        ):
            raise AnalysisStoreError(503, "CAPABILITY_UNAVAILABLE")
        return result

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
