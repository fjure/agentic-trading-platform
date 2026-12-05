"""Real local analysis immutability, role separation and retry concurrency."""

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from packages.persistence import PostgresLedger
from services.control_api.investment_analysis_store import (
    AnalysisStoreError,
    InvestmentAnalysisStore,
)
from services.control_api.investment_insights import build_insights
from tests.unit.test_investment_insights import STAMP, view


def test_investment_analysis_store_postgres():
    from tests.integration.test_backtest_dataset import host

    assert host("tests.integration.test_investment_analysis_store") == "ANALYSIS_SQL_PASS"


def document(analysis_id):
    snapshot = view()
    findings = build_insights(snapshot)
    return {key: val for key, val in findings.items() if key != "observedAt"} | {
        "analysisId": analysis_id,
        "version": 1,
        "createdAt": STAMP,
        "sourceReferences": snapshot["sourceReferences"],
        "traceId": "a" * 32,
        "externalExplanationAvailability": "REQUIRES_DECISION",
        "reasonCodes": ["PROCESSING_GRANT_REQUIRED"],
    }


def guest():
    from tests.integration.test_backtest_dataset import guest_engine

    engine = guest_engine()
    ledger = PostgresLedger(engine=engine)

    class ControlLedger:
        @contextmanager
        def transaction(self):
            with ledger.transaction() as tx:
                tx.connection.exec_driver_sql("SET LOCAL ROLE atl_control_api")
                yield tx

    first = document("analysis-a")
    second = document("analysis-b")
    store = InvestmentAnalysisStore(ControlLedger())
    key = "analysis-key-test-1"
    assert store.read("operator-a", first["analysisId"]) is None
    assert store.replay("operator-a", key, "a" * 64) is None

    with ThreadPoolExecutor(max_workers=2) as pool:
        entries = list(
            pool.map(lambda body: store.create("operator-a", key, "a" * 64, body), (first, second))
        )
    confirmed = entries[0]
    assert confirmed in (first, second) and entries == [confirmed, confirmed]
    assert store.replay("operator-a", key, "a" * 64) == confirmed
    assert store.read("operator-a", confirmed["analysisId"]) == confirmed
    assert InvestmentAnalysisStore(ControlLedger()).read("operator-a", confirmed["analysisId"]) == (
        confirmed
    )
    with pytest.raises(AnalysisStoreError) as existing:
        store.replay("operator-a", key, "0" * 64)
    assert (existing.value.status, existing.value.code) == (409, "IDEMPOTENCY_CONFLICT")
    with pytest.raises(AnalysisStoreError) as conflicting:
        store.create("operator-a", key, "0" * 64, confirmed)
    assert (conflicting.value.status, conflicting.value.code) == (409, "IDEMPOTENCY_CONFLICT")
    with pytest.raises(AnalysisStoreError) as reused_identity:
        store.create("operator-a", "analysis-key-test-2", "0" * 64, confirmed)
    assert (reused_identity.value.status, reused_identity.value.code) == (409, "VERSION_CONFLICT")
    assert store.replay("operator-a", "analysis-key-test-2", "0" * 64) is None

    assert store.read("operator-b", confirmed["analysisId"]) is None
    assert store.replay("operator-b", key, "a" * 64) is None
    assert store.create("operator-b", key, "a" * 64, first) == first
    with pytest.raises(AnalysisStoreError) as malformed:
        store.create("operator-b", "analysis-key-test-3", "b" * 64, first | {"unexpected": True})
    assert (malformed.value.status, malformed.value.code) == (400, "INVALID_REQUEST")

    # A migration role with no exact active runtime role cannot call the API's
    # security-definer reader to bypass actor context. Table access stays owner-only.
    assert InvestmentAnalysisStore(ledger).read("operator-a", confirmed["analysisId"]) is None
    for statement in (
        "SELECT * FROM investment_experience.analyses",
        "DELETE FROM investment_experience.analysis_receipts",
        "UPDATE investment_experience.analyses SET analysis_id='corrupt'",
    ):
        with pytest.raises(DBAPIError):
            with ControlLedger().transaction() as tx:
                tx.connection.exec_driver_sql(statement)

    with engine.begin() as connection:
        assert (
            connection.execute(
                text("SELECT count(*) FROM investment_experience.analyses")
            ).scalar_one()
            == 2
        )
        assert (
            connection.execute(
                text("SELECT count(*) FROM investment_experience.analysis_receipts")
            ).scalar_one()
            == 2
        )
        for role in ("atl_worker", "atl_execution", "atl_agent_research"):
            assert not connection.execute(
                text("""
                SELECT has_function_privilege(:role,
                  'investment_experience.read_analysis(text,text)','EXECUTE')
            """),
                {"role": role},
            ).scalar_one()
            assert not connection.execute(
                text("""
                SELECT has_function_privilege(:role,
                  'investment_experience.list_recent_analyses(text,text,text,text,text,integer)',
                  'EXECUTE')
            """),
                {"role": role},
            ).scalar_one()
    tail = document("analysis-0") | {"createdAt": "2025-12-31T12:00:00.1Z"}
    store.create("operator-a", "analysis-key-test-4", "b" * 64, tail)
    reference = confirmed["contextReference"]
    first_page = store.list_recent(
        "operator-a", context=reference["context"], demo_run_id=reference.get("demoRunId"), limit=1,
    )
    assert len(first_page) == 1 and first_page[0]["analysisId"] == confirmed["analysisId"]
    assert set(first_page[0]) == {
        "analysisId", "version", "createdAt", "contextReference", "snapshotId", "snapshotVersion",
        "methodVersion", "traceId",
    }
    assert first_page[0]["traceId"] == confirmed["traceId"]
    second_page = store.list_recent(
        "operator-a", after=(first_page[0]["createdAt"], first_page[0]["analysisId"]), limit=1,
    )
    assert len(second_page) == 1 and second_page[0]["analysisId"] == tail["analysisId"]
    assert store.list_recent("operator-missing") == []
    assert store.list_recent("operator-a", context="DEMO", demo_run_id="unrelated") == []
    with pytest.raises(AnalysisStoreError) as forbidden_listing:
        InvestmentAnalysisStore(ledger).list_recent("operator-a")
    assert forbidden_listing.value.status == 503
    with pytest.raises(DBAPIError):
        with engine.begin() as connection:
            connection.exec_driver_sql("SET LOCAL ROLE atl_agent_research")
            connection.exec_driver_sql("SELECT * FROM investment_experience.analyses")
    with pytest.raises(DBAPIError):
        with engine.begin() as connection:
            connection.exec_driver_sql("DELETE FROM investment_experience.analyses")
    engine.dispose()
    print("ANALYSIS_SQL_PASS")


if __name__ == "__main__" and sys.argv[-1] == "guest":
    guest()
