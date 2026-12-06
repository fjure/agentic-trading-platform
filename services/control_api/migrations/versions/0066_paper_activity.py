"""Read immutable Paper events for the proven current local-operator account."""

from alembic import op

revision = "0066_paper_activity"
down_revision = "0065_paper_guided"
branch_labels = None
depends_on = None

SIGNATURE = "text,text,integer,timestamptz,timestamptz,text,text,text,timestamptz,timestamptz"


def upgrade():
    op.execute("""
    DO $local$ BEGIN
      IF current_database()='lab_paper_runtime' THEN RETURN; END IF;
      CREATE FUNCTION investment_experience.preference_activity(
        p_actor text,p_context text,p_demo_id text,p_from timestamptz,p_to timestamptz,
        p_before timestamptz,p_id text,p_limit integer
      ) RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $activity$
        SELECT CASE WHEN current_setting('role')='atl_control_api' AND p_limit BETWEEN 1 AND 101
          AND ((p_before IS NULL)=(p_id IS NULL)) THEN coalesce((
          SELECT jsonb_agg(row_to_json(events) ORDER BY stamp DESC,id DESC) FROM (
            SELECT r.created_at AS stamp, r.response_body->'version' AS version,
              ('preferences:'||lpad(r.response_body->>'version',20,'0')) COLLATE "C" AS id
            FROM investment_experience.preference_receipts r
            WHERE r.actor=p_actor AND r.response_body#>>'{contextReference,context}'=p_context
              AND (r.response_body#>>'{contextReference,demoRunId}') IS NOT DISTINCT FROM p_demo_id
              AND (p_from IS NULL OR r.created_at>=p_from) AND r.created_at<p_to
              AND (p_before IS NULL OR (r.created_at,('preferences:'||lpad(
                r.response_body->>'version',20,'0')) COLLATE "C")<(p_before,p_id COLLATE "C"))
            ORDER BY stamp DESC,id DESC LIMIT p_limit
          ) events
        ),'[]'::jsonb) END
      $activity$;
      REVOKE ALL ON FUNCTION investment_experience.preference_activity(
        text,text,text,timestamptz,timestamptz,timestamptz,text,integer) FROM PUBLIC;
      GRANT EXECUTE ON FUNCTION investment_experience.preference_activity(
        text,text,text,timestamptz,timestamptz,timestamptz,text,integer) TO atl_control_api;
      CREATE FUNCTION investment_experience.activity_watermark(
        p_actor text,p_context text,p_demo_id text,p_kind text,p_from text,p_to text
      ) RETURNS text LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $watermark$
        SELECT CASE WHEN current_setting('role')='atl_control_api' THEN
          (SELECT count(*) FROM investment_experience.analyses a
           WHERE (p_kind IS NULL OR p_kind='ANALYSIS') AND a.actor=p_actor
             AND a.document#>>'{contextReference,context}'=p_context
             AND (a.document#>>'{contextReference,demoRunId}') IS NOT DISTINCT FROM p_demo_id
             AND (p_from IS NULL OR investment_experience.analysis_seek_time(a.document->>'createdAt')
               COLLATE "C">=investment_experience.analysis_seek_time(p_from) COLLATE "C")
             AND investment_experience.analysis_seek_time(a.document->>'createdAt')
               COLLATE "C"<investment_experience.analysis_seek_time(p_to) COLLATE "C")::text ||
          ':' ||
          (SELECT count(*) FROM investment_experience.preference_receipts r
           WHERE (p_kind IS NULL OR p_kind='PREFERENCES') AND r.actor=p_actor
             AND r.response_body#>>'{contextReference,context}'=p_context
             AND (r.response_body#>>'{contextReference,demoRunId}') IS NOT DISTINCT FROM p_demo_id
             AND (p_from IS NULL OR r.created_at>=p_from::timestamptz)
             AND r.created_at<p_to::timestamptz)::text END
      $watermark$;
      REVOKE ALL ON FUNCTION investment_experience.activity_watermark(
        text,text,text,text,text,text) FROM PUBLIC;
      GRANT EXECUTE ON FUNCTION investment_experience.activity_watermark(
        text,text,text,text,text,text) TO atl_control_api;
      CREATE FUNCTION agent_research.approval_activity(p_actor text)
      RETURNS TABLE(stamp timestamptz,approval_id text,run_id text,run_version bigint,
        version bigint,status text,reviewable boolean)
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $approvals$
        SELECT event.stamp,a.approval_id::text,r.run_id::text,(a.binding->>'runVersion')::bigint,
          event.version,event.status,event.version=1 AND a.consumed_at IS NULL
            AND x.decided_at IS NULL AND r.state='WAITING_FOR_APPROVAL'
            AND r.version=(a.binding->>'runVersion')::bigint AND a.expires_at>statement_timestamp()
        FROM agent_research.quant_approvals a
        JOIN agent_research.runs r ON r.run_id=a.run_id AND r.actor=a.actor
        JOIN agent_research.run_events e ON e.run_id=r.run_id
          AND e.version=(a.binding->>'runVersion')::bigint
        LEFT JOIN agent_research.control_approval_rejections x USING(approval_id)
        CROSS JOIN LATERAL (VALUES
          (e.occurred_at,1::bigint,'APPROVAL_REQUESTED'),
          (a.consumed_at,2::bigint,'APPROVAL_APPROVED'),
          (x.decided_at,2::bigint,'APPROVAL_REJECTED')
        ) event(stamp,version,status)
        WHERE current_setting('role')='atl_agent_research' AND a.actor=p_actor
          AND event.stamp IS NOT NULL
      $approvals$;
      REVOKE ALL ON FUNCTION agent_research.approval_activity(text) FROM PUBLIC;
      GRANT EXECUTE ON FUNCTION agent_research.approval_activity(text) TO atl_agent_research;
    END $local$;
    """)
    op.execute(f"""
    DO $migration$ BEGIN
      IF current_database()<>'lab_paper_runtime' THEN RETURN; END IF;
      CREATE FUNCTION public.paper_activity_read(
        p_actor text,p_trace text,p_limit integer,p_anchor timestamptz,p_before_at timestamptz,
        p_before_id text,p_watermark text,p_kind text,p_since timestamptz,p_until timestamptz
      ) RETURNS jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $activity$ {_READ} $activity$;
      REVOKE ALL ON FUNCTION public.paper_activity_read({SIGNATURE}) FROM PUBLIC;
      IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='atl_paper_control_api') THEN
        GRANT EXECUTE ON FUNCTION public.paper_activity_read({SIGNATURE}) TO atl_paper_control_api;
      END IF;
    END $migration$;
    """)


_READ = """
DECLARE anchor timestamptz:=coalesce(p_anchor,statement_timestamp()); result jsonb;
BEGIN
 IF current_database()<>'lab_paper_runtime' OR session_user<>'atl_paper_control_api_login'
  OR current_setting('role')<>'atl_paper_control_api' OR p_actor IS DISTINCT FROM 'local-operator'
  THEN RETURN NULL; END IF;
 IF p_trace IS NULL OR p_trace !~ '^[0-9a-f]{32}$'
  OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 100
  OR NOT isfinite(anchor) OR anchor>statement_timestamp()
  OR (p_anchor IS NULL AND (p_before_at IS NOT NULL OR p_watermark IS NOT NULL))
  OR (p_before_at IS NULL)<>(p_before_id IS NULL)
  OR (p_before_at IS NOT NULL AND p_watermark IS NULL)
  OR (p_before_at IS NOT NULL AND (NOT isfinite(p_before_at) OR p_before_at>anchor
    OR p_before_id !~ '^[A-Za-z0-9._:-]{1,128}$'))
  OR (p_watermark IS NOT NULL AND p_watermark !~ '^[0-9a-f]{64}$')
  OR (p_kind IS NOT NULL AND p_kind NOT IN
      ('PAPER_OPERATION','ORDER','FILL','RECONCILIATION','CONTROL'))
  OR (p_since IS NOT NULL AND NOT isfinite(p_since))
  OR (p_until IS NOT NULL AND NOT isfinite(p_until))
  OR p_since>=p_until THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;

 WITH scope AS MATERIALIZED (
  SELECT w.account_generation,b.confirmed_at,prep.id AS preparation_id,
   prep.payload->>'verificationOperationId' AS verification_id
  FROM public.paper_workflow_state w
  JOIN public.paper_initial_bases b ON b.account_id='paper'
  JOIN public.paper_commands prep ON prep.id=b.operation_id
  JOIN public.broker_account_bindings bind ON bind.account_id=b.account_id
   AND bind.provider_account_id=w.pinned_account_id
  JOIN public.paper_reconciliation_baselines baseline ON baseline.account_id=b.account_id
   AND baseline.provider_account_id=w.pinned_account_id
  WHERE w.singleton AND w.account_generation>0
    AND prep.operation_type='PREPARE_LEDGER' AND prep.status='SUCCEEDED'
    AND prep.actor_id=p_actor AND b.actor_id=p_actor
    AND prep.payload->'accountGeneration'=to_jsonb(w.account_generation)
 ), commands AS MATERIALIZED (
  SELECT c.* FROM scope s CROSS JOIN public.paper_commands c
  WHERE c.actor_id=p_actor AND (
   c.id=s.preparation_id OR
   (c.operation_type='VERIFY_CONNECTION' AND c.id::text=s.verification_id) OR
   (c.accepted_at>=s.confirmed_at AND (
    c.payload->'accountGeneration'=to_jsonb(s.account_generation) OR
    c.operation_type IN ('PAUSE','STOP','KILL')
   ))
  )
 ), orders AS MATERIALIZED (
  SELECT bo.id, human.id AS operation_id
  FROM scope s
  JOIN public.paper_activations a ON a.account_generation=s.account_generation
  JOIN commands starter ON starter.id=a.operation_id AND starter.operation_type='START'
  JOIN public.paper_proposal_activations pa ON pa.activation_id=a.id
  JOIN public.trade_proposals p ON p.id=pa.proposal_id
  JOIN public.order_intents oi ON oi.proposal_id=p.id AND oi.account_id='paper'
  JOIN public.broker_orders bo ON bo.intent_id=oi.id AND bo.adapter='alpaca-paper'
  LEFT JOIN public.paper_human_requests h ON h.id=p.human_request_id
  LEFT JOIN commands human ON human.id=h.operation_id AND human.operation_type='PLACE_LIMIT_ORDER'
  WHERE p.human_request_id IS NULL OR human.id IS NOT NULL
 ), source_rows AS (
  SELECT 'command:'||e.id AS event_id,e.occurred_at AS stamp,
   CASE WHEN c.operation_type IN ('START','PAUSE','STOP','KILL') THEN 'CONTROL'
      ELSE 'PAPER_OPERATION' END AS kind,
   c.operation_type AS action,
   CASE WHEN e.event_type='ATTEMPT_STARTED' THEN 'RUNNING' ELSE e.event_type END AS status,
   c.id::text AS source_id, c.accepted_generation AS version,
   c.actor_id AS actor,
   NULL::text AS related_order,
   CASE WHEN c.operation_type='PLACE_LIMIT_ORDER' THEN c.id::text END AS trade_operation,
   CASE WHEN e.event_type='BLOCKED' THEN c.error_code END AS reason,
   NULL::text AS report_id
  FROM commands c JOIN public.paper_command_events e ON e.operation_id=c.id
  WHERE e.event_type IN ('ACCEPTED','LATCH_CLOSED','ATTEMPT_STARTED','BLOCKED','SUCCEEDED')
   AND (p_kind IS NULL OR p_kind=CASE WHEN c.operation_type IN ('START','PAUSE','STOP','KILL')
    THEN 'CONTROL' ELSE 'PAPER_OPERATION' END)
  UNION ALL
  SELECT 'order:'||r.id,r.occurred_at,'ORDER',NULL,r.status,o.id,NULL,
   (SELECT a.actor_id FROM public.audit_events a WHERE a.entity_id=r.id AND a.trace_id=r.trace_id
     AND a.entity_version=1 AND a.actor_id IN ('execution-submit','execution-reconciliation')
    ORDER BY a.occurred_at,a.id LIMIT 1),
   NULL,o.operation_id::text,r.reason_code,r.id
  FROM orders o JOIN public.execution_reports r ON r.order_id=o.id AND r.adapter='alpaca-paper'
  WHERE p_kind IS NULL OR p_kind='ORDER'
  UNION ALL
  SELECT 'fill:'||f.id,f.occurred_at,'FILL',NULL,'CONFIRMED',f.id,1,f.actor_id,o.id,
   o.operation_id::text,NULL,NULL
  FROM orders o JOIN public.paper_activity_evidence f ON f.order_id=o.id
   AND f.account_id='paper' AND f.activity_kind='FILL'
  WHERE p_kind IS NULL OR p_kind='FILL'
  UNION ALL
  SELECT 'reconciliation:'||r.id,r.observed_at,'RECONCILIATION',NULL,
   CASE WHEN r.ready THEN 'CURRENT' ELSE 'RECONCILIATION_REQUIRED' END,r.id,r.context_version,
   r.actor_id,NULL,NULL,r.reason_code,NULL
  FROM scope s JOIN public.paper_reconciliation_receipts r ON r.account_id='paper'
   AND r.observed_at>=s.confirmed_at
  WHERE p_kind IS NULL OR p_kind='RECONCILIATION'
 ), bounded AS MATERIALIZED (
  SELECT *, 'paper:'||encode(sha256(convert_to(event_id,'UTF8')),'hex') AS id
  FROM source_rows WHERE stamp<=anchor AND (p_since IS NULL OR stamp>=p_since)
   AND (p_until IS NULL OR stamp<p_until)
 ), identity AS (
  SELECT (SELECT account_generation FROM scope) AS generation,
   encode(sha256(convert_to(jsonb_build_array('paper-activity-v1',p_actor,
    (SELECT account_generation FROM scope),public.paper_read_time(anchor),p_kind,
    public.paper_read_time(p_since),public.paper_read_time(p_until),count(*))::text,'UTF8')),
    'hex') AS watermark
  FROM bounded
 ), sought AS (
  SELECT b.* FROM bounded b CROSS JOIN identity i
  WHERE (p_watermark IS NULL OR i.watermark=p_watermark)
   AND (p_before_at IS NULL OR (b.stamp,b.id COLLATE "C")<(p_before_at,p_before_id COLLATE "C"))
  ORDER BY stamp DESC,id COLLATE "C" DESC LIMIT p_limit+1
 ), numbered AS (
  SELECT *,row_number() OVER (ORDER BY stamp DESC,id COLLATE "C" DESC) AS position FROM sought
 ) SELECT CASE WHEN p_watermark IS NOT NULL AND i.watermark<>p_watermark
  THEN jsonb_build_object('error','CURSOR_EXPIRED') ELSE jsonb_build_object(
   'accountGeneration',i.generation,'observedAt',public.paper_read_time(anchor),
   'watermark',i.watermark,'hasMore',EXISTS(SELECT 1 FROM numbered WHERE position>p_limit),
   'items',coalesce((SELECT jsonb_agg(jsonb_build_object('activityId',id,
    'occurredAt',public.paper_read_time(stamp),'kind',kind,'action',action,'sourceStatus',status,
    'sourceId',source_id,'sourceVersion',version,'actorId',CASE WHEN actor IN
    ('local-operator','execution-submit','execution-reconciliation') THEN actor END,
    'relatedOrder',related_order,'tradeOperation',trade_operation,'reason',reason,'reportId',report_id)
    ORDER BY position) FROM numbered WHERE position<=p_limit),'[]'::jsonb)) END INTO result
 FROM identity i;
 RETURN result;
END;
"""


def downgrade():
    op.execute("""
    DO $local$ BEGIN
      IF current_database()<>'lab_paper_runtime' THEN
        DROP FUNCTION IF EXISTS agent_research.approval_activity(text);
        DROP FUNCTION IF EXISTS investment_experience.activity_watermark(
          text,text,text,text,text,text);
        DROP FUNCTION IF EXISTS investment_experience.preference_activity(
          text,text,text,timestamptz,timestamptz,timestamptz,text,integer);
      END IF;
    END $local$;
    """)
    op.execute(f"DROP FUNCTION IF EXISTS public.paper_activity_read({SIGNATURE})")
