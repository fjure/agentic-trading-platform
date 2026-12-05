"""The Investment Task Center reads real source states through authenticated routes."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from packages.agent_research.run_state import TRANSITIONS, RunState
from services.control_api.app import create_app
from services.control_api.auth import LocalAuth
from services.control_api.investment_task_routes import TASK_PATH
from tests.contracts.test_control_api import OAS, ORIGIN, validate, write
from tests.integration.test_investment_analysis_store import document

_STAMP = "2026-01-01T00:00:00Z"
_RUN_ID = "00000000-0000-4000-8000-000000000001"
_RUN = {
    "version": 2,
    "createdAt": _STAMP,
    "updatedAt": _STAMP,
    "deadlineAt": _STAMP,
    "providerOutcome": "NOT_DISPATCHED",
    "kind": "DIALOGUE",
    "agentId": "quant-research-agent-v1",
    "agentVersion": 1,
    "policyVersion": 1,
    "traceId": "a" * 32,
    "dialogueVersion": 3,
    "usage": {"costState": "NOT_INCURRED", "steps": 0, "currency": "USD", "reservedCost": "0"},
    "limits": {
        "maxInputTokens": 1,
        "maxOutputTokens": 1,
        "maxCost": "0",
        "currency": "USD",
        "maxModelCalls": 0,
        "maxSteps": 1,
        "maxToolCalls": 0,
        "maxExperiments": 0,
        "maxParallelism": 1,
        "maxActiveSeconds": 1,
        "maxWallSeconds": 1,
    },
}


@pytest.fixture
def task_client():
    auth = LocalAuth()
    store = Mock(spec=["list_recent", "read"])
    relay = Mock()
    client = TestClient(
        create_app(auth=auth, investment_analyses=store, agent_research=relay),
        base_url=ORIGIN,
        client=("127.0.0.1", 44000),
    )
    return client, auth, store, relay


def activate(client, auth):
    response = write(
        client,
        "/api/v1/session",
        {"activationCode": auth.issue_activation_code()},
        **{"Idempotency-Key": "investment-task-test-activation"},
    )
    assert response.status_code == 204


def test_local_source_has_no_agent_and_cursor_is_bound(task_client):
    client, auth, store, relay = task_client
    unauthorized = client.get(TASK_PATH, params={"context": "FAKE"})
    assert unauthorized.status_code == 401
    validate("InvestmentProblemV1", unauthorized.json())
    activate(client, auth)
    first, second = document("analysis:first"), document("analysis:second")
    context = first["contextReference"]["context"]
    store.list_recent.side_effect = [(first, second), (second,)]
    response = client.get(TASK_PATH, params={"context": context, "limit": 1})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    page = response.json()
    validate("InvestmentTaskPageV1", page)
    row = page["items"][0]
    assert row["taskId"] == first["analysisId"] and row["runId"] is None
    assert row["taskActions"] == [
        {"action": "OPEN_ANALYSIS", "id": first["analysisId"], "version": 1}
    ]
    assert row["sourceReferences"][0]["id"] == first["snapshotId"]
    params = {"context": context, "limit": 1, "cursor": page["nextCursor"]}
    assert client.get(TASK_PATH, params=params | {"context": "ALPACA_PAPER"}).status_code == 409
    continuation = client.get(TASK_PATH, params=params)
    assert continuation.json()["snapshotId"] == page["snapshotId"]
    assert continuation.json()["items"][0]["taskId"] == second["analysisId"]
    store.list_recent.assert_called_with(
        "local-operator",
        context=context,
        demo_run_id=None,
        after=(_STAMP, first["analysisId"]),
        limit=2,
    )
    store.read.return_value = first
    detail = client.get(f"{TASK_PATH}/{first['analysisId']}")
    assert detail.status_code == 200
    validate("InvestmentTaskViewV1", detail.json())
    assert (
        client.get(f"{TASK_PATH}/{first['analysisId']}", params={"context": "RESEARCH"}).status_code
        == 404
    )
    assert (
        client.get(
            f"{TASK_PATH}/{first['analysisId']}", params={"context": "ALPACA_PAPER"}
        ).status_code
        == 404
    )
    relay.assert_not_called()


@pytest.mark.parametrize("state", (*RunState, "FUTURE_STATE"))
def test_research_reads_exact_state_with_only_supported_actions(task_client, state):
    client, auth, store, relay = task_client
    activate(client, auth)
    relay.return_value = (200, _RUN | {"runId": _RUN_ID, "state": state})
    response = client.get(TASK_PATH + "/" + _RUN_ID, params={"context": "RESEARCH"})
    assert response.status_code == 200
    row = response.json()
    validate("InvestmentTaskViewV1", row)
    assert row["taskId"] == _RUN_ID and row["runId"] == _RUN_ID
    assert row["intentVersion"] == 3 and row["statusVersion"] == _RUN["version"]
    assert row["displayState"] == (RunState.BLOCKED if state == "FUTURE_STATE" else state)
    assert any(action["action"] == "CANCEL_RUN" for action in row["taskActions"]) == (
        RunState.CANCELLED in TRANSITIONS.get(state, ())
    )
    assert row["boundedProgress"]["percentage"] is None
    args, kwargs = relay.call_args
    assert args[0].operation_id == "getAgentRun" and args[1] == {"id": _RUN_ID}
    assert args[3] is None and kwargs["key"] is None and kwargs["actor"] == "local-operator"
    assert len(kwargs["scope"]) == 64
    assert not store.mock_calls


def test_run_state_schema_does_not_replace_runtime_values():
    view = OAS["components"]["schemas"]["InvestmentTaskViewV1"]
    assert set(view["properties"]["rawState"]["enum"]) == set(RunState)


def test_provider_task_preserves_binding_and_unknown_reserve(task_client):
    client, auth, _, relay = task_client
    activate(client, auth)
    binding = {
        "provider": "OPENAI",
        "profileId": "synthetic-profile",
        "profileGeneration": 1,
        "modelId": "synthetic-model",
        "modelGeneration": 2,
    }
    tool = {"toolId": "RESEARCH_READ", "toolVersion": 1}
    run = _RUN | {
        "runId": _RUN_ID,
        "state": "WAITING_FOR_APPROVAL",
        "approvalId": "approval-ref",
        "registeredAgentId": "quant-research-provider-v1",
        "toolAllowlist": [tool],
        "providerOutcome": "OUTCOME_UNKNOWN",
        "modelBinding": binding,
        "requestHash": "b" * 64,
        "usage": _RUN["usage"]
        | {
            "costState": "UNKNOWN",
            "reservedCost": "0.10",
            "tokenUsageState": "UNKNOWN",
            "modelCalls": 1,
            "toolCalls": 0,
            "experiments": 0,
        },
    }
    validate("AgentRunV1", run)
    relay.return_value = (200, run)
    item = client.get(TASK_PATH + "/" + _RUN_ID).json()
    validate("InvestmentTaskViewV1", item)
    assert item["agentId"] == run["registeredAgentId"] and item["modelBinding"] == binding
    assert item["toolAllowlist"] == [tool]
    assert item["statusVersion"] == 2 and item["approvalReferences"][0]["version"] == 1
    assert item["budgetSummary"]["reserved"] == "0.10" and item["budgetSummary"]["settled"] is None
