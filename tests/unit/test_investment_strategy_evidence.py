"""IEF-05 immutable historical evidence, conservative comparison and relay guards."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import httpx
import pytest
from fastapi.testclient import TestClient

from packages.backtesting.jobs import BacktestError
from services.control_api import investment_strategy_evidence as evidence
from services.control_api.backtest_client import BacktestClient
from services.control_api.quant_lab_dto import SCOPE_HEADER
from services.runtime.paper_api import create_private_paper_app

SCOPE = "1" * 64
TRACE = "a" * 32
ACTOR = "local-operator"


def stored_result():
    start = datetime(2026, 8, 1, tzinfo=UTC)
    return {
        "candidate_id": "c" * 64, "role": "SEARCH", "status": "COMPLETE",
        "fingerprint": "a" * 64, "batch_id": UUID(int=1), "batch_status": "SUCCEEDED",
        "dataset_digest": "d" * 64, "phase_digest": "e" * 64,
        "symbol": "SPY", "mode": "STRICT_PIT", "fee": "0.01", "slippage": "2",
        "phase": "holdout", "fold_index": None, "start_at": start,
        "end_at": start + timedelta(days=1), "snapshot_comparison": "1" * 64,
        "report_comparison": "1" * 64, "comparison_status": "COMPLETE", "reasons": [],
        "report_id": UUID(int=2), "published_at": start + timedelta(days=2),
        "net_return": {
            "status": "VALID", "value": "-0.094", "limitations": ["IEX_PARTIAL_MARKET"],
        },
        "max_drawdown": {"status": "VALID", "value": "0.12"},
        "activity_warnings": ["NO_FILLS", "NO_FILLS", "not a code"],
    }


def test_comparison_key_preserves_only_the_same_bound_research_conditions():
    row = stored_result()
    first = evidence._projection(row)
    other_strategy = evidence._projection(row | {"candidate_id": "a" * 64})
    other_scope = evidence._projection(row | {
        "phase": "validation", "fold_index": 0,
    })
    other_data = evidence._projection(row | {
        "snapshot_comparison": "2" * 64, "report_comparison": "2" * 64,
    })
    other_cost = evidence._projection(row | {"fee": "0.02"})
    mismatch = evidence._projection(row | {"report_comparison": "2" * 64})
    other_physical_revision = evidence._projection(row | {"phase_digest": "4" * 64})
    assert first.comparisonKey is not None
    assert first.comparisonKey == other_strategy.comparisonKey
    assert first.comparisonKey != other_scope.comparisonKey
    assert first.comparisonKey != other_data.comparisonKey
    assert first.comparisonKey != other_cost.comparisonKey
    assert first.comparisonKey != other_physical_revision.comparisonKey
    assert mismatch.comparisonKey is None
    assert first.researchRole == "FINAL_HOLDOUT"
    assert first.netReturn == "-0.094"
    assert first.maxDrawdown == "0.12"
    assert first.limitations.count("IEX_PARTIAL_MARKET") == 1
    assert first.limitations.count("NO_FILLS") == 1
    assert "not a code" not in first.limitations


def test_rejected_and_incomplete_results_have_no_comparison_or_metrics():
    row = stored_result()
    blocked = evidence._projection(row | {
        "status": "BLOCKED", "report_id": None, "published_at": None,
        "reasons": ["RELIABILITY_BLOCKED", "RELIABILITY_BLOCKED", "not a code"],
    })
    assert blocked.resultId.startswith("result:")
    assert blocked.reportId is None
    assert blocked.netReturn is None and blocked.comparisonKey is None
    assert blocked.reasonCodes == ["RELIABILITY_BLOCKED"]
    with pytest.raises(ValueError):
        evidence._projection(row | {"report_id": None})
    assert evidence._projection(row | {"comparison_status": "INCOMPLETE"}).comparisonKey is None
    assert evidence._projection(row | {"net_return": {"status": "VALID", "value": 1}}
                                ).comparisonKey is None


def test_foreign_actor_never_opens_research_storage():
    storage = Mock()
    with pytest.raises(BacktestError) as denied:
        evidence.read_strategy_evidence(storage, "flat-v1", 1, actor="another-operator")
    assert (denied.value.status, denied.value.code) == (403, "FORBIDDEN")
    storage.transaction.assert_not_called()


def test_private_evidence_route_requires_exact_scope_and_parameters(monkeypatch):
    storage = object()
    source = Mock(return_value={"results": []})
    monkeypatch.setattr("services.runtime.paper_api.read_strategy_evidence", source)
    app = create_private_paper_app(object(), quant_lab=SimpleNamespace(storage=storage))
    client = TestClient(app, base_url="http://paper-api:8012")
    path = evidence.HISTORY_PATH
    query = {"strategyId": "flat-v1", "version": "1"}
    assert client.get(path, params=query).status_code == 403
    assert client.get(path, params=query, headers={
        SCOPE_HEADER: SCOPE, "authorization": "test",
    }).status_code == 403
    assert client.get(path, params=[*query.items(), ("strategyId", "foreign")],
                      headers={SCOPE_HEADER: SCOPE}).status_code == 400
    assert client.get(path, params={**query, "actor": "another-operator"},
                      headers={SCOPE_HEADER: SCOPE}).status_code == 400
    source.assert_not_called()
    accepted = client.get(path, params=query, headers={SCOPE_HEADER: SCOPE})
    assert accepted.status_code == 200 and accepted.headers["cache-control"] == "no-store"
    assert accepted.json() == {"results": []}
    source.assert_called_once_with(storage, "flat-v1", 1, actor=ACTOR)


def test_control_relay_is_bound_to_fixed_host_and_validates_evidence_payload():
    calls = []
    value = evidence._projection(stored_result()).model_dump()

    def transport(request):
        calls.append(request)
        return httpx.Response(
            200, headers={"content-type": "application/json"},
            stream=httpx.ByteStream(json.dumps({"results": [value]}).encode()),
        )

    client = BacktestClient(transport=httpx.MockTransport(transport))
    with pytest.raises(BacktestError) as denied:
        client.read_strategy_evidence("flat-v1", 1, actor="foreign", scope=SCOPE, trace=TRACE)
    assert denied.value.status == 403
    assert calls == []
    assert client.read_strategy_evidence(
        "flat-v1", 1, actor=ACTOR, scope=SCOPE, trace=TRACE,
    ) == [value]
    request, = calls
    assert request.method == "GET"
    assert request.url.host == "paper-api" and request.url.path == evidence.HISTORY_PATH
    assert request.url.params == httpx.QueryParams({"strategyId": "flat-v1", "version": 1})
    assert request.headers[SCOPE_HEADER] == SCOPE
    assert "cookie" not in request.headers and "authorization" not in request.headers
    value["unexpectedProviderField"] = "denied"
    with pytest.raises(BacktestError) as unavailable:
        client.read_strategy_evidence("flat-v1", 1, actor=ACTOR, scope=SCOPE, trace=TRACE)
    assert unavailable.value.status == 503
