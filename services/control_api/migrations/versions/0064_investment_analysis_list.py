"""List stored local analysis summaries without expanding ledger read permissions."""

from alembic import op

revision = "0064_investment_analysis_list"
down_revision = "0063_portfolio_processing"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    DO $analysis$ BEGIN
      IF current_database()='lab_paper_runtime' THEN RETURN; END IF;

      -- Documents allow both whole seconds and fractional UTC seconds.
      CREATE FUNCTION investment_experience.analysis_seek_time(stamp text) RETURNS text
      LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $seek$
        SELECT left(stamp,19)||'.'||rpad(split_part(rtrim(stamp,'Z'),'.',2),6,'0')
      $seek$;
      REVOKE ALL ON FUNCTION investment_experience.analysis_seek_time(text) FROM PUBLIC;

      CREATE INDEX analyses_actor_recent ON investment_experience.analyses
        (actor, (investment_experience.analysis_seek_time(document->>'createdAt')) COLLATE "C" DESC,
         analysis_id COLLATE "C" DESC);
      CREATE INDEX analyses_context_recent ON investment_experience.analyses
        (actor, (document#>>'{contextReference,context}'),
         (investment_experience.analysis_seek_time(document->>'createdAt')) COLLATE "C" DESC,
         analysis_id COLLATE "C" DESC);

      CREATE FUNCTION investment_experience.list_recent_analyses(
        p_actor text,p_context text,p_demo_id text,p_before_time text,
        p_before_id text,p_limit integer
      ) RETURNS jsonb
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $list$
        SELECT CASE WHEN current_setting('role')='atl_control_api'
          AND p_limit BETWEEN 1 AND 101
          AND ((p_before_time IS NULL)=(p_before_id IS NULL))
          AND (p_demo_id IS NULL OR p_context='DEMO')
          THEN (
            SELECT COALESCE(jsonb_agg(summary ORDER BY seek_time DESC,analysis_id DESC),'[]'::jsonb)
            FROM (
              SELECT a.analysis_id COLLATE "C" AS analysis_id,
                investment_experience.analysis_seek_time(a.document->>'createdAt')
                  COLLATE "C" AS seek_time,
                jsonb_build_object(
                  'analysisId',a.analysis_id,'version',a.document->'version',
                  'createdAt',a.document->'createdAt','contextReference',a.document->'contextReference',
                  'snapshotId',a.document->'snapshotId','snapshotVersion',a.document->'snapshotVersion',
                  'methodVersion',a.document->'methodVersion','traceId',a.document->'traceId'
                ) AS summary
              FROM investment_experience.analyses a
              WHERE a.actor=p_actor
                AND (p_context IS NULL OR a.document#>>'{contextReference,context}'=p_context)
                AND (p_demo_id IS NULL OR a.document#>>'{contextReference,demoRunId}'=p_demo_id)
                AND (p_before_time IS NULL OR (
                  investment_experience.analysis_seek_time(a.document->>'createdAt') COLLATE "C",
                  a.analysis_id COLLATE "C"
                ) < (
                  investment_experience.analysis_seek_time(p_before_time) COLLATE "C",
                  p_before_id COLLATE "C"
                ))
              ORDER BY seek_time DESC,analysis_id DESC
              LIMIT p_limit
            ) candidates
          )
        END
      $list$;
      REVOKE ALL ON FUNCTION investment_experience.list_recent_analyses(
        text,text,text,text,text,integer) FROM PUBLIC;
      GRANT EXECUTE ON FUNCTION investment_experience.list_recent_analyses(
        text,text,text,text,text,integer) TO atl_control_api;
    END $analysis$;
    """)
    op.execute("""
    CREATE FUNCTION agent_research.task_approval_reference(p_run uuid,p_actor text)
      RETURNS TABLE(approval_id uuid,batch_id uuid)
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
      SELECT a.approval_id,a.batch_id
      FROM agent_research.quant_approvals a
      JOIN agent_research.runs r ON r.run_id=a.run_id AND r.actor=a.actor
      WHERE a.run_id=p_run AND a.actor=p_actor AND (
        (r.state='WAITING_FOR_APPROVAL' AND a.consumed_at IS NULL
         AND a.binding->>'runVersion'=r.version::text AND a.expires_at>statement_timestamp()
         AND NOT EXISTS (SELECT FROM agent_research.control_approval_rejections x
                         WHERE x.approval_id=a.approval_id))
        OR (r.state='WAITING_FOR_BATCH' AND a.batch_id::text=r.checkpoint_ref)
      )
      ORDER BY a.consumed_at DESC NULLS LAST,a.approval_id LIMIT 1
    $$;
    REVOKE ALL ON FUNCTION agent_research.task_approval_reference(uuid,text) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION agent_research.task_approval_reference(uuid,text)
      TO atl_agent_research;
    """)


def downgrade():
    op.execute("""
    DROP FUNCTION agent_research.task_approval_reference(uuid,text);
    DO $analysis$ BEGIN
      IF current_database()='lab_paper_runtime' THEN RETURN; END IF;
      DROP FUNCTION investment_experience.list_recent_analyses(text,text,text,text,text,integer);
      DROP INDEX investment_experience.analyses_context_recent;
      DROP INDEX investment_experience.analyses_actor_recent;
      DROP FUNCTION investment_experience.analysis_seek_time(text);
    END $analysis$;
    """)
