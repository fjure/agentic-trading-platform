"""Project a fixed Paper read port as closed, redacted activity rows."""

import re
from datetime import datetime
from hashlib import sha256

from sqlalchemy import text

from packages.domain.models import utc_time

_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_ACTIVITY = {
    "PAPER_OPERATION": "OPERATION",
    "CONTROL": "OPERATION",
    "ORDER": "ORDER",
    "FILL": "FILL",
    "RECONCILIATION": "EVIDENCE",
}
_OPERATIONS = {
    "VERIFY_CONNECTION": "Paper-Verbindung prüfen",
    "PREPARE_LEDGER": "Paper-Bestand vorbereiten",
    "START": "Paper freigeben",
    "PAUSE": "Paper-Einstiege pausieren",
    "STOP": "Paper stoppen",
    "KILL": "Paper-Notstopp",
    "PLACE_LIMIT_ORDER": "Paper-Limit-Auftrag",
    "CANCEL_ORDER": "Paper-Stornoanfrage",
}
_TITLES = {"ORDER": "Paper-Order", "FILL": "Paper-Ausführung", "RECONCILIATION": "Paper-Abgleich"}
_REASONS = {
    "APPROVAL_EXPIRED": "STALE_EVIDENCE",
    "BROKER_STATUS_UNKNOWN": "OUTCOME_UNKNOWN",
    "CAPABILITY_UNCONFIRMED": "CAPABILITY_UNAVAILABLE",
    "LEDGER_NOT_PREPARED": "LEDGER_NOT_PREPARED",
    "PROVIDER_UNAVAILABLE": "PROVIDER_UNAVAILABLE",
    "RECONCILIATION_REQUIRED": "RECONCILIATION_REQUIRED",
    "STALE_QUOTE": "STALE_EVIDENCE",
    "VERSION_CONFLICT": "VERSION_CONFLICT",
}
_READ = text("""
    SELECT public.paper_activity_read(:actor,:trace,:limit,CAST(:anchor AS timestamptz),
        CAST(:before_at AS timestamptz),:before_id,:watermark,:kind,
        CAST(:since AS timestamptz),CAST(:until AS timestamptz))
""")


class PaperActivityError(ValueError):
    def __init__(self, status, code):
        self.status = status
        self.code = code
        super().__init__(code)


def _safe_ref(kind, identity, version):
    if not _ID.fullmatch(identity):
        identity = "paper:source:" + sha256(identity.encode()).hexdigest()
    return {"kind": kind, "id": identity, "version": version}


def _item(row):
    kind, status = row["kind"], row["sourceStatus"]
    source = _safe_ref(_ACTIVITY[kind], row["sourceId"], row["sourceVersion"])
    title = _OPERATIONS[row["action"]] if kind in {"PAPER_OPERATION", "CONTROL"} else _TITLES[kind]
    related = []
    actions = []
    if row["reportId"]:
        related.append(_safe_ref("EVIDENCE", row["reportId"], 1))
    if row["relatedOrder"]:
        related.append(_safe_ref("ORDER", row["relatedOrder"], None))
    if row["tradeOperation"]:
        operation = (
            source
            if kind == "PAPER_OPERATION"
            else _safe_ref(
                "OPERATION",
                row["tradeOperation"],
                None,
            )
        )
        if operation != source:
            related.append(operation)
        actions.append({"kind": "OPEN_ORDER_STATUS", "resource": operation, "reasonCodes": []})
    elif kind in {"PAPER_OPERATION", "CONTROL"}:
        actions.append({"kind": "OPEN_OPERATIONS", "resource": source, "reasonCodes": []})
    reason = _REASONS.get(row["reason"])
    if kind == "RECONCILIATION":
        reason = "QUALITY_CURRENT" if status == "CURRENT" else "RECONCILIATION_REQUIRED"
    elif kind == "ORDER" and status == "UNKNOWN":
        reason = "OUTCOME_UNKNOWN"
    return {
        "activityId": row["activityId"],
        "occurredAt": row["occurredAt"],
        "contextReference": {"context": "ALPACA_PAPER", "namespace": "alpaca-paper"},
        "kind": kind,
        "actorId": row["actorId"],
        "sourceStatus": status,
        "title": title,
        "sourceReference": source,
        "relatedReferences": related,
        "reasonCodes": [reason] if reason else [],
        "allowedActions": actions,
    }


class PaperActivity:
    def __init__(self, engine):
        self.engine = engine

    def read(
        self,
        actor,
        trace_id,
        *,
        limit=20,
        anchor=None,
        before_at=None,
        before_id=None,
        watermark=None,
        kind=None,
        since=None,
        until=None,
    ):
        try:
            timestamps = {
                key: utc_time(datetime.fromisoformat(value)) if value is not None else None
                for key, value in {
                    "anchor": anchor,
                    "before_at": before_at,
                    "since": since,
                    "until": until,
                }.items()
            }
        except (TypeError, ValueError) as error:
            raise PaperActivityError(422, "INVALID_REQUEST") from error
        with self.engine.connect() as connection:
            document = connection.execute(
                _READ,
                {
                    "actor": actor,
                    "trace": trace_id,
                    "limit": limit,
                    "before_id": before_id,
                    "watermark": watermark,
                    "kind": kind,
                    **timestamps,
                },
            ).scalar_one_or_none()
        if document is None:
            raise PaperActivityError(503, "CAPABILITY_UNAVAILABLE")
        if document.get("error") == "CURSOR_EXPIRED":
            raise PaperActivityError(409, "CURSOR_EXPIRED")
        if "error" in document:
            raise PaperActivityError(422, "INVALID_REQUEST")
        return {**document, "items": [_item(row) for row in document["items"]]}
