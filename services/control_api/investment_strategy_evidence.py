"""Read-only, actor-bound projection of immutable Quant Lab phase evidence."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from packages.backtesting.experiment import PHASE_ROLES
from packages.backtesting.experiment_metrics import LIMITATIONS
from packages.backtesting.jobs import BacktestError
from packages.backtesting.models import fingerprint
from packages.domain.models import utc_string

HISTORY_PATH = "/internal/strategy-evidence"
RESULT_LIMIT = 20
STRATEGY_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_DECIMAL = re.compile(r"-?(0|[1-9][0-9]{0,19})(\.[0-9]{1,18})?")
_CODE = re.compile(r"[A-Z0-9_]{1,80}")

_Opaque = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]
_Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
_Decimal = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]{0,19})(\.[0-9]{1,18})?$")]
_Code = Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,80}$")]
_Stamp = Annotated[str, Field(pattern=r"^[0-9-]+T[0-9:.]+Z$")]
_Revision = Annotated[int, Field(ge=1, le=2**53 - 1)]

HistoryStatus = Literal[
    "COMPLETE", "BLOCKED", "FAILED",
    "NOT_EVALUATED_BY_PROTOCOL", "NOT_EVALUATED_NO_SELECTION",
]


class StrategyEvidenceResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    resultId: _Opaque
    resultVersion: _Revision
    batchId: _Opaque
    reportId: _Opaque | None
    candidateId: _Digest
    candidateRole: Literal["SEARCH", "FLAT_REFERENCE", "BUY_HOLD_REFERENCE"]
    instrument: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9.-]{0,31}$")]
    researchMode: Literal["STRICT_PIT", "RETROSPECTIVE_EXPLORATORY"]
    researchRole: Literal[
        "IN_SAMPLE_ANALYSIS", "PARAMETER_SELECTION", "WALK_FORWARD_OOS", "FINAL_HOLDOUT",
    ]
    startAt: _Stamp
    endAt: _Stamp
    completedAt: _Stamp | None
    datasetRevision: _Digest
    phaseRevision: _Digest
    feeUsd: _Decimal
    slippageBps: _Decimal
    status: HistoryStatus
    comparisonKey: _Digest | None
    netReturn: _Decimal | None
    maxDrawdown: _Decimal | None
    reasonCodes: Annotated[list[_Code], Field(max_length=20)]
    limitations: Annotated[list[_Code], Field(max_length=20)]


class StrategyEvidencePage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    results: Annotated[list[StrategyEvidenceResult], Field(max_length=RESULT_LIMIT)]


_PHASES = dict(PHASE_ROLES)
_QUERY = text("""
    SELECT l.candidate_id, l.role, l.status, l.fingerprint, b.batch_id, b.status AS batch_status,
           s.fingerprint AS dataset_digest, p.fingerprint AS phase_digest,
           d.body->>'symbol' AS symbol, d.body->>'researchMode' AS mode,
           d.body->>'feeUsd' AS fee, d.body->>'slippageBps' AS slippage,
           p.phase, p.fold_index, p.start_at, p.end_at,
           s.body#>>'{manifestReference,comparisonFingerprint}' AS snapshot_comparison,
           e.body#>>'{comparison,comparisonFingerprint}' AS report_comparison,
           e.body#>>'{comparison,status}' AS comparison_status,
           COALESCE(l.body->'reasonCodes',jsonb_build_array(l.body->>'errorCode')) AS reasons,
           CASE WHEN l.status='COMPLETE' THEN report.report_id END AS report_id,
           CASE WHEN l.status='COMPLETE' THEN report.published_at END AS published_at,
           r.body#>'{metrics,netReturn}' AS net_return,
           r.body#>'{metrics,maxDrawdown}' AS max_drawdown,
           r.body#>'{metrics,activityWarnings,codes}' AS activity_warnings
    FROM backtest.experiment_batches b
    JOIN backtest.experiment_definitions d USING(definition_id)
    JOIN backtest.experiment_result_links l USING(batch_id)
    JOIN backtest.experiment_candidates c
      ON c.definition_id=d.definition_id AND c.candidate_id=l.candidate_id AND c.role=l.role
    JOIN backtest.experiment_snapshots s USING(batch_id)
    JOIN backtest.experiment_phase_bindings p USING(batch_id,phase_key)
    LEFT JOIN backtest.experiment_reports e USING(batch_id)
    LEFT JOIN backtest.results r USING(run_id)
    LEFT JOIN backtest.retrospective_reports report
      ON report.report_id=l.reliability_report_id AND report.run_id=l.run_id
      AND report.quant_batch_id=b.batch_id AND report.quant_phase_key=l.phase_key
    WHERE b.actor=:actor AND d.actor=:actor
      AND b.status IN ('SUCCEEDED','BLOCKED','FAILED')
      AND c.body->>'strategyId'=:strategy_id AND c.body->>'version'=:version
    ORDER BY b.accepted_at DESC,b.batch_id DESC,
      CASE p.phase WHEN 'holdout' THEN 0 WHEN 'test' THEN 1 WHEN 'validation' THEN 2 ELSE 3 END,
      p.fold_index DESC NULLS LAST,l.role COLLATE "C",l.candidate_id COLLATE "C"
    LIMIT :limit
""")


def _metric(value):
    if not isinstance(value, dict) or value.get("status") != "VALID":
        return None
    exact = value.get("value")
    return exact if type(exact) is str and _DECIMAL.fullmatch(exact) else None


def _codes(value):
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(code for code in value if isinstance(code, str)
                              and _CODE.fullmatch(code)))[:20]


def _projection(row):
    complete = row["status"] == "COMPLETE"
    report = str(row["report_id"]) if row["report_id"] is not None else None
    if complete and (report is None or row["published_at"] is None):
        raise ValueError("completed Quant result has no bound report")
    net_return = _metric(row["net_return"]) if complete else None
    max_drawdown = _metric(row["max_drawdown"]) if complete else None
    start, end = utc_string(row["start_at"]), utc_string(row["end_at"])
    basis = row["snapshot_comparison"]
    comparison_key = None
    if (
        complete and row["batch_status"] == "SUCCEEDED" and row["comparison_status"] == "COMPLETE"
        and isinstance(basis, str) and _DIGEST.fullmatch(basis)
        and basis == row["report_comparison"]
        and net_return is not None and max_drawdown is not None
    ):
        # The existing Quant comparison binding includes policy, data revisions,
        # costs, seed data, protocol, method and build. Bind the actual
        # displayed revisions as well, so different evidence hashes stay apart.
        comparison_key = fingerprint((
            "ief-quant-phase-comparison-v1", basis, row["dataset_digest"], row["phase_digest"],
            row["symbol"], row["mode"], row["phase"], row["fold_index"], start, end,
            row["fee"], row["slippage"],
        ))
    limitations = [*LIMITATIONS, "PHASE_RESETS", "NOT_TRAINABLE"]
    if row["mode"] == "RETROSPECTIVE_EXPLORATORY":
        limitations += ["NOT_STRICT_PIT", "EX_POST_REVISIONS", "SURVIVORSHIP_BIAS"]
    if complete:
        limitations = _codes([
            *limitations, *_codes(row["net_return"].get("limitations") if net_return else None),
            *_codes(row["max_drawdown"].get("limitations") if max_drawdown else None),
            *_codes(row["activity_warnings"]),
        ])
    reasons = _codes(row["reasons"])
    if not complete and not reasons:
        reasons = [row["status"]]
    return StrategyEvidenceResult(
        resultId=report or f"result:{row['fingerprint']}",
        resultVersion=1,
        batchId=str(row["batch_id"]),
        reportId=report,
        candidateId=row["candidate_id"],
        candidateRole=row["role"],
        instrument=row["symbol"],
        researchMode=row["mode"],
        researchRole=_PHASES[row["phase"]],
        startAt=start,
        endAt=end,
        completedAt=utc_string(row["published_at"]) if row["published_at"] else None,
        datasetRevision=row["dataset_digest"],
        phaseRevision=row["phase_digest"],
        feeUsd=row["fee"],
        slippageBps=row["slippage"],
        status=row["status"],
        comparisonKey=comparison_key,
        netReturn=net_return,
        maxDrawdown=max_drawdown,
        reasonCodes=reasons,
        limitations=limitations,
    )


def read_strategy_evidence(storage, strategy_id: str, version: int, *, actor: str):
    """Use the existing research connection and grants without running a job."""
    if actor != "local-operator":
        raise BacktestError(403, "FORBIDDEN")
    if (
        not isinstance(strategy_id, str) or not STRATEGY_ID.fullmatch(strategy_id)
        or type(version) is not int or not 1 <= version <= 2**53 - 1
    ):
        raise BacktestError(400, "INVALID_REQUEST")
    try:
        # A single SELECT is pinned to one MVCC statement snapshot.
        with storage.transaction() as connection:
            rows = connection.execute(_QUERY, {
                "actor": actor, "strategy_id": strategy_id, "version": str(version),
                "limit": RESULT_LIMIT,
            }).mappings().all()
        return StrategyEvidencePage(results=[_projection(row) for row in rows]).model_dump()
    except (SQLAlchemyError, ValueError, KeyError) as error:
        raise BacktestError(503, "UNAVAILABLE") from error
