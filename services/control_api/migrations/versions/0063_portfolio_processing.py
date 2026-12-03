"""Extend the existing research consent and run substrate for portfolio explanations."""

from alembic import op

revision = "0063_portfolio_processing"
down_revision = "0062_investment_analyses"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    DO $portfolio$ BEGIN
      ALTER TABLE agent_research.runs DROP CONSTRAINT runs_kind_check;
      ALTER TABLE agent_research.runs ADD CONSTRAINT runs_kind_check
        CHECK (kind IN ('DIALOGUE','SCHEDULED','REEVALUATION','PROVIDER_PROBE',
          'PORTFOLIO_EXPLANATION'));
      ALTER TABLE agent_research.runs DROP CONSTRAINT runs_tool_limit_check;
      ALTER TABLE agent_research.runs ADD CONSTRAINT runs_tool_limit_check
        CHECK ((kind='PORTFOLIO_EXPLANATION' AND tool_limit=0)
          OR (kind<>'PORTFOLIO_EXPLANATION' AND tool_limit BETWEEN 1 AND 1000));
      INSERT INTO agent_research.work_budget_policies
        (scope,version,max_steps,max_tool_calls,enabled) VALUES
        ('work:PORTFOLIO_EXPLANATION',1,20,0,true),
        ('agent:portfolio-explanation-agent-v1',1,20,0,true),
        ('agent_version:portfolio-explanation-agent-v1:1',1,20,0,true);

      ALTER TABLE agent_research.provider_authority
        ADD COLUMN portfolio_explanation boolean NOT NULL DEFAULT false;
      ALTER TABLE agent_research.provider_authority DROP CONSTRAINT provider_authority_check;
      ALTER TABLE agent_research.provider_authority ADD CONSTRAINT provider_authority_check
        CHECK ((state='ACTIVE')=(dialogue OR discovery OR portfolio_explanation));
      ALTER TABLE agent_research.provider_authority ADD CONSTRAINT portfolio_purpose_isolated
        CHECK (NOT portfolio_explanation OR NOT (dialogue OR discovery));
      GRANT UPDATE(portfolio_explanation) ON agent_research.provider_authority
        TO atl_agent_research;

      CREATE TABLE agent_research.portfolio_processing_operations (
        actor text NOT NULL,
        analysis_id text NOT NULL,
        operation text NOT NULL CHECK (operation IN ('PREVIEW','DECISION')),
        key_hash text NOT NULL CHECK (key_hash ~ '^[0-9a-f]{64}$'),
        request_hash text NOT NULL CHECK (request_hash ~ '^[0-9a-f]{64}$'),
        preview_id uuid,
        response jsonb,
        created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        PRIMARY KEY (actor,operation,key_hash),
        CHECK ((operation='PREVIEW' AND preview_id IS NOT NULL AND response IS NULL)
          OR (operation='DECISION' AND preview_id IS NULL AND jsonb_typeof(response)='object'))
      );
      CREATE INDEX portfolio_processing_subject ON agent_research.portfolio_processing_operations
        (actor,analysis_id,created_at DESC) WHERE operation='DECISION';
      CREATE TABLE agent_research.portfolio_explanations (
        result_id text PRIMARY KEY CHECK (result_id ~ '^[A-Za-z0-9._:-]{1,128}$'),
        run_id uuid NOT NULL UNIQUE REFERENCES agent_research.runs(run_id),
        actor text NOT NULL,
        analysis_id text NOT NULL,
        analysis_version bigint NOT NULL CHECK (analysis_version=1),
        document jsonb NOT NULL CHECK (jsonb_typeof(document)='object'),
        created_at timestamptz NOT NULL DEFAULT clock_timestamp()
      );
      REVOKE ALL ON agent_research.portfolio_processing_operations,
        agent_research.portfolio_explanations FROM PUBLIC;
      GRANT SELECT,INSERT ON agent_research.portfolio_processing_operations,
        agent_research.portfolio_explanations TO atl_agent_research;
      CREATE TRIGGER portfolio_processing_operations_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
        ON agent_research.portfolio_processing_operations FOR EACH STATEMENT
        EXECUTE FUNCTION public.ledger_reject_mutation();
      CREATE TRIGGER portfolio_explanations_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
        ON agent_research.portfolio_explanations FOR EACH STATEMENT
        EXECUTE FUNCTION public.ledger_reject_mutation();

    END $portfolio$;
    """)


def downgrade():
    op.execute("""
    DO $$ BEGIN
      RAISE EXCEPTION 'Portfolio processing history must be retained';
    END $$;
    """)
