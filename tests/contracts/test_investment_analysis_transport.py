"""IEF-04 local HTTP and protected cross-database relay boundary."""

import json
from copy import deepcopy
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient

from services.control_api.app import create_app
from services.control_api.auth import LocalAuth
from services.control_api.investment_analysis_routes import ANALYSES_PATH, INSIGHTS_PATH
from services.control_api.investment_analysis_store import AnalysisStoreError
from services.control_api.investment_portfolio_routes import PORTFOLIO_PATH
from services.control_api.research_client import AgentResearchClient
from services.llm_gateway.portfolio_explanation import valid_projection
from services.runtime.agent_research_relay import (
    RELAY_PATH,
    AgentRelayAuthentication,
    create_agent_research_relay,
)
from tests.contracts.test_control_api import ORIGIN, validate, write
from tests.contracts.test_investment_portfolio_transport import source as portfolio_snapshot

ACTOR = "local-operator"
RESEARCH_PATH = "/api/v1/research/agent/portfolio-analyses"


class MemoryAnalysisStore:
    def __init__(self):
        self.receipts = {}
        self.analyses = {}

    def read(self, actor, analysis_id):
        return self.analyses.get((actor, analysis_id))

    def replay(self, actor, key, request_hash):
        receipt = self.receipts.get((actor, key))
        if receipt is None:
            return None
        if request_hash != receipt[0]:
            raise AnalysisStoreError(409, "IDEMPOTENCY_CONFLICT")
        return receipt[1]

    def create(self, actor, key, request_hash, analysis):
        self.receipts[actor, key] = (request_hash, analysis)
        self.analyses[actor, analysis["analysisId"]] = analysis
        return analysis


def client(monkeypatch, *, store=None, research=None):
    values = SimpleNamespace(snapshot=portfolio_snapshot(cash="139700123.50"), reads=0)

    def fake(_reader, _trace):
        values.reads += 1
        return deepcopy(values.snapshot)

    monkeypatch.setattr("services.control_api.investment_portfolio_local.read_fake_portfolio", fake)
    auth = LocalAuth()
    api = create_app(
        auth=auth, fake_portfolio=object(), investment_analyses=store,
        agent_research=research, portfolio_explanation=research is not None,
    )
    http = TestClient(
        api, base_url=ORIGIN, client=("127.0.0.1", 46000), raise_server_exceptions=False,
    )
    return http, auth, values


def activate(http, auth):
    assert write(
        http, "/api/v1/session", {"activationCode": auth.issue_activation_code()},
        **{"Idempotency-Key": "insight-test-activation"},
    ).status_code == 204


def input_view(http):
    snapshot = http.get(PORTFOLIO_PATH, params={"context": "FAKE"}).json()
    return {
        "contextReference": snapshot["contextReference"],
        "snapshotId": snapshot["snapshotId"],
        "expectedSnapshotVersion": snapshot["snapshotVersion"],
    }


def test_insights_and_persisted_analysis_ignore_provider_and_keep_snapshot(monkeypatch):
    storage = MemoryAnalysisStore()

    def never_provider(*_, **__):
        raise AssertionError("local analysis cannot invoke research transport")

    http, auth, values = client(monkeypatch, store=storage, research=never_provider)
    assert http.get(INSIGHTS_PATH).status_code == 401
    activate(http, auth)
    data = input_view(http)
    query = {"context": "FAKE", "snapshotId": data["snapshotId"]}
    response = http.get(INSIGHTS_PATH, params=query)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    validate("InvestmentInsightsViewV1", response.json())
    assert response.json()["insights"]
    assert not storage.analyses

    response = write(http, ANALYSES_PATH, data)
    assert response.status_code == 201
    analysis = response.json()
    validate("InvestmentPortfolioAnalysisV1", analysis)
    path = ANALYSES_PATH + "/" + analysis["analysisId"]
    assert http.get(path).json() == analysis
    values.snapshot.update(revision=4, cash="170")
    assert http.get(INSIGHTS_PATH, params=query).status_code == 409
    reads = values.reads
    replay = write(http, ANALYSES_PATH, data)
    assert replay.json() == analysis and values.reads == reads
    conflict = write(http, ANALYSES_PATH, data | {"expectedSnapshotVersion": 4})
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert http.get(path).json() == analysis


def test_relay_signed_scope_and_minimized_findings_only(monkeypatch):
    storage = MemoryAnalysisStore()
    signing = AgentRelayAuthentication(bytes(range(1, 33)))
    requests, calls = [], []

    def fake_research(operation, params, _query, _payload, *, actor, portfolio, **_authority):
        calls.append((operation.operation_id, params["analysisId"], actor, portfolio))
        from services.control_api.agent_research_routes import AgentResearchError

        raise AgentResearchError(503, "PROVIDER_UNAVAILABLE")

    private = TestClient(create_agent_research_relay(signing, fake_research))

    def proxy(request):
        requests.append(json.loads(request.content))
        reply = private.post(RELAY_PATH, headers=request.headers, content=request.content)
        return httpx.Response(reply.status_code, headers=reply.headers, content=reply.content)

    research = AgentResearchClient(signing, transport=httpx.MockTransport(proxy), analyses=storage)
    http, auth, _ = client(monkeypatch, store=storage, research=research)
    activate(http, auth)
    confirmed = write(http, ANALYSES_PATH, input_view(http)).json()
    path = RESEARCH_PATH + "/" + confirmed["analysisId"]
    request = {
        "purpose": "PORTFOLIO_EXPLANATION_V1", "expectedAnalysisVersion": 1,
        "profileId": "fixture",
    }
    response = write(http, path + "/processing-previews", request)
    assert response.status_code == 503
    validate("InvestmentProblemV1", response.json())
    assert len(calls) == len(requests) == 1
    _, identity, actor, subject = calls[0]
    assert actor == ACTOR and identity == confirmed["analysisId"]
    assert subject["version"] == 1
    projected = subject["projection"]
    validate("PortfolioProcessingProjectionV1", projected)
    assert valid_projection(json.dumps(projected).encode())
    assert projected["findings"]
    assert all(finding["unit"] == "NONE" and finding["value"] is None
               for finding in projected["findings"])
    assert "139700123" not in json.dumps(requests[0])
    assert "fake" not in json.dumps(projected)
    source_attack = request | {"portfolio": subject}
    assert write(http, path + "/processing-previews", source_attack).status_code == 422
    assert len(calls) == 1
    assert http.get(RESEARCH_PATH + "/analysis:foreign/processing").status_code == 404
    assert len(requests) == 1
    status = http.get(path + "/processing")
    assert status.status_code == 503
    assert calls[-1][-1] == {"version": 1}
    assert private.post(RELAY_PATH, json=requests[0]).status_code == 403
