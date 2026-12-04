import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from packages.domain.models import utc_string
from services.control_api.investment_strategy_eligibility import check_strategy_paper_eligibility
from services.control_api.paper_client import PaperClient
from services.control_api.paper_commands import PaperCommandError
from tests.contracts.test_paper_read_contracts import validator

NOW = datetime(2026, 12, 3, 14, tzinfo=UTC)
TRACE = "1" * 32
RESULT = {"kind": "REPORT", "id": "reviewed-result", "version": 3}


def _stamp(seconds):
    return utc_string(NOW + timedelta(seconds=seconds))


def synthetic_paper_snapshot():
    """Only this fixture explicitly runs the same strategy/version as Research."""
    return {
        "namespace": "alpaca-paper",
        "observedAt": _stamp(-1),
        "status": {
            "namespace": "alpaca-paper",
            "environment": "PAPER",
            "accountGeneration": 7,
            "credentialGeneration": 2,
            "setupState": "PREPARED",
            "providerVerification": "CONFIRMED",
            "marketDataFeed": "IEX",
            "reconciledAt": _stamp(-2),
            "operatingState": "RUNNING",
            "entryGateOpen": True,
            "blockers": [],
        },
        "profile": {
            "namespace": "alpaca-paper",
            "configured": True,
            "strategy": "sma-cross-v1",
            "strategyVersion": "sma-cross-v1.v1",
            "accountGeneration": 7,
            "credentialGeneration": 2,
            "policyVersion": 5,
            "profileVersion": 6,
            "budgetVersion": 4,
            "limitPolicyVersion": 3,
        },
        "verificationOperationId": "12345678-9abc-4def-8abc-123456789abc",
        "portfolio": {
            "reconciliation": "CURRENT",
            "ledgerVersion": 12,
            "quality": "VALID",
            "asOf": _stamp(-9),
        },
        "markets": [
            {
                "symbol": "SPY",
                "marketStateId": "paper-market-state",
                "capability": {
                    "version": 11,
                    "observedAt": _stamp(-14),
                    "validUntil": _stamp(30),
                    "limitOrderConfirmed": True,
                    "fractionalConfirmed": False,
                    "quantityStep": "1",
                    "priceTick": "0.01",
                },
                "quote": {
                    "quoteId": "current-quote",
                    "sourceCapabilityVersion": 11,
                    "sourceId": "alpaca-market-data:iex",
                    "providerTime": _stamp(-4),
                    "observedAt": _stamp(-2),
                    "validUntil": _stamp(12),
                    "bid": "228.12",
                    "ask": "228.14",
                },
                "session": {
                    "version": 13,
                    "open": True,
                    "observedAt": _stamp(-7),
                    "validUntil": _stamp(24),
                    "startsAt": _stamp(-100),
                    "endsAt": _stamp(100),
                },
            },
        ],
    }


def _check(paper, **overrides):
    args = {
        "strategy_id": "sma-cross-v1",
        "version": 1,
        "symbol": "SPY",
        "registered_symbols": ("SPY", "QQQ"),
        "evidence": RESULT,
        "trace_id": TRACE,
        "now": NOW,
    }
    return check_strategy_paper_eligibility(paper, **(args | overrides))


def test_exact_bound_synthetic_profile_and_evidence_allow_navigation_only():
    stored = synthetic_paper_snapshot()
    paper = Mock(spec=["read_snapshot"])
    paper.read_snapshot.return_value = stored
    proof, check = _check(paper)
    paper.read_snapshot.assert_called_once_with(TRACE)
    assert proof["status"] == check["status"] == "ELIGIBLE"
    assert proof["checkedAt"] == check["checkedAt"] == _stamp(0)
    assert proof["validUntil"] == _stamp(12)
    assert (proof["accountGeneration"], proof["policyVersion"]) == (7, 5)
    assert proof["dataReferences"][0] == RESULT
    assert {"kind": "LEDGER", "id": "paper-portfolio", "version": 12} in proof["dataReferences"]
    assert proof["approvalReferences"][0]["version"] == 6
    validator("InvestmentPaperEligibilityV1").validate(proof)

    later, _ = _check(paper, now=NOW + timedelta(seconds=1))
    assert later["eligibilityId"] == proof["eligibilityId"]
    assert later["revision"] == proof["revision"]
    assert later["checkedAt"] == _stamp(1)
    different, _ = _check(paper, evidence=RESULT | {"version": 4})
    assert different["eligibilityId"] != proof["eligibilityId"]

    updated = deepcopy(stored)
    updated["profile"]["policyVersion"] = 6
    paper.read_snapshot.return_value = updated
    different, _ = _check(paper)
    assert different["eligibilityId"] != proof["eligibilityId"]

    updated = deepcopy(stored)
    updated["portfolio"]["ledgerVersion"] = 13
    paper.read_snapshot.return_value = updated
    moved, _ = _check(paper)
    assert moved["eligibilityId"] != proof["eligibilityId"]

    expired, check = _check(paper, now=NOW + timedelta(seconds=12))
    assert expired is None
    assert check["reasonCodes"] == ["STALE_EVIDENCE"]


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"symbol": "ABC"}, "STRATEGY_INELIGIBLE"),
        ({"registered_symbols": ("QQQ",)}, "STRATEGY_INELIGIBLE"),
        ({"version": True}, "STRATEGY_INELIGIBLE"),
        ({"evidence": None}, "NO_RESULTS"),
        ({"evidence": RESULT | {"version": None}}, "NO_RESULTS"),
        ({"evidence": RESULT | {"source": "unchecked"}}, "NO_RESULTS"),
    ],
)
def test_incomplete_or_unbound_research_request_never_reads_paper(overrides, reason):
    paper = Mock(spec=["read_snapshot"])
    proof, check = _check(paper, **overrides)
    assert proof is None
    assert check["status"] == "BLOCKED"
    assert check["reasonCodes"] == [reason]
    assert check["checkedAt"] == _stamp(0)
    paper.read_snapshot.assert_not_called()


@pytest.mark.parametrize(
    ("path", "replacement", "outcome"),
    [
        (("profile", "strategy"), "mock-neutral", ("BLOCKED", "STRATEGY_INELIGIBLE")),
        (("profile", "strategyVersion"), "sma-cross-v1.v2", ("BLOCKED", "STRATEGY_INELIGIBLE")),
        (("profile", "accountGeneration"), 8, ("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")),
        (("status", "entryGateOpen"), False, ("BLOCKED", "RISK_PRECHECK_BLOCKED")),
        (("status", "operatingState"), "PAUSED", ("BLOCKED", "RISK_PRECHECK_BLOCKED")),
        (("status", "reconciledAt"), None, ("BLOCKED", "RECONCILIATION_REQUIRED")),
        (("verificationOperationId",), None, ("BLOCKED", "CAPABILITY_UNAVAILABLE")),
        (
            ("markets", 0, "capability", "limitOrderConfirmed"),
            False,
            ("BLOCKED", "CAPABILITY_UNAVAILABLE"),
        ),
        (("markets", 0, "capability", "validUntil"), _stamp(0), ("BLOCKED", "STALE_EVIDENCE")),
        (("markets", 0, "capability", "version"), 10, ("BLOCKED", "SNAPSHOT_INCONSISTENT")),
        (("markets", 0, "quote", "providerTime"), _stamp(1), ("BLOCKED", "STALE_EVIDENCE")),
        (("markets", 0, "session", "open"), False, ("BLOCKED", "RISK_PRECHECK_BLOCKED")),
        (("observedAt",), _stamp(1), ("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")),
    ],
)
def test_changed_or_expired_sources_require_new_check(path, replacement, outcome):
    snapshot = synthetic_paper_snapshot()
    node = snapshot
    for component in path[:-1]:
        node = node[component]
    node[path[-1]] = replacement
    paper = Mock(spec=["read_snapshot"])
    paper.read_snapshot.return_value = snapshot
    proof, check = _check(paper)
    assert proof is None
    assert (check["status"], check["reasonCodes"][0]) == outcome


def test_paper_port_failure_is_unavailable_without_provider_diagnostics():
    paper = Mock(spec=["read_snapshot"])
    paper.read_snapshot.side_effect = PaperCommandError(503, "TEMPORARILY_UNAVAILABLE")
    proof, check = _check(paper)
    assert proof is None
    assert check == {
        "status": "UNAVAILABLE",
        "instrument": "SPY",
        "checkedAt": _stamp(0),
        "reasonCodes": ["CAPABILITY_UNAVAILABLE"],
    }


def test_real_paper_client_uses_only_existing_stored_snapshot_and_rejects_nonmatching_profile():
    root = Path(__file__).resolve().parents[2]
    snapshot = json.loads((root / "contracts/examples/v1/paper-snapshot.valid.json").read_text())
    requests = []

    def transport(request):
        requests.append(request)
        return httpx.Response(200, json=snapshot)

    paper = PaperClient(transport=httpx.MockTransport(transport))
    eligible, check = _check(paper)
    assert eligible is None
    assert check["reasonCodes"] == ["STRATEGY_INELIGIBLE"]
    assert [(request.method, str(request.url), request.content) for request in requests] == [
        ("GET", "http://paper-api:8012/snapshot?trace=" + TRACE, b"")
    ]
