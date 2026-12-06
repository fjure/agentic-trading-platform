"""Bounded redacted activity over the supervisor's immutable Research history."""

from datetime import UTC, datetime

from sqlalchemy import text

from packages.agent_research.run_state import RunState
from packages.backtesting.jobs import BacktestError
from packages.domain.models import utc_string
from services.control_api.investment_portfolio import fingerprint

_CONTEXT = {"context": "RESEARCH", "namespace": "research"}
_RUN_STATES = frozenset(state.value for state in RunState)
_READ = text("""
    WITH history AS (
      SELECT e.occurred_at, 'research:run:' || r.run_id || ':' || e.version AS event_id,
        'RUN'::text AS kind,r.run_id::text AS source_id,e.version,e.state AS source_status,
        NULL::text AS actor_id, NULL::text AS run_id, NULL::bigint AS run_version,
        false AS reviewable
      FROM agent_research.run_events e JOIN agent_research.runs r USING(run_id)
      WHERE r.actor=:actor AND r.kind IN ('DIALOGUE','SCHEDULED','REEVALUATION')
        AND (CAST(:kind AS text) IS NULL OR :kind='RUN')
      UNION ALL
      SELECT (v.document#>>'{summary,createdAt}')::timestamptz,
        'research:report:' ||
          encode(sha256(convert_to(v.report_id || ':' || v.version,'UTF8')),'hex'),
        'REPORT',v.report_id,v.version,'PUBLISHED',v.actor,NULL,NULL,false
      FROM agent_research.report_versions v
      WHERE v.actor=:actor AND (CAST(:kind AS text) IS NULL OR :kind='REPORT')
      UNION ALL
      SELECT a.stamp,'research:approval:' || a.approval_id || ':' || a.version,
        'RUN',a.approval_id,a.version,a.status,
        CASE WHEN a.version=2 THEN CAST(:actor AS text) END,
        a.run_id,a.run_version,a.reviewable
      FROM agent_research.approval_activity(:actor) a
      WHERE CAST(:kind AS text) IS NULL OR :kind='RUN'
      UNION ALL
      SELECT e.occurred_at,'research:processing:' || g.receipt_id || ':' || e.revision,
        'RUN',g.receipt_id::text,e.revision,'PROCESSING_' || e.state,
        CASE WHEN e.state='AUTHORIZED' THEN g.actor END,r.run_id::text,NULL,false
      FROM agent_research.processing_events e
      JOIN agent_research.processing_grants g USING(receipt_id)
      JOIN agent_research.runs r ON r.run_id=g.run_id AND r.actor=g.actor
      WHERE r.actor=:actor AND r.kind='DIALOGUE' AND (CAST(:kind AS text) IS NULL OR :kind='RUN')
    ), visible AS (
      SELECT * FROM history WHERE occurred_at<CAST(:until AS timestamptz)
        AND (CAST(:since AS timestamptz) IS NULL OR occurred_at>=CAST(:since AS timestamptz))
    ), page AS (
      SELECT * FROM visible
      WHERE CAST(:before AS timestamptz) IS NULL OR
        (occurred_at,event_id COLLATE "C")<(CAST(:before AS timestamptz),:previous_id)
      ORDER BY occurred_at DESC,event_id COLLATE "C" DESC LIMIT :limit
    )
    SELECT count.total,page.* FROM (SELECT count(*) AS total FROM visible) count
    LEFT JOIN page ON true
    ORDER BY occurred_at DESC,event_id COLLATE "C" DESC
""")


def _projection(row):
    decision = row.run_id is not None
    source = {
        "kind": "EVIDENCE" if decision else row.kind,
        "id": row.source_id,
        "version": row.version,
    }
    state = row.source_status
    actions = []
    related = []
    title = "Research-Lauf aktualisiert"
    if decision:
        run = {"kind": "RUN", "id": row.run_id, "version": row.run_version}
        related.append(run)
        if state.startswith("PROCESSING_"):
            title = "Verarbeitungsfreigabe dokumentiert"
        else:
            title = "Experimentfreigabe dokumentiert"
            actions.append(
                {
                    "kind": "OPEN_APPROVAL" if row.reviewable else "OPEN_TASK",
                    "resource": source if row.reviewable else run,
                    "reasonCodes": [],
                }
            )
    elif row.kind == "REPORT" or state in _RUN_STATES:
        if row.kind == "REPORT":
            title = "Research-Bericht gespeichert"
        actions.append(
            {
                "kind": "OPEN_REPORT" if row.kind == "REPORT" else "OPEN_TASK",
                "resource": source,
                "reasonCodes": [],
            }
        )
    elif row.kind == "RUN":
        state = "UNKNOWN"
    return {
        "activityId": row.event_id,
        "occurredAt": utc_string(row.occurred_at),
        "kind": row.kind,
        "title": title,
        "sourceReference": source,
        "sourceStatus": state,
        "contextReference": _CONTEXT,
        "actorId": row.actor_id,
        "reasonCodes": [],
        "allowedActions": actions,
        "relatedReferences": related,
    }


def read_research_activity(reader, actor, scope, query):
    since, until, kind = (query.get(key) for key in ("from", "to", "kind"))
    revision = fingerprint([since, until, kind])

    def load(after, limit):
        before, previous_id, previous_count = after if after is not None else (None, None, None)
        with reader.engine.connect() as connection:
            rows = connection.execute(
                _READ,
                {
                    "actor": actor,
                    "kind": kind,
                    "since": since,
                    "until": until,
                    "before": before,
                    "previous_id": previous_id,
                    "limit": limit,
                },
            ).all()
        count = rows[0].total
        if after is not None and count != previous_count:
            raise BacktestError(409, "VERSION_CONFLICT")
        return [
            ([utc_string(row.occurred_at), row.event_id, count], _projection(row))
            for row in rows
            if row.event_id is not None
        ]

    page = reader.page("investment-activity:" + revision, query, actor, scope, load, nullable=True)
    return {
        "schemaVersion": "1",
        "snapshotId": "research:" + revision,
        "contextReference": _CONTEXT,
        "observedAt": utc_string(datetime.now(UTC)),
        "coverage": [
            {"sourceKind": item, "availability": "AVAILABLE", "reasonCodes": []}
            for item in ((kind,) if kind else ("RUN", "REPORT"))
        ],
        **page,
    }
