"""Read-only, version-bound navigation eligibility for a strategy in the Paper workspace."""

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import get_args

from packages.domain.models import utc_string, utc_time

from .paper_commands import PaperCommandError
from .paper_dto import Symbol, read_stamp

_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_MAX_VERSION = 9007199254740991
_PAPER_SYMBOLS = frozenset(get_args(Symbol))
_PROFILE_REVISIONS = (
    "accountGeneration",
    "credentialGeneration",
    "policyVersion",
    "profileVersion",
    "budgetVersion",
    "limitPolicyVersion",
)


def _revision(value):
    return type(value) is int and 1 <= value <= _MAX_VERSION


def _reference(kind, identity, revision):
    return {"kind": kind, "id": identity, "version": revision}


def _identity(value):
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _report_reference(evidence):
    return (
        isinstance(evidence, dict)
        and set(evidence) == {"kind", "id", "version"}
        and evidence["kind"] == "REPORT"
        and _identity(evidence["id"])
        and _revision(evidence["version"])
    )


def _timestamp(value):
    return datetime.fromisoformat(read_stamp(value))


def _valid_window(evidence, now):
    return _timestamp(evidence["observedAt"]) <= now < _timestamp(evidence["validUntil"])


def _current_market(snapshot, symbol, now):
    matches = [item for item in snapshot["markets"] if item.get("symbol") == symbol]
    if len(matches) != 1:
        return None, "CAPABILITY_UNAVAILABLE"
    market = matches[0]
    capability, quote, session = (market.get(key) for key in ("capability", "quote", "session"))
    if (
        not all(isinstance(item, dict) for item in (capability, quote, session))
        or not _identity(market.get("marketStateId"))
        or not _identity(quote.get("quoteId"))
        or capability.get("limitOrderConfirmed") is not True
    ):
        return None, "CAPABILITY_UNAVAILABLE"
    if (
        not _revision(capability.get("version"))
        or not _revision(session.get("version"))
        or capability["version"] != quote.get("sourceCapabilityVersion")
        or quote.get("sourceId") != "alpaca-market-data:iex"
    ):
        return None, "SNAPSHOT_INCONSISTENT"
    if not all(_valid_window(item, now) for item in (capability, quote, session)) or _timestamp(
        quote["providerTime"]
    ) > _timestamp(quote["observedAt"]):
        return None, "STALE_EVIDENCE"
    if session.get("open") is not True or not (
        _timestamp(session["startsAt"]) <= now < _timestamp(session["endsAt"])
    ):
        return None, "RISK_PRECHECK_BLOCKED"
    return market, None


def _eligibility(
    profile, status, portfolio, market, verified, *, strategy_id, version, symbol, evidence, now
):
    capability, quote, session = (market[key] for key in ("capability", "quote", "session"))
    valid_until = min(
        *(_timestamp(item["validUntil"]) for item in (capability, quote, session)),
        _timestamp(session["endsAt"]),
    )
    # A new read of identical evidence preserves identity. This is a
    # navigation reference, not a signature or a transferable approval.
    material = {
        "strategy": [strategy_id, version],
        "instrument": symbol,
        "report": evidence,
        "profile": {key: profile[key] for key in _PROFILE_REVISIONS},
        "verification": verified,
        "reconciledAt": status["reconciledAt"],
        "ledger": [portfolio["ledgerVersion"], portfolio["asOf"]],
        "marketState": market["marketStateId"],
        "capability": capability,
        "session": session,
        "quote": quote,
    }
    digest = sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "status": "ELIGIBLE",
        "instrument": symbol,
        "eligibilityId": f"paper-strategy-{digest}",
        "revision": 1,
        "checkedAt": utc_string(now),
        "validUntil": utc_string(valid_until),
        "accountGeneration": profile["accountGeneration"],
        "policyVersion": profile["policyVersion"],
        "dataReferences": [
            evidence,
            _reference("LEDGER", "paper-portfolio", portfolio["ledgerVersion"]),
            _reference("MARKET_EVIDENCE", market["marketStateId"], session["version"]),
            _reference("MARKET_EVIDENCE", quote["quoteId"], capability["version"]),
        ],
        "approvalReferences": [
            _reference("EVIDENCE", "paper-trading-profile", profile["profileVersion"]),
            _reference("OPERATION", verified, None),
        ],
        "reasonCodes": [],
    }


def check_strategy_paper_eligibility(
    paper,
    *,
    strategy_id,
    version,
    symbol,
    registered_symbols,
    evidence,
    trace_id,
    now=None,
):
    """Check a report reference already resolved by the authenticated strategy reader.

    The report argument identifies that actor's exact strategy/version/instrument
    history. The Paper port reads only stored evidence for the current checked
    context. Neither source can authorize Preview, Risk or Execution.
    """
    checked_at = utc_time(now if now is not None else datetime.now(UTC))

    def result(state, *reasons, eligibility=None):
        return eligibility, {
            "status": state,
            "instrument": symbol,
            "checkedAt": utc_string(checked_at),
            "reasonCodes": list(reasons),
        }

    if symbol not in registered_symbols or symbol not in _PAPER_SYMBOLS:
        return result("BLOCKED", "STRATEGY_INELIGIBLE")
    if not _identity(strategy_id) or not _revision(version):
        return result("BLOCKED", "STRATEGY_INELIGIBLE")
    if not _report_reference(evidence):
        return result("BLOCKED", "NO_RESULTS")
    if paper is None:
        return result("UNAVAILABLE", "CAPABILITY_UNAVAILABLE")
    try:
        snapshot = paper.read_snapshot(trace_id)
    except PaperCommandError:
        return result("UNAVAILABLE", "CAPABILITY_UNAVAILABLE")
    checked_at = utc_time(now if now is not None else datetime.now(UTC))

    try:
        profile = snapshot["profile"]
        status = snapshot["status"]
        if (
            snapshot["namespace"] != "alpaca-paper"
            or profile["namespace"] != "alpaca-paper"
            or status["namespace"] != "alpaca-paper"
            or status["environment"] != "PAPER"
        ):
            return result("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")
        if _timestamp(snapshot["observedAt"]) > checked_at:
            return result("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")
        if (
            profile["configured"] is not True
            or profile["strategy"] != strategy_id
            or profile["strategyVersion"] != f"{strategy_id}.v{version}"
        ):
            return result("BLOCKED", "STRATEGY_INELIGIBLE")
        if not all(_revision(profile.get(key)) for key in _PROFILE_REVISIONS) or any(
            profile[key] != status[key] for key in ("accountGeneration", "credentialGeneration")
        ):
            return result("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")

        verified = snapshot.get("verificationOperationId")
        if (
            status["setupState"] != "PREPARED"
            or status["providerVerification"] != "CONFIRMED"
            or status["marketDataFeed"] != "IEX"
            or not _identity(verified)
        ):
            return result("BLOCKED", "CAPABILITY_UNAVAILABLE")
        portfolio = snapshot.get("portfolio")
        if (
            not portfolio
            or portfolio.get("reconciliation") != "CURRENT"
            or not status["reconciledAt"]
        ):
            return result("BLOCKED", "RECONCILIATION_REQUIRED")
        if not _revision(portfolio.get("ledgerVersion")):
            return result("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")
        if (
            portfolio.get("quality") != "VALID"
            or _timestamp(portfolio["asOf"]) > checked_at
            or _timestamp(status["reconciledAt"]) > checked_at
        ):
            return result("BLOCKED", "STALE_EVIDENCE")
        if (
            status["operatingState"] != "RUNNING"
            or status["entryGateOpen"] is not True
            or status["blockers"]
        ):
            return result("BLOCKED", "RISK_PRECHECK_BLOCKED")
        market, reason = _current_market(snapshot, symbol, checked_at)
        if reason is not None:
            return result("BLOCKED", reason)
        eligibility = _eligibility(
            profile,
            status,
            portfolio,
            market,
            verified,
            strategy_id=strategy_id,
            version=version,
            symbol=symbol,
            evidence=evidence,
            now=checked_at,
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return result("UNAVAILABLE", "SNAPSHOT_INCONSISTENT")
    return result("ELIGIBLE", eligibility=eligibility)
