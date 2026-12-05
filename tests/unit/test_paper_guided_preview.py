"""The advisory view reuses the human LIMIT proof and never rounds confirmed terms."""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest

from packages.domain.models import utc_string
from services.control_api import paper_guided_dto as dto
from services.runtime.paper_guided import GuidedPaper
from services.worker.paper_guided_preview import (
    assess_preview,
    matches_request,
    project_preview,
    proof_basis,
)
from tests.unit.test_decision import NOW, state
from tests.unit.test_investment_strategy_eligibility import (
    NOW as STRATEGY_NOW,
)
from tests.unit.test_investment_strategy_eligibility import (
    RESULT,
    TRACE,
    _check,
    synthetic_paper_snapshot,
)
from tests.unit.test_paper_limit_planner import inputs


def request_and_proof():
    source = state()
    proof = inputs(source)
    basis = proof_basis(source, proof, NOW, NOW + timedelta(minutes=1))
    request = {
        key: basis[key]
        for key in ("portfolioLedgerVersion", "marketStateId", "quoteId", "evidenceHash")
    }
    terms = {
        key: value
        for key, value in basis.items()
        if key.endswith(("Generation", "Version")) and key != "portfolioLedgerVersion"
    }
    terms.update(
        symbol="SPY",
        side="BUY",
        orderType="LIMIT",
        timeInForce="DAY",
        session="REGULAR",
        currency="USD",
        quantity="0.5",
        limitPrice="100.00",
        riskBudget=basis["riskBudget"],
        expiresAt=utc_string(NOW + timedelta(seconds=20)),
    )
    request.update(terms=terms, provenance={"origin": "PORTFOLIO"})
    return request, source, proof, basis


def test_preview_preserves_known_values_and_unknown_weights():
    request, source, proof, basis = request_and_proof()
    dto.validate(dto.PREVIEW_REQUEST, request)
    assert matches_request(request, basis)
    expiry = datetime.fromisoformat(basis["validUntil"])
    assessment = assess_preview(
        request,
        None,
        source,
        proof,
        expiry,
        identifier="preview-1",
        trace="c" * 32,
        now=NOW,
    )
    data = project_preview(
        request, assessment, inputs=proof, expiry=expiry, identifier="preview-1", now=NOW
    )
    dto.validate(dto.PREVIEW_MODEL, data)
    assert data["availability"] == "AVAILABLE"
    assert data["riskPrecheck"]["status"] == "PASSED_NON_BINDING"
    assert data["terms"] == request["terms"]
    assert data["grossNotional"]["value"] == "50.000"
    assert data["weightImpact"]["value"] is None and data["feeAssumption"]["value"] is None
    assert data["validUntil"] == request["terms"]["expiresAt"]


@pytest.mark.parametrize(
    "reason, expected",
    [
        ("VERSION_CONFLICT", "BLOCKED"),
        ("STALE_EVIDENCE", "BLOCKED"),
        ("RISK_PRECHECK_UNAVAILABLE", "UNAVAILABLE"),
    ],
)
def test_preview_source_failure_carries_no_confirmed_balances(reason, expected):
    request, source, _, _ = request_and_proof()
    assessment = assess_preview(
        request,
        reason,
        source,
        None,
        None,
        identifier="preview-1",
        trace="c" * 32,
        now=NOW,
    )
    data = project_preview(
        request, assessment, inputs=None, expiry=None, identifier="preview-1", now=NOW
    )
    dto.validate(dto.PREVIEW_MODEL, data)
    assert data["availability"] == data["riskPrecheck"]["status"] == expected
    assert data["availableCash"]["value"] is None
    assert data["blockers"] == [reason]


def test_limit_sell_describes_only_minimum_gross_proceeds():
    request, source, proof, basis = request_and_proof()
    request["terms"]["side"] = "SELL"
    expiry = datetime.fromisoformat(basis["validUntil"])
    assessment = assess_preview(
        request,
        None,
        source,
        proof,
        expiry,
        identifier="preview-1",
        trace="c" * 32,
        now=NOW,
    )
    result = project_preview(
        request, assessment, inputs=proof, expiry=expiry, identifier="preview-1", now=NOW
    )
    dto.validate(dto.PREVIEW_MODEL, result)
    assert result["grossNotionalMeaning"] == "SELL_MINIMUM_GROSS_PROCEEDS"
    assert result["cashImpact"]["value"] is None
    assert result["availability"] == "BLOCKED" and result["terms"]["side"] == "SELL"


def test_over_budget_draft_is_a_blocked_preview_with_exact_notional():
    request, source, proof, basis = request_and_proof()
    request["terms"]["quantity"] = "2"
    expiry = datetime.fromisoformat(basis["validUntil"])
    assessment = assess_preview(
        request,
        None,
        source,
        proof,
        expiry,
        identifier="preview-1",
        trace=TRACE,
        now=NOW,
    )
    assert assessment.reason_code == "BUDGET_EXCEEDED"
    result = project_preview(
        request, assessment, inputs=proof, expiry=expiry, identifier="preview-1", now=NOW
    )
    dto.validate(dto.PREVIEW_MODEL, result)
    assert result["availability"] == result["riskPrecheck"]["status"] == "BLOCKED"
    assert Decimal(result["grossNotional"]["value"]) == Decimal("200")


def test_guided_strategy_checks_exact_research_and_current_paper_evidence():
    snapshot = synthetic_paper_snapshot()
    paper = Mock(spec=["read_snapshot"])
    paper.read_snapshot.return_value = snapshot
    eligibility, _ = _check(paper)
    evidence = Mock(
        return_value={
            "results": [
                {
                    "status": "COMPLETE",
                    "instrument": "SPY",
                    "reportId": RESULT["id"],
                    "resultVersion": RESULT["version"],
                }
            ],
        }
    )
    guided = GuidedPaper(None, evidence=evidence)
    provenance = {
        "origin": "STRATEGY",
        "strategyId": "sma-cross-v1",
        "strategyVersion": 1,
        "instrument": "SPY",
        "historicalEvidence": RESULT,
        "eligibility": eligibility,
    }
    request = {"provenance": provenance, "terms": {"symbol": "SPY"}}
    assert guided._strategy(
        request, {"snapshot": snapshot}, "local-operator", TRACE, STRATEGY_NOW
    ) == (datetime.fromisoformat(eligibility["validUntil"]))
    evidence.assert_called_once_with("local-operator", "sma-cross-v1", 1)
    altered = request | {"provenance": provenance | {"historicalEvidence": RESULT | {"version": 2}}}
    with pytest.raises(dto.GuidedPaperError) as invalid:
        guided._strategy(altered, {"snapshot": snapshot}, "local-operator", TRACE, STRATEGY_NOW)
    assert invalid.value.code == "STRATEGY_INELIGIBLE"
    snapshot["profile"]["profileVersion"] += 1
    with pytest.raises(dto.GuidedPaperError) as stale:
        guided._strategy(request, {"snapshot": snapshot}, "local-operator", TRACE, STRATEGY_NOW)
    assert stale.value.code == "STRATEGY_INELIGIBLE"
