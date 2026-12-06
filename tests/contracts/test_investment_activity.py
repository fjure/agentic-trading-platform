"""Activity context, coverage, cursor and action bindings use authenticated read ports."""

from unittest.mock import Mock

from fastapi.testclient import TestClient

from services.control_api.app import create_app
from services.control_api.auth import LocalAuth
from services.control_api.investment_activity_routes import ACTIVITY_PATH
from tests.contracts.test_control_api import ORIGIN, validate, write
from tests.integration.test_investment_analysis_store import document

_STAMP = "2026-01-01T00:00:00Z"


def browser(**backends):
    auth = LocalAuth()
    client = TestClient(
        create_app(auth=auth, **backends), base_url=ORIGIN, client=("127.0.0.1", 44000)
    )
    return client, auth


def activate(client, auth):
    assert (
        write(
            client, "/api/v1/session", {"activationCode": auth.issue_activation_code()}
        ).status_code
        == 204
    )


def test_local_source_time_kind_and_cursor_are_exact():
    first, second = document("analysis:second"), document("analysis:first")
    context = first["contextReference"]["context"]
    store = Mock(spec=["list_recent"])
    store.list_recent.side_effect = [(first, second), (second,)]
    client, auth = browser(investment_analyses=store)
    denied = client.get(ACTIVITY_PATH, params={"context": context})
    assert denied.status_code == 401
    validate("InvestmentProblemV1", denied.json())
    assert not store.mock_calls
    activate(client, auth)
    query = {
        "context": context,
        "kind": "ANALYSIS",
        "limit": 1,
        "from": "2025-12-30T00:00:00Z",
        "to": "2026-02-01T00:00:00Z",
    }
    page_response = client.get(ACTIVITY_PATH, params=query)
    assert page_response.status_code == 200 and page_response.headers["cache-control"] == "no-store"
    page = page_response.json()
    validate("InvestmentActivityPageV1", page)
    assert [row["activityId"] for row in page["items"]] == [first["analysisId"]]
    first_row = page["items"][0]
    assert first_row["occurredAt"] == _STAMP and first_row["actorId"] == "local-operator"
    assert first_row["allowedActions"][0]["resource"]["id"] == first["analysisId"]
    assert page["coverage"] == [
        {"sourceKind": "ANALYSIS", "availability": "AVAILABLE", "reasonCodes": []}
    ]
    cursor = page["nextCursor"]
    other_scope = client.get(ACTIVITY_PATH, params=query | {"kind": "RUN", "cursor": cursor})
    assert other_scope.status_code == 409 and other_scope.json()["code"] == "CURSOR_EXPIRED"
    bad_time = client.get(ACTIVITY_PATH, params=query | {"to": query["from"]})
    assert bad_time.status_code == 422
    next_page = client.get(ACTIVITY_PATH, params=query | {"cursor": cursor}).json()
    assert next_page["snapshotId"] == page["snapshotId"]
    assert [row["activityId"] for row in next_page["items"]] == [second["analysisId"]]
    assert next_page["nextCursor"] is None
    store.list_recent.assert_called_with(
        "local-operator",
        after=(_STAMP, first["analysisId"]),
        context=context,
        demo_run_id=None,
        limit=2,
    )


def test_demonstration_binding_and_unavailable_research_coverage_are_separate():
    demo = Mock(spec=["get_run"])
    demo.get_run.return_value = None
    client, auth = browser(demo=demo)
    activate(client, auth)
    foreign = client.get(ACTIVITY_PATH, params={"context": "DEMO", "demoRunId": "foreign"})
    assert foreign.status_code == 404
    demo.get_run.assert_called_once_with("foreign", actor="local-operator")
    research = client.get(ACTIVITY_PATH, params={"context": "RESEARCH", "kind": "RUN"})
    assert research.status_code == 200
    page = research.json()
    validate("InvestmentActivityPageV1", page)
    assert page["items"] == [] and page["contextReference"] == {
        "context": "RESEARCH",
        "namespace": "research",
    }
    assert page["coverage"] == [
        {
            "sourceKind": "RUN",
            "availability": "UNAVAILABLE",
            "reasonCodes": ["CAPABILITY_UNAVAILABLE"],
        }
    ]


def test_paper_rotation_requires_a_fresh_snapshot():
    paper = Mock(spec=["read_activity"])
    reference = {"context": "ALPACA_PAPER", "namespace": "alpaca-paper"}
    row = {
        "activityId": "paper:event-1",
        "occurredAt": _STAMP,
        "kind": "PAPER_OPERATION",
        "title": "Paperauftragsstatus",
        "contextReference": reference,
        "sourceStatus": "UNKNOWN",
        "actorId": "local-operator",
        "sourceReference": {"kind": "OPERATION", "id": "operation-7", "version": 2},
        "allowedActions": [],
        "reasonCodes": [],
    }
    first = {"accountGeneration": 1, "items": [row], "hasMore": True, "watermark": "b" * 64}
    paper.read_activity.side_effect = (first, first | {"accountGeneration": 2})
    client, auth = browser(paper=paper)
    activate(client, auth)
    query = {"context": "ALPACA_PAPER", "kind": "PAPER_OPERATION"}
    page = client.get(ACTIVITY_PATH, params=query).json()
    validate("InvestmentActivityPageV1", page)
    assert page["items"] == [row]
    retry = client.get(ACTIVITY_PATH, params=query | {"cursor": page["nextCursor"]})
    assert retry.status_code == 409 and retry.json()["code"] == "CURSOR_EXPIRED"
    assert paper.read_activity.call_args.kwargs["watermark"] == "b" * 64


def test_paper_preferences_and_confirmed_paper_rows_share_one_ordered_snapshot():
    paper = Mock(spec=["read_activity"])
    preferences = Mock(spec=["activity_watermark", "list_activity"])
    preferences.activity_watermark.return_value = "0:1"
    preferences.list_activity.side_effect = (
        [{"id": "preferences:00000000000000000001", "stamp": "2026-01-02T00:00:00Z", "version": 1}],
        [],
    )
    reference = {"context": "ALPACA_PAPER", "namespace": "alpaca-paper"}
    row = {
        "activityId": "paper:event-1",
        "occurredAt": _STAMP,
        "kind": "CONTROL",
        "title": "Betriebskontrolle bestätigt",
        "contextReference": reference,
        "sourceReference": {"kind": "AUDIT", "id": "control:1", "version": 1},
        "allowedActions": [],
        "reasonCodes": [],
    }
    paper.read_activity.return_value = {
        "accountGeneration": 1,
        "items": [row],
        "hasMore": False,
        "watermark": "b" * 64,
    }
    client, auth = browser(paper=paper, preferences=preferences)
    activate(client, auth)
    query = {"context": "ALPACA_PAPER", "limit": 1}
    page = client.get(ACTIVITY_PATH, params=query).json()
    validate("InvestmentActivityPageV1", page)
    assert [item["kind"] for item in page["items"]] == ["PREFERENCES"]
    assert {source["sourceKind"]: source["availability"] for source in page["coverage"]} == {
        "PAPER_OPERATION": "AVAILABLE",
        "ORDER": "AVAILABLE",
        "FILL": "AVAILABLE",
        "RECONCILIATION": "AVAILABLE",
        "CONTROL": "AVAILABLE",
        "PREFERENCES": "AVAILABLE",
        "ANALYSIS": "UNAVAILABLE",
    }
    second = client.get(ACTIVITY_PATH, params=query | {"cursor": page["nextCursor"]}).json()
    assert second["snapshotId"] == page["snapshotId"] and second["items"] == [row]
    assert paper.read_activity.call_args.kwargs["before_id"] == page["items"][0]["activityId"]
