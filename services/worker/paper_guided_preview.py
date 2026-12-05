"""Read-only arithmetic and advisory comparison of a confirmed Paper draft to its proofs."""

from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
from json import dumps

from packages.domain.models import MarketState, utc_string, utc_time
from packages.domain.paper_workflow import HumanOrderRequest, PaperOrderSide

from .paper_human_limit import HumanLimitAssessment, assess_human_limit
from .paper_limit import PaperPlanningInputs

_VERSION_FIELDS = {
    "credentialGeneration": "credential_generation",
    "accountGeneration": "account_generation",
    "policyVersion": "policy_version",
    "profileVersion": "profile_version",
    "budgetVersion": "budget_version",
    "limitPolicyVersion": "limit_policy_version",
}
_BINDINGS = ("portfolioLedgerVersion", "marketStateId", "quoteId", "evidenceHash")
_STALE = frozenset(
    {
        "STALE_EVIDENCE",
        "STALE_QUOTE",
        "CAPABILITY_UNCONFIRMED",
        "APPROVAL_EXPIRED",
        "SESSION_CLOSED",
    }
)
_UNAVAILABLE = frozenset(
    {
        "LEDGER_NOT_PREPARED",
        "RISK_PRECHECK_UNAVAILABLE",
        "RECONCILIATION_REQUIRED",
        "PREVIEW_PROOF_UNAVAILABLE",
    }
)


def canonical_hash(document):
    return sha256(
        dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("ascii")
    ).hexdigest()


def proof_basis(state, inputs, now, activation_expiry):
    """Return only a verifiable basis for the selected symbol, without deciding a draft."""
    if type(state) is not MarketState or type(inputs) is not PaperPlanningInputs:
        return None
    now = utc_time(now)
    if (
        state.id != inputs.market_state_id
        or state.evidence.id != inputs.market_evidence_id
        or state.portfolio.ledger_version != inputs.portfolio_version
        or state.instrument_id != inputs.capability.instrument_id
        or not inputs.session_open
        or not inputs.session_start <= now < inputs.session_end
        or not inputs.quote_provider_time <= inputs.quote_observed_at <= now
        or not inputs.capability_provider_time <= inputs.capability_observed_at <= now
        or not state.as_of <= now
    ):
        return None
    policy = inputs.policy
    valid_until = min(
        utc_time(activation_expiry),
        inputs.approval_valid_until,
        inputs.session_end,
        inputs.quote_provider_time + timedelta(seconds=policy.quote_age_seconds),
        inputs.capability_provider_time + timedelta(seconds=policy.capability_age_seconds),
        inputs.capability_observed_at + timedelta(seconds=policy.capability_age_seconds),
        inputs.capability_valid_until,
        state.as_of + timedelta(seconds=120),
        now + timedelta(seconds=policy.proposal_ttl_seconds),
    )
    if valid_until <= now:
        return None
    return {
        "portfolioLedgerVersion": inputs.portfolio_version,
        "marketStateId": state.id,
        "quoteId": inputs.quote_evidence_id,
        "evidenceHash": inputs.digest(),
        "riskBudget": format(inputs.risk_budget, "f"),
        "validUntil": utc_string(valid_until),
        **{wire: getattr(inputs, name) for wire, name in _VERSION_FIELDS.items()},
    }


def matches_request(request, basis):
    terms = request["terms"]
    return (
        all(request[key] == basis[key] for key in _BINDINGS)
        and all(terms[key] == basis[key] for key in _VERSION_FIELDS)
        and Decimal(terms["riskBudget"]) == Decimal(basis["riskBudget"])
    )


def _request(terms, identifier, trace, now):
    return HumanOrderRequest(
        id=identifier,
        operation_id=identifier,
        account_id="paper",
        **{name: terms[wire] for wire, name in _VERSION_FIELDS.items()},
        risk_budget=Decimal(terms["riskBudget"]),
        symbol=terms["symbol"],
        side=PaperOrderSide(terms["side"]),
        quantity=Decimal(terms["quantity"]),
        limit_price=Decimal(terms["limitPrice"]),
        created_at=now,
        valid_until=datetime.fromisoformat(terms["expiresAt"]),
        trace_id=trace,
        currency=terms["currency"],
        order_type=terms["orderType"],
        time_in_force=terms["timeInForce"],
        session=terms["session"],
    )


def _reason(code):
    if code in _STALE:
        return "STALE_EVIDENCE"
    if code in {"STRATEGY_INELIGIBLE", "VERSION_CONFLICT", "LEDGER_NOT_PREPARED"}:
        return code
    if code in _UNAVAILABLE:
        return "RISK_PRECHECK_UNAVAILABLE"
    return "RISK_PRECHECK_BLOCKED"


def assess_preview(request, stale_reason, state, inputs, expiry, *, identifier, trace, now):
    """Apply existing admission gates without execution, a risk reservation or repricing."""
    now = utc_time(now)
    if stale_reason:
        return HumanLimitAssessment(stale_reason)
    if type(inputs) is not PaperPlanningInputs or expiry is None:
        return HumanLimitAssessment("PREVIEW_PROOF_UNAVAILABLE")
    terms = request["terms"]
    with localcontext() as precision:
        precision.prec = 100
        if (
            terms["side"] == "BUY"
            and Decimal(terms["quantity"]) * Decimal(terms["limitPrice"]) > inputs.risk_budget
        ):
            return HumanLimitAssessment("BUDGET_EXCEEDED")
    bound = _request(terms, identifier, trace, now)
    if bound.valid_until > expiry:
        return HumanLimitAssessment("APPROVAL_EXPIRED")
    return assess_human_limit(bound, state, inputs, now)


def project_preview(request, assessment, *, inputs, expiry, identifier, now):
    """Project exact public quantities; unconfirmed impacts remain unavailable."""
    observed = utc_string(now)
    code = assessment.reason_code
    availability = "UNAVAILABLE" if code in _UNAVAILABLE else ("BLOCKED" if code else "AVAILABLE")
    reasons = [_reason(code)] if code else []
    terms = request["terms"]
    references = (
        [
            {
                "kind": "LEDGER",
                "id": "paper-portfolio",
                "version": request["portfolioLedgerVersion"],
            },
            {"kind": "MARKET_EVIDENCE", "id": request["marketStateId"], "version": None},
        ]
        if inputs is not None
        else []
    )

    def metric(value, method, *, unit="USD", missing=None):
        return {
            "value": format(value, "f") if value is not None else None,
            "unit": unit,
            "currency": "USD",
            "methodVersion": method,
            "availability": "AVAILABLE" if value is not None else "UNAVAILABLE",
            "reasonCodes": [missing] if missing else [],
            "asOf": observed,
            "sourceReferences": references,
        }

    buy = terms["side"] == "BUY"
    with localcontext() as context:
        context.prec = 100
        gross = Decimal(terms["quantity"]) * Decimal(terms["limitPrice"])
        reserve = (
            gross * (Decimal(1) + inputs.policy.cash_buffer_fraction)
            if inputs is not None and buy
            else None
        )
        long_quantity = (
            max(Decimal(0), inputs.held_quantity - inputs.open_exit_quantity)
            if inputs is not None
            else None
        )
    return {
        "schemaVersion": "1",
        "previewId": identifier,
        "version": 1,
        "requestHash": canonical_hash(request),
        "context": "ALPACA_PAPER",
        "terms": terms,
        "provenance": request["provenance"],
        **{key: request[key] for key in _BINDINGS},
        **{key: terms[key] for key in _VERSION_FIELDS},
        "observedAt": observed,
        "validUntil": utc_string(min(assessment.valid_until, expiry))
        if assessment.valid_until is not None and expiry is not None
        else observed,
        "availability": availability,
        "blockers": reasons,
        "riskPrecheck": {
            "status": "PASSED_NON_BINDING" if code is None else availability,
            "checkedAt": observed,
            "reasonCodes": reasons,
            "sourceReferences": references,
        },
        "grossNotional": metric(gross, "limit-gross-v1"),
        "grossNotionalMeaning": "BUY_MAXIMUM_GROSS_COST" if buy else "SELL_MINIMUM_GROSS_PROCEEDS",
        "feeAssumption": metric(None, "paper-fee-v1", missing="FEE_EVIDENCE_MISSING"),
        "reserveAssumption": metric(
            reserve,
            "risk-buffer-v1",
            missing=None if reserve is not None else "METHOD_INPUTS_UNAVAILABLE",
        ),
        "availableCash": metric(
            inputs.remaining_cash if inputs is not None else None,
            "paper-available-cash-v1",
            missing=None if inputs is not None else "METHOD_INPUTS_UNAVAILABLE",
        ),
        "availableLongQuantity": metric(
            long_quantity,
            "paper-available-long-v1",
            unit="QUANTITY",
            missing=None if long_quantity is not None else "METHOD_INPUTS_UNAVAILABLE",
        ),
        "cashImpact": metric(None, "paper-net-cash-v1", missing="FEE_EVIDENCE_MISSING"),
        "weightImpact": metric(
            None, "paper-weight-v1", unit="RATIO", missing="VALUATION_NOT_AVAILABLE"
        ),
    }
