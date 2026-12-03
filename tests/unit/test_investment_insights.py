from copy import deepcopy

import pytest

from services.control_api.investment_insights import build_insights
from services.control_api.investment_portfolio import project

STAMP = "2026-01-01T00:00:00Z"


def view():
    return project(
        {
            "snapshot_id": "stored-ledger",
            "revision": 7,
            "as_of": STAMP,
            "observed_at": STAMP,
            "quality": "CURRENT",
            "generation": None,
            "reconciliation": "NOT_APPLICABLE",
            "currency": "USD",
            "cash": "0",
            "equity": "7",
            "exposure": "7",
            "positions": [
                {
                    "instrument": symbol,
                    "revision": revision,
                    "quantity": "1",
                    "average_price": "3",
                    "cost_basis": None,
                    "realized_pnl": None,
                }
                for symbol, revision in (("QQQ", 2), ("SPY", 3))
            ],
        },
        "FAKE",
        None,
        0,
        20,
    )[0]


def independently_valued():
    snapshot = view()
    for position, amount in zip(snapshot["positions"], ("2", "5"), strict=True):
        position["marketValue"].update(
            value=amount,
            asOf=STAMP,
            availability="AVAILABLE",
            reasonCodes=[],
            methodVersion="synthetic-valuation-v1",
        )
    snapshot["metrics"]["marketValue"].update(
        value="7",
        asOf=STAMP,
        availability="AVAILABLE",
        reasonCodes=[],
        methodVersion="synthetic-valuation-v1",
    )
    return snapshot


def find(result, title):
    return next(item for item in result["insights"] if item["title"] == title)


def test_observations_are_reproducible_and_do_not_invent_quotes_or_holdings():
    snapshot = view()
    unchanged = deepcopy(snapshot)
    analysis = build_insights(snapshot)
    assert analysis == build_insights(snapshot)
    assert snapshot == unchanged
    assert find(analysis, "Bestätigtes Cash")["metrics"][0]["value"] == "0"
    weights = find(analysis, "Positionsgewichte und Konzentration")
    assert weights["availability"] == "UNAVAILABLE" and weights["metrics"] == []
    assert weights["reasonCodes"] == ["VALUATION_NOT_AVAILABLE"]
    assert find(analysis, "Historische Performance")["reasonCodes"] == [
        "PERFORMANCE_HISTORY_NOT_AVAILABLE",
    ]
    overlap = find(analysis, "Mögliche Überschneidungen")
    assert overlap["availability"] == "UNAVAILABLE" and not overlap["metrics"]
    assert "offene Forschungsfrage" in overlap["explanation"]
    assert all(
        insight["periodEnd"] == STAMP and insight["inputReferences"]
        for insight in analysis["insights"]
    )
    assert all(
        insight["allowedActions"][0]["kind"] == "OPEN_PORTFOLIO" for insight in analysis["insights"]
    )


def test_positions_weights_use_an_independently_matched_same_revision_denominator():
    snapshot = independently_valued()
    analysis = build_insights(snapshot)
    positions = {
        f["title"]: f for f in analysis["insights"] if f["title"].startswith("Positionsgewicht")
    }
    assert positions["Positionsgewicht · QQQ"]["metrics"][0]["value"] == "0.285714285714285714"
    assert positions["Positionsgewicht · SPY"]["metrics"][0]["value"] == "0.714285714285714286"
    assert all([m["value"] for m in f["metrics"]][-1] == "7" for f in positions.values())
    largest = find(analysis, "Größtes Positionsgewicht")
    assert largest["reasonCodes"] == ["CONCENTRATION_OBSERVED", "VALUATION_COMPLETE"]
    assert [m["value"] for m in largest["metrics"]] == ["0.714285714285714286", "7"]


@pytest.mark.parametrize(
    "missing_proof", ["fx", "denominator", "stale", "revision", "duplicate", "partial"]
)
def test_incompleteness_invalidates_all_weights(missing_proof):
    snapshot = independently_valued()
    match missing_proof:
        case "fx":
            snapshot["positions"][0]["marketValue"]["nativeAmount"] = {
                "currency": "EUR",
                "value": "2",
                "asOf": STAMP,
                "availability": "AVAILABLE",
            }
        case "denominator":
            snapshot["metrics"]["marketValue"]["value"] = "8"
        case "stale":
            snapshot["quality"] = "STALE"
        case "revision":
            snapshot["positions"][0]["ledgerVersion"] += 1
        case "duplicate":
            snapshot["positions"][1]["marketValue"]["sourceReferences"] = snapshot["positions"][0][
                "marketValue"
            ]["sourceReferences"]
        case "partial":
            snapshot["positions"] = None
    insights = build_insights(snapshot)
    assert find(insights, "Positionsgewichte und Konzentration")["availability"] == "UNAVAILABLE"
    assert not any("CONCENTRATION_OBSERVED" in f["reasonCodes"] for f in insights["insights"])


def test_native_value_remains_in_its_source_currency_without_new_cash_value():
    snapshot = view()
    snapshot["metrics"]["cash"].update(
        value=None,
        availability="UNAVAILABLE",
        reasonCodes=["METHOD_INPUTS_UNAVAILABLE"],
        nativeAmount={
            "currency": "EUR",
            "value": "17.2",
            "asOf": STAMP,
            "availability": "AVAILABLE",
        },
    )
    result = find(build_insights(snapshot), "Bestätigtes Cash")
    assert result["availability"] == "UNAVAILABLE"
    assert result["metrics"][0]["value"] is None
    assert result["metrics"][0]["nativeAmount"]["value"] == "17.2"
    assert "CASH_OBSERVED" not in result["reasonCodes"]


def test_unavailable_source_retains_an_explicit_snapshot_reference():
    snapshot = view()
    snapshot.update(
        quality="UNAVAILABLE",
        blockers=["CAPABILITY_UNAVAILABLE"],
        asOf=None,
        portfolioLedgerVersion=None,
        sourceReferences=[],
        positions=None,
    )
    quality = find(build_insights(snapshot), "Datenqualität")
    assert quality["availability"] == "UNAVAILABLE"
    assert quality["reasonCodes"] == ["CAPABILITY_UNAVAILABLE"]
    assert quality["periodEnd"] is None
    assert quality["inputReferences"] == [
        {
            "kind": "SNAPSHOT",
            "id": snapshot["snapshotId"],
            "version": None,
        }
    ]
