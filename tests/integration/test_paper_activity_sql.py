"""Disposable PostgreSQL coverage for scoped stored Paper activity."""

from os import environ
from pathlib import Path

MARKER = "PASS: scoped immutable Paper activity and anchored seek"


def test_paper_activity_postgres():
    from tests.integration.test_paper_provision import host

    assert (
        host(
            Path(__file__),
            MARKER,
            support_paths=tuple(
                Path(__file__).with_name(name)
                for name in (
                    "test_paper_lifecycle.py",
                    "test_paper_human_sql.py",
                )
            ),
            python_image=environ.get(
                "ATL_RESEARCH_TEST_IMAGE",
                "agentic-trading-lab-dev-build-smoke:latest",
            ),
        )
        == MARKER
    )


def stored_order(f, proposal):
    """Use isolated stored fixture evidence with an actual linked Human Request."""
    from datetime import timedelta
    from decimal import Decimal
    from uuid import uuid4

    import psycopg
    from sqlalchemy import URL, create_engine, text

    from packages.domain import models as m
    from packages.persistence.ledger import LedgerUnit

    now = f.clock.now()
    quantity, notional = Decimal(1), Decimal(15)
    trace = proposal["trace_id"]
    risk_id, reservation_id, intent_id, order_id, report_id, fill_id = (
        str(uuid4()) for _ in range(6)
    )
    risk = m.RiskDecision(
        risk_id,
        proposal["id"],
        True,
        "APPROVED",
        ("APPROVED",),
        1,
        m.ExposureSnapshot("USD", Decimal(100000), Decimal(0), Decimal(0)),
        now,
        now + timedelta(seconds=20),
        trace,
        reservation_id,
    )
    reservation = m.RiskReservation(
        reservation_id,
        proposal["id"],
        risk.id,
        "USD",
        notional,
        m.ReservationState.ACTIVE,
        1,
        now,
        trace,
    )
    intent = m.OrderIntent(
        intent_id,
        proposal["id"],
        risk.id,
        "paper-activity-" + intent_id,
        "SPY",
        "BUY",
        "LIMIT",
        quantity,
        1,
        now,
        trace,
        notional,
    )
    order = m.BrokerOrder(
        order_id,
        intent.id,
        intent.client_order_id,
        str(uuid4()),
        m.OrderStatus.FILLED,
        quantity,
        quantity,
        1,
        now,
        trace,
    )
    report = m.ExecutionReport(
        report_id,
        order.id,
        m.OrderStatus.FILLED,
        quantity,
        quantity,
        m.Reconciliation.CURRENT,
        now,
        now,
        trace,
        average_fill_price=notional,
        fee=Decimal(0),
    )
    operator = "execution-reconciliation"
    engine = create_engine(
        URL.create(
            "postgresql+psycopg",
            username="lab_migration",
            host="postgres",
            database=f.database,
        )
    )
    with engine.begin() as connection:
        tx = LedgerUnit(connection)
        for value in (risk, reservation, intent, order, report):
            tx.insert(
                m.AuditEvent(
                    str(uuid4()),
                    now,
                    operator,
                    "execution.paper_report",
                    ("BROKER_EVIDENCE",),
                    value.id,
                    1,
                    trace,
                )
            )
            adapter = "alpaca-paper" if value is order or value is report else None
            tx.insert(value, adapter=adapter)
        connection.execute(
            text("UPDATE risk_reservations SET account_id='paper' WHERE id=:id"),
            {"id": reservation.id},
        )
        connection.execute(
            text("UPDATE order_intents SET account_id='paper' WHERE id=:id"), {"id": intent.id}
        )
    engine.dispose()
    with psycopg.connect(dbname=f.database, **f.common) as db:
        db.execute(
            "INSERT INTO audit_events(id,occurred_at,actor_id,action,reason_codes,entity_id,"
            "entity_version,trace_id) VALUES(%s,%s,%s,'execution.paper_fill','[]',%s,1,%s)",
            (str(uuid4()), now, operator, fill_id, trace),
        )
        db.execute(
            "INSERT INTO paper_activity_evidence(id,account_id,activity_id,activity_kind,"
            "evidence_hash,evidence,order_id,occurred_at,cash_delta,instrument_id,quantity_delta,"
            "actor_id,trace_id) VALUES(%s,'paper',%s,'FILL',%s,'{}',%s,%s,-15,'SPY',1,%s,%s)",
            (fill_id, "private-provider-fill-" + fill_id, "3" * 64, order.id, now, operator, trace),
        )
    return order_id, report_id, fill_id


def guest():
    import json

    import psycopg
    from test_paper_human_sql import create_human
    from test_paper_lifecycle import PaperFixture

    from services.runtime.paper_activity import PaperActivity, PaperActivityError

    actor = "local-operator"
    f = PaperFixture()
    reader = PaperActivity(f.engines["api"])

    def list_activity(**options):
        return reader.read(actor, f.trace, **options)

    def expired(**options):
        try:
            list_activity(**options)
        except PaperActivityError as error:
            assert (error.status, error.code) == (409, "CURSOR_EXPIRED")
        else:
            raise AssertionError("Changed pinned Paper source did not expire")

    assert list_activity()["accountGeneration"] is None
    original_enqueue = f.api.enqueue
    f.api.enqueue = lambda kind, payload, _actor, key, trace_id: original_enqueue(
        kind,
        payload,
        actor,
        key,
        trace_id,
    )
    f.prepare()
    f.profile()
    f.refresh()
    assert "activationId" in f.start()[3]
    operation, _, _, proposal = create_human(f, lifetime=14)
    order_id, report_id, fill_id = stored_order(f, proposal)
    foreign = original_enqueue(
        "PAUSE",
        {"action": "PAUSE"},
        "foreign-actor",
        "activity-foreign-pause-01",
        f.trace,
    )
    calls = len(f.http_calls)
    entire = list_activity(limit=100)
    items = entire["items"]
    assert entire["accountGeneration"] == 1 and not entire["hasMore"]
    assert {row["kind"] for row in items} == {
        "PAPER_OPERATION",
        "ORDER",
        "FILL",
        "RECONCILIATION",
        "CONTROL",
    }
    assert all(row["activityId"].startswith("paper:") for row in items)
    assert all(row["contextReference"]["context"] == "ALPACA_PAPER" for row in items)
    assert foreign["operationId"] not in json.dumps(items)
    assert "private-provider-fill-" not in json.dumps(items)
    (order,) = [row for row in items if row["kind"] == "ORDER"]
    (fill,) = [row for row in items if row["kind"] == "FILL"]
    assert order["sourceStatus"] == "FILLED" and order["sourceReference"]["id"] == order_id
    assert order["relatedReferences"][0] == {"kind": "EVIDENCE", "id": report_id, "version": 1}
    assert fill["sourceStatus"] == "CONFIRMED" and fill["sourceReference"]["id"] == fill_id
    assert fill["actorId"] == "execution-reconciliation"
    for row in (order, fill):
        (detail,) = row["allowedActions"]
        assert detail["kind"] == "OPEN_ORDER_STATUS"
        assert detail["resource"]["id"] == operation["operationId"]

    limit = 2
    anchored = list_activity(limit=limit)
    current = anchored
    seen = []
    while True:
        seen.extend(current["items"])
        if not current["hasMore"]:
            break
        boundary = current["items"][-1]
        current = list_activity(
            limit=limit,
            anchor=anchored["observedAt"],
            watermark=anchored["watermark"],
            before_at=boundary["occurredAt"],
            before_id=boundary["activityId"],
        )
        assert len(seen) <= len(items)
    assert seen == items
    assert len({row["activityId"] for row in seen}) == len(seen)
    assert [(row["occurredAt"], row["activityId"]) for row in seen] == sorted(
        ((row["occurredAt"], row["activityId"]) for row in seen),
        reverse=True,
    )
    assert list_activity(kind="FILL", since=fill["occurredAt"])["items"] == [fill]
    assert list_activity(kind="FILL", until=fill["occurredAt"])["items"] == []
    prior_account_window = list_activity(anchor="2000-01-01T00:00:00Z")
    assert prior_account_window["accountGeneration"] == 1 and prior_account_window["items"] == []
    assert len(f.http_calls) == calls
    assert (
        f.sql(
            "api",
            "SELECT paper_activity_read('foreign-actor',:trace,1,"
            "NULL,NULL,NULL,NULL,NULL,NULL,NULL)",
            trace=f.trace,
        )
        is None
    )

    with psycopg.connect(dbname=f.database, **f.common, autocommit=True) as db:
        for role in ("atl_paper_worker", "atl_paper_execution", "atl_paper_watchdog"):
            assert db.execute(
                """
                SELECT has_function_privilege(%s,
                  'public.paper_activity_read(text,text,integer,timestamptz,timestamptz,text,text,
                    text,timestamptz,timestamptz)', 'EXECUTE')
            """,
                (role,),
            ).fetchone() == (False,)
        db.execute(
            """
            INSERT INTO paper_command_events(operation_id,event_type,epoch,occurred_at)
            VALUES(%s,'ATTEMPT_STARTED',1,%s)
        """,
            (operation["operationId"], fill["occurredAt"]),
        )
        expired(anchor=anchored["observedAt"], watermark=anchored["watermark"])
        refreshed = list_activity()
        db.execute("UPDATE paper_workflow_state SET account_generation=2 WHERE singleton")
    expired(anchor=refreshed["observedAt"], watermark=refreshed["watermark"])
    assert list_activity()["items"] == []
    assert list_activity()["accountGeneration"] is None
    print(MARKER)


if __name__ == "__main__":
    import traceback

    try:
        guest()
    except Exception as error:
        root = getattr(error, "orig", error)
        frames = traceback.extract_tb(error.__traceback__)
        frame = next(
            (frame for frame in reversed(frames) if frame.filename == __file__), frames[-1]
        )
        sqlstate = getattr(root, "sqlstate", "")
        diagnostic = f":ERRNO{sqlstate}" if sqlstate and sqlstate.isdigit() else ""
        print(
            f"APW02_FAIL:PAPER_ACTIVITY:{type(root).__name__}{diagnostic}:"
            f"{Path(frame.filename).name}:{frame.lineno}"
        )
        raise SystemExit(1) from None
