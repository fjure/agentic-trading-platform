"""IEF-05 authenticated Strategy Discovery contract and handoff boundaries."""

import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from packages.backtesting.jobs import BacktestError
from services.control_api.app import create_app
from services.control_api.auth import AuthDenied, LocalAuth
from services.control_api.investment_strategy_eligibility import check_strategy_paper_eligibility
from services.control_api.investment_strategy_routes import STRATEGIES_PATH
from tests.contracts.test_control_api import ORIGIN, validate, write
from tests.unit.test_investment_strategy_eligibility import NOW, synthetic_paper_snapshot

_ID = "sma-cross-v1"
_ACTOR = "local-operator"
_FILE = "contracts/examples/v1/ief-investmentStrategyViewV1.valid.json"
_EXAMPLE = json.loads((Path(__file__).resolve().parents[2] / _FILE).read_text(encoding="utf-8"))
_ROW = _EXAMPLE["historicalEvidence"][0]


@pytest.fixture
def strategies(monkeypatch):
    def fixed_check(paper, **values):
        return check_strategy_paper_eligibility(paper, **values, now=NOW)

    monkeypatch.setattr(
        "services.control_api.investment_strategy_eligibility.check_strategy_paper_eligibility",
        fixed_check,
    )
    auth = LocalAuth()
    evidence = Mock(return_value=[deepcopy(_ROW)])
    paper = Mock(spec=["read_snapshot"])
    paper.read_snapshot.return_value = synthetic_paper_snapshot()

    def demo_lookup(run_id, *, actor):
        if (run_id, actor) != ("owned-demo", _ACTOR):
            raise AuthDenied(404)
        return {"runId": run_id}

    demo = Mock(spec=["get_run"])
    demo.get_run.side_effect = demo_lookup
    app = create_app(auth=auth, demo=demo, paper=paper, strategy_evidence=evidence)
    client = TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 44000))
    return client, auth, evidence, paper


def activate(client, auth):
    assert (
        write(
            client,
            "/api/v1/session",
            {"activationCode": auth.issue_activation_code()},
            **{"Idempotency-Key": "strategy-test-activation"},
        ).status_code
        == 204
    )


def test_catalogue_is_installed_registry_and_cursor_is_scoped(strategies):
    client, auth, evidence, paper = strategies
    unauthorized = client.get(STRATEGIES_PATH, params={"context": "FAKE"})
    assert unauthorized.status_code == 401
    validate("InvestmentProblemV1", unauthorized.json())
    activate(client, auth)
    response = client.get(STRATEGIES_PATH, params={"context": "FAKE", "limit": 2})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    first = response.json()
    validate("InvestmentStrategyPageV1", first)
    all_rows = client.get(STRATEGIES_PATH, params={"context": "FAKE"}).json()["items"]
    assert {row["strategyId"] for row in all_rows} == {
        "flat-v1",
        "buy-hold-v1",
        "sma-cross-v1",
        "ema-cross-v1",
        "rsi-mean-reversion-v1",
    }
    assert all(row["paperEligibility"] is None for row in all_rows)
    cursor = first["nextCursor"]
    second = client.get(
        STRATEGIES_PATH,
        params={"context": "FAKE", "limit": 2, "cursor": cursor},
    ).json()
    assert second["snapshotId"] == first["snapshotId"]
    assert second["items"][0]["strategyId"] != first["items"][0]["strategyId"]

    changed = client.get(
        STRATEGIES_PATH,
        params={"context": "ALPACA_PAPER", "limit": 2, "cursor": cursor},
    )
    assert changed.status_code == 409 and changed.json()["code"] == "CURSOR_EXPIRED"
    owned = client.get(STRATEGIES_PATH, params={"context": "DEMO", "demoRunId": "owned-demo"})
    assert owned.status_code == 200
    assert owned.json()["contextReference"]["demoRunId"] == "owned-demo"
    assert (
        client.get(
            STRATEGIES_PATH,
            params={"context": "DEMO", "demoRunId": "foreign"},
        ).status_code
        == 404
    )
    evidence.assert_not_called()
    paper.read_snapshot.assert_not_called()


def test_detail_retains_negative_evidence_and_unavailable_version_is_safe(strategies):
    client, auth, evidence, paper = strategies
    activate(client, auth)
    path = f"{STRATEGIES_PATH}/{_ID}/versions/1"
    result = client.get(path).json()
    validate("InvestmentStrategyViewV1", result)
    assert result["historicalEvidence"][0]["netReturn"] == "-0.125"
    assert result["resultReferences"] == [{"kind": "REPORT", "id": _ROW["reportId"], "version": 1}]
    assert result["paperEligibility"] is None and "paperCheck" not in result
    args, kwargs = evidence.call_args
    assert args == (_ID, 1) and kwargs["actor"] == _ACTOR
    assert len(kwargs["scope"]) == 64 and len(kwargs["trace"]) == 32
    assert client.get(f"{STRATEGIES_PATH}/{_ID}/versions/2").status_code == 404
    assert client.get(f"{STRATEGIES_PATH}/unregistered-event/versions/1").status_code == 404
    assert client.get(path, params={"evidenceId": _ROW["resultId"]}).status_code == 422
    assert client.get(path, params={"actor": "another-operator"}).status_code == 422
    assert evidence.call_count == 1
    paper.read_snapshot.assert_not_called()


def test_paper_check_requires_matching_report_and_current_profile(strategies):
    client, auth, evidence, paper = strategies
    activate(client, auth)
    path = f"{STRATEGIES_PATH}/{_ID}/versions/1"
    query = {"instrument": "SPY", "evidenceId": _ROW["resultId"]}
    wrong = client.get(path, params=query | {"evidenceId": "unowned-result"}).json()
    assert wrong["paperEligibility"] is None
    assert wrong["paperCheck"]["reasonCodes"] == ["NO_RESULTS"]
    paper.read_snapshot.assert_not_called()

    fixture = client.get(path, params=query).json()
    validate("InvestmentStrategyViewV1", fixture)
    assert fixture["paperCheck"]["status"] == "ELIGIBLE"
    proof = fixture["paperEligibility"]
    assert proof["dataReferences"][0]["id"] == _ROW["reportId"]
    assert any(action["kind"] == "PREPARE_PAPER_ORDER" for action in fixture["allowedActions"])
    assert "quantity" not in proof and "limitPrice" not in proof and "side" not in proof

    paper.read_snapshot.return_value["profile"]["strategy"] = "mock-neutral"
    blocked = client.get(path, params=query).json()
    assert blocked["paperEligibility"] is None
    assert blocked["paperCheck"]["reasonCodes"] == ["STRATEGY_INELIGIBLE"]
    assert blocked["historicalEvidence"] == fixture["historicalEvidence"]
    assert all(action["kind"] != "PREPARE_PAPER_ORDER" for action in blocked["allowedActions"])

    evidence.side_effect = BacktestError(503, "UNAVAILABLE")
    absent = client.get(path, params=query).json()
    assert absent["paperEligibility"] is None
    assert absent["paperCheck"]["status"] == absent["evidenceAvailability"] == "UNAVAILABLE"
    assert paper.read_snapshot.call_count == 2
