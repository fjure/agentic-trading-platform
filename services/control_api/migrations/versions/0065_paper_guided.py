"""Bind exactly one guided preview to an existing Paper human command."""

from alembic import op

revision = "0065_paper_guided"
down_revision = "0064_investment_analysis_list"
branch_labels = None
depends_on = None

_AUTH = """
 IF current_database()<>'lab_paper_runtime' OR session_user<>'atl_paper_control_api_login'
  OR current_setting('role')<>'atl_paper_control_api' THEN RETURN NULL; END IF;
 IF p_actor IS DISTINCT FROM 'local-operator' THEN RETURN NULL; END IF;
 IF p_trace IS NULL OR p_trace !~ '^[0-9a-f]{32}$' THEN
  RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
"""
_KEY = """
 IF p_key IS NULL OR p_key !~ '^[A-Za-z0-9._:-]{16,128}$' THEN
  RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
"""
_LOCK = """
 PERFORM 1 FROM public.paper_workflow_state WHERE singleton FOR UPDATE;
 PERFORM id FROM public.accounts WHERE id='paper' FOR UPDATE;
"""


def _function(name, args, body, *, grant=True):
    signature = ",".join(arg.split()[-1] for arg in args.split(","))
    identity = f"public.{name}({signature})"
    privileges = f"REVOKE ALL ON FUNCTION {identity} FROM PUBLIC;"
    if grant:
        privileges += f"""
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='atl_paper_control_api') THEN
          GRANT EXECUTE ON FUNCTION {identity} TO atl_paper_control_api;
        END IF;
        """
    op.execute(f"""
    DO $migration$ BEGIN
      IF current_database()<>'lab_paper_runtime' THEN RETURN; END IF;
      CREATE FUNCTION public.{name}({args}) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog,public,pg_temp AS $guided$ {body} $guided$;
      {privileges}
    END $migration$;
    """)


def upgrade():
    op.execute("""
    DO $migration$ BEGIN
      IF current_database()<>'lab_paper_runtime' THEN RETURN; END IF;
      CREATE TABLE public.paper_guided_previews (
        id uuid PRIMARY KEY,
        actor_id text NOT NULL,
        idempotency_key text NOT NULL,
        trace_id text NOT NULL,
        account_generation bigint NOT NULL CHECK(account_generation>0),
        request jsonb NOT NULL,
        response jsonb NOT NULL,
        basis_binding jsonb NOT NULL,
        valid_until timestamptz NOT NULL,
        UNIQUE(actor_id,idempotency_key)
      );
      CREATE TABLE public.paper_guided_consumptions (
        preview_id uuid PRIMARY KEY REFERENCES public.paper_guided_previews(id),
        operation_id uuid NOT NULL UNIQUE REFERENCES public.paper_commands(id)
      );
      REVOKE ALL ON public.paper_guided_previews,public.paper_guided_consumptions FROM PUBLIC;
      CREATE TRIGGER paper_guided_previews_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
        ON public.paper_guided_previews FOR EACH STATEMENT EXECUTE FUNCTION
        public.ledger_reject_mutation();
      CREATE TRIGGER paper_guided_consumptions_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
        ON public.paper_guided_consumptions FOR EACH STATEMENT EXECUTE FUNCTION
        public.ledger_reject_mutation();
      ALTER FUNCTION public.paper_enqueue(text,jsonb,text,text,text) RENAME TO paper_enqueue_v19;
      IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='atl_paper_control_api') THEN
        REVOKE ALL ON FUNCTION public.paper_enqueue_v19(text,jsonb,text,text,text)
          FROM atl_paper_control_api;
      END IF;
    END $migration$;
    """)
    _function(
        "paper_enqueue",
        "p_kind text,p_body jsonb,p_actor text,p_key text,p_trace text",
        _LEGACY_ENQUEUE,
    )
    _function("paper_guided_basis", "p_actor text,p_trace text,p_symbol text", _BASIS)
    _function("paper_guided_binding", "p_basis jsonb", _BINDING, grant=False)
    _function("paper_guided_preview_begin", "p_actor text,p_trace text,p_key text", _PREVIEW_BEGIN)
    _function(
        "paper_guided_preview_put",
        "p_actor text,p_trace text,p_key text,p_id uuid,"
        "p_request jsonb,p_response jsonb,p_basis jsonb",
        _PREVIEW_PUT,
    )
    _function(
        "paper_guided_confirm_begin",
        "p_actor text,p_trace text,p_key text,p_request jsonb",
        _CONFIRM_BEGIN,
    )
    _function(
        "paper_guided_confirm_finish",
        "p_actor text,p_trace text,p_key text,p_request jsonb",
        _CONFIRM_FINISH,
    )
    _function("paper_guided_operation", "p_actor text,p_trace text,p_operation uuid", _OPERATION)


_LEGACY_ENQUEUE = """
BEGIN
 IF current_database()<>'lab_paper_runtime' OR session_user<>'atl_paper_control_api_login'
  OR current_setting('role')<>'atl_paper_control_api' THEN RETURN NULL; END IF;
 IF NOT public.paper_payload_valid(p_kind,p_body) THEN
  RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
 LOCKCHECK
 IF EXISTS(SELECT 1 FROM public.paper_commands c JOIN public.paper_guided_consumptions g
  ON g.operation_id=c.id WHERE c.actor_id=p_actor AND c.idempotency_key=p_key) THEN
  RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
 RETURN public.paper_enqueue_v19(p_kind,p_body,p_actor,p_key,p_trace);
END;
""".replace("LOCKCHECK", _LOCK)

_BASIS = """
DECLARE snap jsonb; activation jsonb; facts jsonb; state_id text; generation bigint;
 market jsonb; state jsonb;
BEGIN
 AUTH LOCKCHECK
 IF p_symbol IS NULL OR p_symbol NOT IN ('SPY','QQQ') THEN
  RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
 snap:=public.paper_snapshot(p_trace);
 SELECT account_generation INTO generation FROM public.paper_workflow_state WHERE singleton;
 SELECT item INTO market FROM jsonb_array_elements(snap->'markets') item
  WHERE item->>'symbol'=p_symbol;
 state_id:=market->>'marketStateId';
 activation:=public.paper_activation_guard('paper',NULL);
 IF state_id IS NOT NULL THEN
  facts:=public.paper_planner_inputs(state_id);
  SELECT to_jsonb(ms)||jsonb_build_object('spread',ms.spread::text,
   'bar',to_jsonb(mb)||jsonb_build_object('open',mb.open::text,'high',mb.high::text,
    'low',mb.low::text,'close',mb.close::text,'volume',mb.volume::text),
   'evidence',to_jsonb(e),
   'portfolio',to_jsonb(ps)||jsonb_build_object('equity',ps.equity::text,
    'cash',ps.cash::text,'exposure',ps.exposure::text),
   'position',to_jsonb(pv)||jsonb_build_object('id',pv.position_id,'quantity',pv.quantity::text,
    'average_price',pv.average_price::text,'realized_pnl',pv.realized_pnl::text)) INTO state
  FROM public.market_states ms JOIN public.market_bars mb ON mb.id=ms.bar_id
  JOIN public.evidence_bundles e ON e.id=ms.evidence_id
  JOIN public.portfolio_snapshots ps ON ps.id=ms.portfolio_id
  JOIN public.position_versions pv ON pv.position_id=ms.position_id
   AND pv.ledger_version=ms.position_ledger_version
  JOIN public.positions p ON p.id=ms.position_id AND p.account_id='paper'
  JOIN public.risk_account_context a ON a.account_id='paper'
   AND a.portfolio_snapshot_id=ms.portfolio_id
  WHERE ms.id=state_id AND ms.instrument_id=p_symbol;
 END IF;
 RETURN jsonb_build_object('snapshot',snap,'facts',facts,'accountGeneration',generation,
  'state',state,'market',market,
  'observedAt',public.paper_read_time(clock_timestamp()),'activation',
  CASE WHEN activation IS NOT NULL THEN jsonb_build_object(
   'activationId',activation->'activationId','epoch',activation->'epoch',
   'expiresAt',activation->'expiresAt','symbols',activation->'symbols') END);
END;
""".replace("AUTH", _AUTH).replace("LOCKCHECK", _LOCK)

_BINDING = """
BEGIN
 RETURN jsonb_build_object('facts',p_basis->'facts','activation',p_basis->'activation',
   'accountGeneration',p_basis->'accountGeneration',
   'verificationOperationId',p_basis#>'{snapshot,verificationOperationId}',
   'portfolio',p_basis#>'{snapshot,portfolio}','market',p_basis->'market');
END;
"""

_PREVIEW_BEGIN = (
    """
DECLARE stored public.paper_guided_previews%ROWTYPE; generation bigint;
BEGIN
 AUTH KEYCHECK LOCKCHECK
 SELECT account_generation INTO generation FROM public.paper_workflow_state WHERE singleton;
 SELECT * INTO stored FROM public.paper_guided_previews
  WHERE actor_id=p_actor AND idempotency_key=p_key;
 IF NOT FOUND THEN RETURN '{}'::jsonb; END IF;
 IF stored.account_generation IS DISTINCT FROM generation THEN
  RETURN jsonb_build_object('error','VERSION_CONFLICT'); END IF;
 RETURN jsonb_build_object('request',stored.request,'response',stored.response);
END;
""".replace("AUTH", _AUTH)
    .replace("KEYCHECK", _KEY)
    .replace("LOCKCHECK", _LOCK)
)

_PREVIEW_PUT = """
DECLARE prior jsonb; current_basis jsonb; binding jsonb; generation bigint; expires_at timestamptz;
BEGIN
 AUTH KEYCHECK
 prior:=public.paper_guided_preview_begin(p_actor,p_trace,p_key);
 IF prior ? 'error' THEN RETURN prior; END IF;
 IF prior ? 'response' THEN
  IF prior->'request' IS DISTINCT FROM p_request THEN
   RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
  RETURN prior->'response';
 END IF;
 current_basis:=public.paper_guided_basis(p_actor,p_trace,p_request#>>'{terms,symbol}');
 IF current_basis ? 'error' THEN RETURN current_basis; END IF;
 binding:=public.paper_guided_binding(current_basis);
 IF binding IS DISTINCT FROM public.paper_guided_binding(p_basis) THEN
  RETURN jsonb_build_object('error','SNAPSHOT_INCONSISTENT'); END IF;
 generation:=(current_basis->>'accountGeneration')::bigint;
 IF NOT coalesce(generation>0 AND p_response->>'previewId'=p_id::text
  AND p_response->'version'='1'::jsonb AND p_response->>'requestHash' ~ '^[0-9a-f]{64}$'
  AND p_response->'terms'=p_request->'terms' AND p_response->'provenance'=p_request->'provenance'
  AND p_response->'portfolioLedgerVersion'=p_request->'portfolioLedgerVersion'
  AND p_response->'marketStateId'=p_request->'marketStateId'
  AND p_response->'quoteId'=p_request->'quoteId'
  AND p_response->'evidenceHash'=p_request->'evidenceHash',false) THEN
  RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
 expires_at:=(p_response->>'validUntil')::timestamptz;
 IF expires_at IS NULL THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
 INSERT INTO public.paper_guided_previews VALUES
  (p_id,p_actor,p_key,p_trace,generation,p_request,p_response,binding,expires_at);
 RETURN p_response;
END;
""".replace("AUTH", _AUTH).replace("KEYCHECK", _KEY)

_CONFIRM_BEGIN = (
    """
DECLARE generation bigint; preview public.paper_guided_previews%ROWTYPE; operation uuid;
 current_basis jsonb; prior record;
BEGIN
 AUTH KEYCHECK LOCKCHECK
 IF NOT coalesce(jsonb_typeof(p_request)='object' AND p_request->>'confirmation'='PLACE_PAPER_LIMIT'
  AND jsonb_typeof(p_request->'expectedPreviewVersion')='number'
  AND p_request->>'previewId' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
  AND p_request->>'requestHash' ~ '^[0-9a-f]{64}$'
  AND jsonb_typeof(p_request->'accountGeneration')='number'
  AND p_request-ARRAY['previewId','expectedPreviewVersion','requestHash','accountGeneration',
    'confirmation']='{}'::jsonb,false) THEN
  RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
 SELECT account_generation INTO generation FROM public.paper_workflow_state WHERE singleton;
 SELECT c.id,b.preview_id INTO prior FROM public.paper_commands c
 LEFT JOIN public.paper_guided_consumptions b ON b.operation_id=c.id
  WHERE c.actor_id=p_actor AND c.idempotency_key=p_key;
 IF FOUND THEN
  IF prior.preview_id IS NULL OR prior.preview_id::text<>p_request->>'previewId' THEN
   RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
  SELECT * INTO preview FROM public.paper_guided_previews
   WHERE id=prior.preview_id AND actor_id=p_actor;
  IF preview.account_generation IS DISTINCT FROM generation THEN
   RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
  IF preview.response->'requestHash' IS DISTINCT FROM p_request->'requestHash'
   OR preview.response->'version' IS DISTINCT FROM p_request->'expectedPreviewVersion'
   OR to_jsonb(generation) IS DISTINCT FROM p_request->'accountGeneration' THEN
   RETURN jsonb_build_object('error','IDEMPOTENCY_CONFLICT'); END IF;
  RETURN jsonb_build_object('operation',public.paper_operation(prior.id));
 END IF;
 SELECT * INTO preview FROM public.paper_guided_previews
  WHERE id=(p_request->>'previewId')::uuid AND actor_id=p_actor;
 IF NOT FOUND OR preview.account_generation IS DISTINCT FROM generation THEN
  RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 IF to_jsonb(generation) IS DISTINCT FROM p_request->'accountGeneration'
  OR preview.response->'version' IS DISTINCT FROM p_request->'expectedPreviewVersion'
  OR preview.response->'requestHash' IS DISTINCT FROM p_request->'requestHash' THEN
  RETURN jsonb_build_object('error','VERSION_CONFLICT'); END IF;
 SELECT operation_id INTO operation FROM public.paper_guided_consumptions
  WHERE preview_id=preview.id;
 IF FOUND THEN RETURN jsonb_build_object('error','PREVIEW_CONSUMED'); END IF;
 IF clock_timestamp()>=preview.valid_until THEN
  RETURN jsonb_build_object('error','PREVIEW_EXPIRED'); END IF;
 IF preview.response#>>'{riskPrecheck,status}'='UNAVAILABLE' THEN
  RETURN jsonb_build_object('error','RISK_PRECHECK_UNAVAILABLE'); END IF;
 IF preview.response#>>'{riskPrecheck,status}' IS DISTINCT FROM 'PASSED_NON_BINDING'
  OR preview.response->>'availability' IS DISTINCT FROM 'AVAILABLE' THEN
  RETURN jsonb_build_object('error','RISK_PRECHECK_BLOCKED'); END IF;
 current_basis:=public.paper_guided_basis(p_actor,p_trace,preview.request#>>'{terms,symbol}');
 IF jsonb_typeof(current_basis->'activation') IS DISTINCT FROM 'object'
  OR NOT ((current_basis#>'{activation,symbols}') ? (preview.request#>>'{terms,symbol}'))
  OR jsonb_typeof(current_basis->'facts') IS DISTINCT FROM 'object'
  OR jsonb_typeof(current_basis->'state') IS DISTINCT FROM 'object'
  OR jsonb_typeof(current_basis#>'{snapshot,verificationOperationId}') IS DISTINCT FROM 'string'
  OR public.paper_guided_binding(current_basis) IS DISTINCT FROM preview.basis_binding THEN
  RETURN jsonb_build_object('error','STALE_EVIDENCE'); END IF;
 RETURN jsonb_build_object('basis',current_basis,'request',preview.request,
  'response',preview.response);
END;
""".replace("AUTH", _AUTH)
    .replace("KEYCHECK", _KEY)
    .replace("LOCKCHECK", _LOCK)
)

_CONFIRM_FINISH = """
DECLARE checked jsonb; payload jsonb; result jsonb;
BEGIN
 AUTH KEYCHECK
 checked:=public.paper_guided_confirm_begin(p_actor,p_trace,p_key,p_request);
 IF checked IS NULL OR checked ? 'error' THEN RETURN checked; END IF;
 IF checked ? 'operation' THEN RETURN checked->'operation'; END IF;
 payload:=(checked#>'{request,terms}')||jsonb_build_object('confirmation','PLACE_PAPER_LIMIT');
 result:=public.paper_enqueue('PLACE_LIMIT_ORDER',payload,p_actor,p_key,p_trace);
 IF result IS NULL OR result ? 'error' THEN RETURN result; END IF;
 INSERT INTO public.paper_guided_consumptions VALUES
    ((p_request->>'previewId')::uuid,(result->>'operationId')::uuid);
 RETURN result;
END;
""".replace("AUTH", _AUTH).replace("KEYCHECK", _KEY)

_OPERATION = """
DECLARE binding record;
BEGIN
 AUTH
 SELECT p.actor_id,p.account_generation,w.account_generation AS current_generation INTO binding
  FROM public.paper_guided_consumptions c JOIN public.paper_guided_previews p ON p.id=c.preview_id
  CROSS JOIN public.paper_workflow_state w WHERE w.singleton AND c.operation_id=p_operation;
 IF NOT FOUND THEN RETURN '{}'::jsonb; END IF;
 IF binding.actor_id IS DISTINCT FROM p_actor
  OR binding.account_generation IS DISTINCT FROM binding.current_generation THEN
  RETURN jsonb_build_object('error','RESOURCE_NOT_FOUND'); END IF;
 RETURN public.paper_operation(p_operation);
END;
""".replace("AUTH", _AUTH)


def downgrade():
    op.execute("""
    DO $migration$ BEGIN
      IF current_database()<>'lab_paper_runtime' THEN RETURN; END IF;
      IF EXISTS(SELECT 1 FROM public.paper_guided_previews) THEN
        RAISE EXCEPTION 'Guided Paper receipts require a retention decision';
      END IF;
      DROP FUNCTION public.paper_guided_operation(text,text,uuid),
        public.paper_guided_confirm_finish(text,text,text,jsonb),
        public.paper_guided_confirm_begin(text,text,text,jsonb),
        public.paper_guided_preview_put(text,text,text,uuid,jsonb,jsonb,jsonb),
        public.paper_guided_preview_begin(text,text,text),
        public.paper_guided_binding(jsonb),public.paper_guided_basis(text,text,text);
      DROP FUNCTION public.paper_enqueue(text,jsonb,text,text,text);
      ALTER FUNCTION public.paper_enqueue_v19(text,jsonb,text,text,text) RENAME TO paper_enqueue;
      IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='atl_paper_control_api') THEN
        GRANT EXECUTE ON FUNCTION public.paper_enqueue(text,jsonb,text,text,text)
          TO atl_paper_control_api;
      END IF;
      DROP TABLE public.paper_guided_consumptions,public.paper_guided_previews;
    END $migration$;
    """)
