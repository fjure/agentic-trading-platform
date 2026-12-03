"""Persist immutable deterministic analyses in the local control ledger."""

from alembic import op

revision = "0062_investment_analyses"
down_revision = "0061_investment_paper_read"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    DO $analysis$ BEGIN
      IF current_database()='lab_paper_runtime' THEN RETURN; END IF;
      CREATE TABLE investment_experience.analyses (
        actor text NOT NULL CHECK (actor ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'),
        analysis_id text NOT NULL CHECK (analysis_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
        document jsonb NOT NULL CHECK (jsonb_typeof(document)='object' AND
          (document->>'analysisId') IS NOT DISTINCT FROM analysis_id),
        PRIMARY KEY(actor,analysis_id)
      );
      CREATE TABLE investment_experience.analysis_receipts (
        actor text NOT NULL,
        key_hash text NOT NULL CHECK (key_hash ~ '^[0-9a-f]{64}$'),
        request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
        analysis_id text NOT NULL,
        PRIMARY KEY(actor,key_hash),
        FOREIGN KEY(actor,analysis_id)
          REFERENCES investment_experience.analyses(actor,analysis_id) ON DELETE RESTRICT
      );
      REVOKE ALL ON investment_experience.analyses,
        investment_experience.analysis_receipts FROM PUBLIC;
      CREATE TRIGGER analyses_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
        ON investment_experience.analyses FOR EACH STATEMENT
        EXECUTE FUNCTION public.ledger_reject_mutation();
      CREATE TRIGGER analysis_receipts_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
        ON investment_experience.analysis_receipts FOR EACH STATEMENT
        EXECUTE FUNCTION public.ledger_reject_mutation();

      CREATE FUNCTION investment_experience.read_analysis(p_actor text,p_id text) RETURNS jsonb
      LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $read$
        SELECT document FROM investment_experience.analyses
        WHERE current_setting('role')='atl_control_api' AND actor=p_actor AND analysis_id=p_id
      $read$;

      CREATE FUNCTION investment_experience.replay_analysis(p_actor text,p_key text,p_hash text)
      RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $replay$
        SELECT CASE WHEN r.request_hash IS DISTINCT FROM p_hash
          THEN jsonb_build_object('error','IDEMPOTENCY_CONFLICT') ELSE a.document END
        FROM investment_experience.analysis_receipts r
        JOIN investment_experience.analyses a USING(actor,analysis_id)
        WHERE current_setting('role')='atl_control_api' AND r.actor=p_actor AND r.key_hash=p_key
      $replay$;

      CREATE FUNCTION investment_experience.create_analysis(
        p_actor text,p_key text,p_hash text,p_document jsonb)
      RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $create$
      DECLARE existing jsonb; c jsonb;
      BEGIN
        IF current_setting('role')<>'atl_control_api' THEN RETURN NULL; END IF;
        IF p_actor IS NULL OR p_actor !~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'
          OR p_key IS NULL OR p_key !~ '^[0-9a-f]{64}$'
          OR p_hash IS NULL OR p_hash !~ '^[0-9a-f]{64}$'
        THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;

        PERFORM pg_advisory_xact_lock(hashtextextended(
          'investment.analysis:'||p_actor||':'||p_key,0));
        existing := investment_experience.replay_analysis(p_actor,p_key,p_hash);
        IF existing IS NOT NULL THEN RETURN existing; END IF;

        IF jsonb_typeof(p_document) IS DISTINCT FROM 'object'
          OR octet_length(p_document::text)>131072
        THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
        IF (SELECT count(*) FROM jsonb_object_keys(p_document))<>13 OR NOT(
          p_document ?& ARRAY['schemaVersion','analysisId','version','contextReference',
            'snapshotId','snapshotVersion','methodVersion','createdAt','insights',
            'sourceReferences','traceId','externalExplanationAvailability','reasonCodes']
        ) THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
        c := p_document->'contextReference';
        IF p_document->'schemaVersion' IS DISTINCT FROM '"1"'::jsonb
          OR p_document->'version' IS DISTINCT FROM '1'::jsonb
          OR jsonb_typeof(p_document->'analysisId') IS DISTINCT FROM 'string'
          OR p_document->>'analysisId' !~ '^[A-Za-z0-9._:-]{1,128}$'
          OR jsonb_typeof(p_document->'snapshotId') IS DISTINCT FROM 'string'
          OR p_document->>'snapshotId' !~ '^[A-Za-z0-9._:-]{1,128}$'
          OR jsonb_typeof(p_document->'snapshotVersion') IS DISTINCT FROM 'number'
          OR p_document->>'snapshotVersion' !~ '^[1-9][0-9]{0,18}$'
          OR jsonb_typeof(p_document->'methodVersion') IS DISTINCT FROM 'string'
          OR p_document->>'methodVersion' !~ '^[A-Za-z0-9._:-]{1,128}$'
          OR jsonb_typeof(p_document->'createdAt') IS DISTINCT FROM 'string'
          OR p_document->>'createdAt'
              !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}([.][0-9]{1,6})?Z$'
          OR jsonb_typeof(p_document->'traceId') IS DISTINCT FROM 'string'
          OR p_document->>'traceId' !~ '^[0-9a-f]{32}$'
          OR p_document->>'externalExplanationAvailability' IS NULL
          OR p_document->>'externalExplanationAvailability'
              NOT IN ('UNAVAILABLE','REQUIRES_DECISION','AVAILABLE')
          OR jsonb_typeof(c) IS DISTINCT FROM 'object'
          OR jsonb_typeof(p_document->'insights') IS DISTINCT FROM 'array'
          OR jsonb_typeof(p_document->'sourceReferences') IS DISTINCT FROM 'array'
          OR jsonb_typeof(p_document->'reasonCodes') IS DISTINCT FROM 'array'
        THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
        IF jsonb_array_length(p_document->'insights')>30
          OR jsonb_array_length(p_document->'sourceReferences')>100
          OR jsonb_array_length(p_document->'reasonCodes')>32
        THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
        IF c->>'context'='DEMO' THEN
          IF c->>'namespace' IS DISTINCT FROM 'demo'
            OR (SELECT count(*) FROM jsonb_object_keys(c))<>3
            OR jsonb_typeof(c->'demoRunId') IS DISTINCT FROM 'string'
            OR c->>'demoRunId' !~ '^[A-Za-z0-9._:-]{1,128}$'
          THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;
        ELSIF c NOT IN ('{"context":"FAKE","namespace":"fake"}'::jsonb,
                       '{"context":"ALPACA_PAPER","namespace":"alpaca-paper"}'::jsonb)
        THEN RETURN jsonb_build_object('error','INVALID_REQUEST'); END IF;

        INSERT INTO investment_experience.analyses(actor,analysis_id,document)
          VALUES(p_actor,p_document->>'analysisId',p_document) ON CONFLICT DO NOTHING;
        IF NOT FOUND THEN RETURN jsonb_build_object('error','VERSION_CONFLICT'); END IF;
        INSERT INTO investment_experience.analysis_receipts(actor,key_hash,request_hash,analysis_id)
          VALUES(p_actor,p_key,p_hash,p_document->>'analysisId');
        RETURN p_document;
      END $create$;
      REVOKE ALL ON FUNCTION investment_experience.read_analysis(text,text),
        investment_experience.replay_analysis(text,text,text),
        investment_experience.create_analysis(text,text,text,jsonb) FROM PUBLIC;
      GRANT EXECUTE ON FUNCTION investment_experience.read_analysis(text,text),
        investment_experience.replay_analysis(text,text,text),
        investment_experience.create_analysis(text,text,text,jsonb) TO atl_control_api;
    END $analysis$;
    """)


def downgrade():
    op.execute("""
    DO $analysis$ BEGIN
      IF current_database()<>'lab_paper_runtime' THEN
        RAISE EXCEPTION 'Local analysis and idempotency records require a retention decision';
      END IF;
    END $analysis$;
    """)
