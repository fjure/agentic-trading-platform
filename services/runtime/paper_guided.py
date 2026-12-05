"""Guide the existing human Paper path using locked stored evidence."""

from datetime import datetime

from packages.backtesting.investment_strategy_catalog import StrategyCatalog
from packages.backtesting.jobs import BacktestError
from packages.backtesting.strategies import StrategyVersionUnavailable
from packages.domain.models import MarketState, utc_string
from packages.persistence.ledger import _decode
from services.control_api.investment_strategy_eligibility import check_strategy_paper_eligibility
from services.control_api.paper_guided_dto import (
    BASIS_MODEL,
    PREVIEW_MODEL,
    GuidedPaperError,
    validate,
)
from services.worker.paper_guided_preview import (
    assess_preview,
    canonical_hash,
    matches_request,
    project_preview,
    proof_basis,
)
from services.worker.paper_planning import decode_planning_inputs


class _StoredPaper:
    def __init__(self, value):
        self._snapshot = value

    def read_snapshot(self, _trace):
        return self._snapshot


def _selection(raw, symbol):
    now = datetime.fromisoformat(raw["observedAt"])
    snapshot, activation = raw.get("snapshot"), raw.get("activation")
    if not snapshot or not activation:
        return now, None, None, None, "LEDGER_NOT_PREPARED"
    status = snapshot["status"]
    if (
        snapshot["namespace"] != "alpaca-paper"
        or status["environment"] != "PAPER"
        or status["accountGeneration"] != raw["accountGeneration"]
    ):
        return now, None, None, None, "RISK_PRECHECK_UNAVAILABLE"
    if (
        status["operatingState"] != "RUNNING"
        or status["entryGateOpen"] is not True
        or status["blockers"]
        or symbol not in activation["symbols"]
    ):
        return now, None, None, None, "RISK_PRECHECK_BLOCKED"
    portfolio = snapshot.get("portfolio")
    if (
        status["setupState"] != "PREPARED"
        or status["providerVerification"] != "CONFIRMED"
        or not status.get("reconciledAt")
        or not snapshot.get("verificationOperationId")
        or not portfolio
        or portfolio["reconciliation"] != "CURRENT"
    ):
        return now, None, None, None, "RISK_PRECHECK_UNAVAILABLE"
    if not raw.get("state") or not raw.get("facts"):
        return now, None, None, None, "RISK_PRECHECK_UNAVAILABLE"
    state = _decode(MarketState, raw["state"])
    inputs = decode_planning_inputs(raw["facts"], state.id)
    if inputs is None or state.instrument_id != symbol:
        return now, None, None, None, "RISK_PRECHECK_UNAVAILABLE"
    basis = proof_basis(state, inputs, now, datetime.fromisoformat(activation["expiresAt"]))
    return now, state, inputs, basis, None if basis else "STALE_EVIDENCE"


class GuidedPaper:
    def __init__(self, store, *, evidence, catalogue=None):
        self.store = store
        self.evidence = evidence
        self.catalogue = catalogue if catalogue is not None else StrategyCatalog()

    def read_basis(self, actor, trace, symbol):
        raw = self.store.read_basis(actor, trace, symbol)
        now, _, _, basis, reason = _selection(raw, symbol)
        availability = (
            "AVAILABLE"
            if basis
            else "UNAVAILABLE"
            if reason
            in {
                "LEDGER_NOT_PREPARED",
                "RISK_PRECHECK_UNAVAILABLE",
            }
            else "BLOCKED"
        )
        return validate(
            BASIS_MODEL,
            {
                "schemaVersion": "1",
                "context": "ALPACA_PAPER",
                "symbol": symbol,
                "observedAt": utc_string(now),
                "availability": availability,
                "reasonCodes": [reason] if reason else [],
                "basis": basis,
            },
        )

    def _strategy(self, request, raw, actor, trace, now):
        provenance = request["provenance"]
        if provenance["origin"] == "PORTFOLIO":
            return None
        reference = provenance["historicalEvidence"]
        strategy, version, symbol = (
            provenance[k] for k in ("strategyId", "strategyVersion", "instrument")
        )
        if (
            symbol != request["terms"]["symbol"]
            or reference["kind"] != "REPORT"
            or self.evidence is None
            or raw.get("snapshot") is None
        ):
            raise GuidedPaperError(409, "STRATEGY_INELIGIBLE")
        try:
            entry = self.catalogue.read(strategy, version, utc_string(now))
            history = self.evidence(actor, strategy, version)
        except (BacktestError, StrategyVersionUnavailable) as error:
            raise GuidedPaperError(409, "STRATEGY_INELIGIBLE") from error
        if not entry or not any(
            row["status"] == "COMPLETE"
            and row["instrument"] == symbol
            and row["reportId"] == reference["id"]
            and row["resultVersion"] == reference["version"]
            for row in history["results"]
        ):
            raise GuidedPaperError(409, "STRATEGY_INELIGIBLE")
        expected, _ = check_strategy_paper_eligibility(
            _StoredPaper(raw["snapshot"]),
            strategy_id=strategy,
            version=version,
            symbol=symbol,
            registered_symbols=entry["instrumentReferences"],
            evidence=reference,
            trace_id=trace,
            now=now,
        )
        prior = provenance["eligibility"]
        if (
            expected is None
            or any(prior.get(key) != value for key, value in expected.items() if key != "checkedAt")
            or not datetime.fromisoformat(prior["checkedAt"])
            <= now
            < datetime.fromisoformat(prior["validUntil"])
        ):
            raise GuidedPaperError(409, "STRATEGY_INELIGIBLE")
        return datetime.fromisoformat(expected["validUntil"])

    def _draft(self, raw, request, identifier, actor, trace):
        now, state, inputs, basis, reason = _selection(raw, request["terms"]["symbol"])
        if basis is not None and not matches_request(request, basis):
            reason = "VERSION_CONFLICT"
        if request["terms"]["accountGeneration"] != raw.get("accountGeneration"):
            raise GuidedPaperError(409, "CONTEXT_MISMATCH")
        if datetime.fromisoformat(request["terms"]["expiresAt"]) <= now:
            raise GuidedPaperError(409, "PREVIEW_EXPIRED")
        expiry = datetime.fromisoformat(basis["validUntil"]) if basis is not None else None
        strategy_expiry = self._strategy(request, raw, actor, trace, now)
        if expiry is not None and strategy_expiry is not None:
            expiry = min(expiry, strategy_expiry)
        if reason:
            inputs = None
        assessment = assess_preview(
            request,
            reason,
            state,
            inputs,
            expiry,
            identifier=identifier,
            trace=trace,
            now=now,
        )
        return assessment, inputs, expiry, now

    def preview(self, actor, key, trace, request):
        def build(raw, identifier):
            assessment, inputs, expiry, now = self._draft(raw, request, identifier, actor, trace)
            return validate(
                PREVIEW_MODEL,
                project_preview(
                    request,
                    assessment,
                    inputs=inputs,
                    expiry=expiry,
                    identifier=identifier,
                    now=now,
                ),
            )

        return self.store.create_preview(actor, key, trace, request, build)

    def confirm(self, actor, key, trace, command):
        def recheck(raw, request, preview):
            if command["requestHash"] != canonical_hash(request):
                raise GuidedPaperError(409, "VERSION_CONFLICT")
            if preview["riskPrecheck"]["status"] != "PASSED_NON_BINDING":
                raise GuidedPaperError(409, "RISK_PRECHECK_BLOCKED")
            assessment, _, _, now = self._draft(raw, request, preview["previewId"], actor, trace)
            if now >= datetime.fromisoformat(preview["validUntil"]):
                raise GuidedPaperError(409, "PREVIEW_EXPIRED")
            if assessment.reason_code == "VERSION_CONFLICT":
                raise GuidedPaperError(409, "VERSION_CONFLICT")
            if assessment.reason_code is not None:
                raise GuidedPaperError(409, "RISK_PRECHECK_BLOCKED")

        return self.store.confirm(actor, key, trace, command, recheck)
