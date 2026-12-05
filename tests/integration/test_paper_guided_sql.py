"""Disposable PostgreSQL receipt, replay and atomic guided queue tests."""

from os import environ
from pathlib import Path

MARKER = "PASS: role-bound immutable guided Paper preview and one-use atomic queue"


def test_paper_guided_receipts_postgres():
    from tests.integration.test_paper_provision import host

    assert (
        host(
            Path(__file__),
            MARKER,
            support_paths=(Path(__file__).with_name("test_paper_lifecycle.py"),),
            python_image=environ.get(
                "ATL_RESEARCH_TEST_IMAGE",
                "agentic-trading-lab-dev-build-smoke:latest",
            ),
        )
        == MARKER
    )


def guest():
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    from threading import Barrier
    from time import sleep

    import psycopg
    from test_paper_lifecycle import PaperFixture

    from packages.domain import models
    from packages.persistence.ledger import _decode
    from services.control_api.paper_commands import PaperCommandError
    from services.control_api.paper_guided_dto import GuidedPaperError
    from services.runtime.paper_guided_store import PaperGuidedStore
    from services.worker.paper_planning import decode_planning_inputs

    f = PaperFixture()
    f.prepare()
    f.profile()
    f.refresh()
    assert "activationId" in f.start()[3]
    store = PaperGuidedStore(f.engines["api"])
    actor = "local-operator"
    calls = len(f.http_calls)
    basis = store.read_basis(actor, f.trace, "SPY")
    proof = decode_planning_inputs(basis["facts"], basis["market"]["marketStateId"])
    state = _decode(models.MarketState, basis["state"])
    assert proof.market_state_id == state.id == basis["market"]["marketStateId"]
    assert proof.portfolio_version == state.portfolio.ledger_version
    assert proof.quote_evidence_id == basis["market"]["quote"]["quoteId"]
    profile = basis["snapshot"]["profile"]
    term_names = (
        "credentialGeneration",
        "accountGeneration",
        "policyVersion",
        "profileVersion",
        "limitPolicyVersion",
        "budgetVersion",
        "riskBudget",
        "currency",
    )
    terms = {name: profile[name] for name in term_names} | dict(
        symbol="SPY",
        side="BUY",
        quantity="1",
        limitPrice="15",
        orderType="LIMIT",
        timeInForce="DAY",
        session="REGULAR",
        expiresAt=models.utc_string(f.clock.now() + timedelta(seconds=15)),
    )
    request = dict(
        terms=terms,
        provenance={"origin": "PORTFOLIO"},
        portfolioLedgerVersion=proof.portfolio_version,
        marketStateId=state.id,
        quoteId=proof.quote_evidence_id,
        evidenceHash=proof.digest(),
    )

    def create(key, *, status="PASSED_NON_BINDING", lifetime=5):
        def build(current, preview_id):
            assert current["activation"] == basis["activation"]
            return request | dict(
                previewId=preview_id,
                version=1,
                requestHash="1" * 64,
                validUntil=models.utc_string(f.clock.now() + timedelta(seconds=lifetime)),
                availability="AVAILABLE" if status == "PASSED_NON_BINDING" else "BLOCKED",
                riskPrecheck={"status": status},
            )

        return store.create_preview(actor, key, f.trace, request, build)

    def confirmation(preview):
        return dict(
            previewId=preview["previewId"],
            expectedPreviewVersion=1,
            requestHash=preview["requestHash"],
            accountGeneration=profile["accountGeneration"],
            confirmation="PLACE_PAPER_LIMIT",
        )

    def recheck(current, original, _receipt):
        assert current["activation"] == basis["activation"]
        assert (
            decode_planning_inputs(current["facts"], original["marketStateId"]).digest()
            == original["evidenceHash"]
        )

    def never(*_args):
        raise AssertionError("replay or invalid confirmation re-entered the precheck")

    def rejects(code, callback, *args):
        try:
            callback(*args)
        except GuidedPaperError as error:
            assert error.code == code
        else:
            raise AssertionError(f"Expected {code}")

    read_before = "SELECT count(*) FROM paper_commands WHERE operation_type='PLACE_LIMIT_ORDER'"
    with psycopg.connect(dbname=f.database, **f.common, autocommit=True) as db:
        for role in ("atl_paper_worker", "atl_paper_execution", "atl_paper_watchdog"):
            assert db.execute(
                "SELECT has_function_privilege(%s,%s,'EXECUTE')",
                (
                    role,
                    "public.paper_guided_confirm_finish(text,text,text,jsonb)",
                ),
            ).fetchone() == (False,)
        assert db.execute(
            "SELECT has_table_privilege('atl_paper_control_api',"
            "'public.paper_guided_previews','SELECT')"
        ).fetchone() == (False,)
        assert db.execute(read_before).fetchone() == (0,)
        assert (
            f.sql(
                "api",
                "SELECT paper_guided_basis('different-actor',:trace,'SPY')",
                trace=f.trace,
            )
            is None
        )

        blocked = create("guided-test-preview-blocked-0001", status="BLOCKED")
        rejects(
            "RISK_PRECHECK_BLOCKED",
            store.confirm,
            actor,
            "guided-test-blocked-001",
            f.trace,
            confirmation(blocked),
            never,
        )
        expired = create("guided-test-preview-expired-0001", lifetime=-1)
        rejects(
            "PREVIEW_EXPIRED",
            store.confirm,
            actor,
            "guided-test-expired-001",
            f.trace,
            confirmation(expired),
            never,
        )

        key = "guided-test-preview-positive-001"
        preview = create(key, lifetime=5)
        assert store.create_preview(actor, key, f.trace, request, never) == preview
        rejects(
            "IDEMPOTENCY_CONFLICT",
            store.create_preview,
            actor,
            key,
            f.trace,
            request | {"terms": terms | {"quantity": "2"}},
            never,
        )
        assert db.execute(read_before).fetchone() == (0,)
        assert len(f.http_calls) == calls
        try:
            db.execute("UPDATE paper_guided_previews SET account_generation=account_generation+1")
        except psycopg.Error:
            pass
        else:
            raise AssertionError("Guided receipt was mutable")

        request_confirm = confirmation(preview)
        rejects(
            "VERSION_CONFLICT",
            store.confirm,
            actor,
            "guided-test-invalid-hash-001",
            f.trace,
            request_confirm | {"requestHash": "2" * 64},
            never,
        )

        def decline(*_args):
            raise GuidedPaperError(409, "STRATEGY_INELIGIBLE")

        rejects(
            "STRATEGY_INELIGIBLE",
            store.confirm,
            actor,
            "guided-test-rollback-001",
            f.trace,
            request_confirm,
            decline,
        )
        assert db.execute(read_before).fetchone() == (0,)

        legacy_key = "guided-test-legacy-collision-001"
        legacy_payload = terms | {"confirmation": "PLACE_PAPER_LIMIT"}
        legacy = f.api.enqueue("PLACE_LIMIT_ORDER", legacy_payload, actor, legacy_key, f.trace)
        legacy_replay = f.api.enqueue(
            "PLACE_LIMIT_ORDER",
            legacy_payload,
            actor,
            legacy_key,
            f.trace,
        )
        assert legacy_replay == legacy
        assert store.read_operation(actor, f.trace, legacy["operationId"]) is None
        rejects(
            "IDEMPOTENCY_CONFLICT",
            store.confirm,
            actor,
            legacy_key,
            f.trace,
            request_confirm,
            never,
        )

        barrier = Barrier(2)

        def confirm(key):
            barrier.wait(timeout=5)
            try:
                return key, store.confirm(actor, key, f.trace, request_confirm, recheck)
            except GuidedPaperError as error:
                return key, error.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = dict(
                pool.map(confirm, ("guided-test-racing-first-001", "guided-test-racing-other-001"))
            )
        ((winning_key, operation),) = [(k, v) for k, v in outcomes.items() if isinstance(v, dict)]
        assert [v for v in outcomes.values() if isinstance(v, str)] == ["PREVIEW_CONSUMED"]
        assert (
            operation["status"] == "ACCEPTED" and operation["operationType"] == "PLACE_LIMIT_ORDER"
        )
        assert store.read_operation(actor, f.trace, operation["operationId"]) == operation
        assert db.execute(
            "SELECT payload FROM paper_commands WHERE id=%s",
            (operation["operationId"],),
        ).fetchone() == (legacy_payload,)
        try:
            f.api.enqueue("PLACE_LIMIT_ORDER", legacy_payload, actor, winning_key, f.trace)
        except PaperCommandError as duplicate:
            assert duplicate.code == "IDEMPOTENCY_CONFLICT"
        else:
            raise AssertionError("Legacy retry revealed a Guided receipt")
        assert db.execute(read_before).fetchone() == (2,)
        assert db.execute("SELECT count(*) FROM paper_guided_consumptions").fetchone() == (1,)
        for table in (
            "paper_human_requests",
            "risk_reservations",
            "order_intents",
            "broker_orders",
        ):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)
        assert len(f.http_calls) == calls

        pending = create("guided-test-preview-pause-001", lifetime=10)
        f.api.enqueue("PAUSE", {"action": "PAUSE"}, actor, "guided-test-pause-001", f.trace)
        rejects(
            "STALE_EVIDENCE",
            store.confirm,
            actor,
            "guided-test-paused-001",
            f.trace,
            confirmation(pending),
            never,
        )
        sleep(5)
        assert store.confirm(actor, winning_key, f.trace, request_confirm, never) == operation
        rejects(
            "IDEMPOTENCY_CONFLICT",
            store.confirm,
            actor,
            winning_key,
            f.trace,
            request_confirm | {"requestHash": "2" * 64},
            never,
        )
        db.execute(
            "UPDATE paper_workflow_state SET account_generation=account_generation+1 "
            "WHERE singleton"
        )
        rejects(
            "RESOURCE_NOT_FOUND", store.confirm, actor, winning_key, f.trace, request_confirm, never
        )
        rejects(
            "RESOURCE_NOT_FOUND", store.read_operation, actor, f.trace, operation["operationId"]
        )
        rejects("VERSION_CONFLICT", store.create_preview, actor, key, f.trace, request, never)
    print(MARKER)


if __name__ == "__main__":
    import traceback

    try:
        guest()
    except Exception as error:
        root = getattr(error, "orig", error)
        frames = traceback.extract_tb(error.__traceback__)
        frame = next(
            (frame for frame in reversed(frames) if frame.filename == __file__),
            frames[-1],
        )
        sqlstate = getattr(root, "sqlstate", "")
        diagnostic = (
            f":ERRNO{sqlstate}" if sqlstate and sqlstate.isascii() and sqlstate.isdigit() else ""
        )
        print(
            f"APW02_FAIL:GUIDED_RECEIPTS:{type(root).__name__}{diagnostic}:"
            f"{Path(frame.filename).name}:{frame.lineno}"
        )
        raise SystemExit(1) from None
