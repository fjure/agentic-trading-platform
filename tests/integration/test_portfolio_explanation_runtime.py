"""Offline portfolio explanation through the production consent and run database path."""

import json
import sys
from pathlib import Path

from tests.integration.test_agent_research_runtime import WORKER_ROLE

PROOF = "PASS portfolio consent isolated model run, budget, invalid output and revoke fences"


def test_portfolio_explanation_runtime_actual_postgresql():
    from tests.integration import ledger_support
    from tests.integration import test_readiness_storage as harness

    groups, tables = ledger_support.GROUPS, harness.TABLES
    try:
        ledger_support.GROUPS = (*groups, WORKER_ROLE, "atl_agent_quant_admission")
        harness.TABLES = (*tables, "agent_research.portfolio_explanations")
        assert harness.host("tests.integration.test_portfolio_explanation_runtime") == (
            PROOF + "/restore"
        )
    finally:
        ledger_support.GROUPS, harness.TABLES = groups, tables


def guest():
    from dataclasses import asdict
    from decimal import Decimal
    from tempfile import TemporaryDirectory
    from uuid import UUID, uuid4

    import httpx
    import pytest
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import URL, create_engine, event, text

    from packages.agent_research.budget import TokenPrices, Tokens
    from packages.agent_research.model_attempts import (
        ModelAttemptStore,
        production_model_budget_scopes,
    )
    from packages.agent_research.registry import ModelBinding, register_portfolio_agent
    from packages.agent_research.run_state import RunState
    from packages.agent_research.runs import RunConflict, RunKind
    from services.control_api.agent_research_routes import AgentResearchError
    from services.llm_gateway.dispatch_journal import DispatchJournal
    from services.llm_gateway.offline_gateway import OfflineGateway
    from services.llm_gateway.portfolio_explanation import DATA_CLASSES, PURPOSE, valid_projection
    from services.llm_gateway.provider_http import OfflineProviderHttp
    from services.llm_gateway.supervisor_rpc import AdmissionAuthentication
    from services.runtime.agent_interpretation import ProviderDialogueProfile
    from services.runtime.agent_research import ResearchSupervisor
    from services.runtime.agent_service import create_agent_research_service
    from services.runtime.agent_status import AgentReadModels, registry_items
    from tests.unit.test_llm_offline_gateway import active_credentials
    from tests.unit.test_llm_provider_wire import response
    from tests.unit.test_portfolio_explanation_gateway import (
        EXPLANATION,
        PORTFOLIO_PROFILE,
        PROJECTED,
    )

    database = json.load(sys.stdin)
    url = URL.create(
        "postgresql+psycopg", username=database["role"], password=database["password"],
        host="postgres", port=5432, database=database["database"],
    )
    owner, worker = (create_engine(url, hide_parameters=True) for _ in range(2))

    @event.listens_for(worker, "begin")
    def set_role(connection):
        connection.exec_driver_sql(f"SET LOCAL ROLE {WORKER_ROLE}")

    capability = PORTFOLIO_PROFILE
    model = ModelBinding(
        capability.provider.value, capability.profile_id, capability.profile_generation,
        capability.model, capability.model_generation,
    )
    agent = register_portfolio_agent(model)
    prices = TokenPrices(1, "USD", Decimal("1"), Decimal("2"), True)
    tokens = Tokens(4096, capability.max_output_tokens)
    kind = RunKind.PORTFOLIO_EXPLANATION
    scopes = production_model_budget_scopes(agent.agent_id, agent.version, kind, model, "analysis")
    try:
        with owner.begin() as connection:
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            connection.execute(text("""
                INSERT INTO agent_research.model_budget_policies
                    (scope,version,currency,max_cost,max_input_tokens,max_output_tokens,max_calls,
                     enabled,max_parallelism)
                VALUES (:scope,1,'USD',0.1,20000,5000,8,true,1)
            """), [{"scope": scope} for scope in scopes])
            connection.execute(text("""
                INSERT INTO agent_research.model_prices
                    (model_binding,version,currency,input_price,output_price,bounds_unconfirmed_cost)
                VALUES (CAST(:model AS jsonb),1,'USD',1,2,true)
            """), {"model": json.dumps(asdict(model))})

        with TemporaryDirectory() as directory:
            step = None
            attempted = []
            current = True
            actor = "synthetic-operator"
            session = "synthetic-local-session"
            subject = {"version": 1, "projection": PROJECTED}
            status_subject = {"version": 1}
            scenario = "accepted"
            revoke_in_fixture = None

            def fixture_provider(_request):
                attempted.append(scenario)
                result = EXPLANATION
                if scenario == "invalid":
                    result = EXPLANATION | {
                        "explanations": [{"findingId": "foreign", "template": "CASH_EVIDENCE"}],
                    }
                if scenario == "revoked":
                    assert revoke_in_fixture is not None
                    revoke_in_fixture()
                wire = response(capability.provider, json.dumps(result))
                return httpx.Response(
                    200, json=wire | {"usage": {"input_tokens": 11, "output_tokens": 4}},
                )

            gateway = OfflineGateway(
                DispatchJournal.provision(Path(directory) / "portfolio.sqlite"),
                OfflineProviderHttp(httpx.MockTransport(fixture_provider)),
                lambda request: step.admission.consume(request),
                credentials=active_credentials()[0], capabilities=(capability,),
            )
            profile = ProviderDialogueProfile(
                agent, capability, 1, lambda *_: current, valid_projection, prices, tokens,
                tokens.input + tokens.output, gateway, gateway.cancel, 1, 1, DATA_CLASSES,
            )
            app = create_agent_research_service(
                worker, relay_key=bytes(range(32)), command_key=bytes(reversed(range(32))),
                portfolio_profile=profile, admission_auth=AdmissionAuthentication(bytes(range(32))),
            )
            ports = app.state.research_evaluation
            projection, step, runs = (
                ports["portfolio_processing"], ports["portfolio_step"], ports["runs"],
            )
            supervisor = ResearchSupervisor(
                runs, {kind: step.run}, attempts=ModelAttemptStore(worker),
            )
            process = {"purpose": PURPOSE, "expectedAnalysisVersion": 1}

            for scenario in ("accepted", "invalid", "revoked", "policy-changed"):
                analysis = f"synthetic-analysis-{scenario}"
                eligibility = projection.status(actor, analysis, status_subject)
                assert eligibility["state"] == "AWAITING_DECISION"
                assert eligibility["previewProfile"] == {
                    "profileId": capability.profile_id,
                    "profileGeneration": capability.profile_generation,
                    "provider": capability.provider.value,
                    "modelId": capability.model,
                    "modelGeneration": capability.model_generation,
                }
                preview = projection.preview(
                    actor, session, analysis, process | {"profileId": capability.profile_id},
                    f"portfolio-preview-{scenario}", uuid4().hex, subject,
                )
                assert preview["dataClasses"] == list(DATA_CLASSES)
                assert preview["toolAllowlist"] == ["READ_APPROVED_PORTFOLIO_FINDINGS"]
                assert Decimal(preview["costUpperBound"]) > 0
                assert not supervisor.run_once(uuid4())
                send = process | {
                    "action": "SEND", "previewId": preview["previewId"],
                    "projectionBinding": preview["projectionBinding"],
                    "costDecisionReference": preview["costDecisionReference"],
                }
                with pytest.raises(RunConflict, match="PROCESSING_GRANT_INVALID"):
                    projection.decide(
                        actor, session, analysis, send | {"costDecisionReference": "0" * 64},
                        f"portfolio-cost-rejected-{scenario}", subject,
                    )
                decision = projection.decide(
                    actor, session, analysis, send,
                    f"portfolio-send-{scenario}", subject,
                )
                assert decision["state"] == "SEND_AUTHORIZED"
                assert projection.decide(
                    actor, session, analysis, send,
                    f"portfolio-send-{scenario}", subject,
                ) == decision
                run_id = UUID(decision["runId"])
                assert runs.snapshot(run_id, actor=actor).kind is kind
                read = AgentReadModels(worker, cursor_key=bytes(range(32)))
                assert read.runs(actor, None, 1, run_id=str(run_id)) == []
                assert read.events(actor, str(run_id), None, 1) == []
                assert agent.agent_id not in {item["agentId"] for item in registry_items()}

                def revoke_during_send(analysis=analysis, decision=decision):
                    revoked = projection.decide(
                        actor, session, analysis,
                        process | {"action": "REVOKE", "receiptId": decision["receiptId"]},
                        "portfolio-revoke-accepted", status_subject,
                    )
                    assert revoked["state"] == "REVOKED"

                revoke_in_fixture = revoke_during_send
                current = scenario != "policy-changed"
                assert supervisor.run_once(uuid4())
                current = True
                status = projection.status(actor, analysis, status_subject)
                assert "explanations" not in status
                if scenario == "accepted":
                    with worker.connect() as connection:
                        attempts = connection.execute(text("""
                            SELECT status FROM agent_research.model_attempts WHERE run_id=:run
                        """), {"run": run_id}).scalars().all()
                    if status["state"] != "PROPOSAL_VALIDATED":
                        print("STATE", status["state"], status["delivery"], attempts, attempted)
                    assert status["state"] == "PROPOSAL_VALIDATED", (
                        status["state"], status["delivery"], attempts, attempted,
                        runs.snapshot(run_id, actor=actor).state,
                    )
                    result_id = status["resultReference"]["id"]
                    assert projection.result(actor, analysis, result_id, status_subject) == (
                        EXPLANATION | {
                            "analysisId": analysis, "analysisVersion": 1, "resultId": result_id,
                        }
                    )
                    with pytest.raises(AgentResearchError):
                        projection.result(
                            "some-other-operator", analysis, result_id, status_subject,
                        )
                    assert runs.snapshot(run_id, actor=actor).state is RunState.COMPLETED
                else:
                    assert status["resultReference"] is None
                    assert runs.snapshot(run_id, actor=actor).state is RunState.WAITING_FOR_INPUT
                if scenario == "revoked":
                    assert status["state"] == "REVOKED"
                if scenario == "policy-changed":
                    assert status["delivery"] == "NOT_SENT"
                if scenario == "invalid":
                    assert status["state"] == "BLOCKED"
            assert attempted == ["accepted", "invalid", "revoked"]
            with worker.connect() as connection:
                assert connection.execute(
                    text("SELECT count(*) FROM agent_research.portfolio_explanations")
                ).scalar_one() == 1
                assert connection.execute(text("""
                    SELECT count(*) FROM agent_research.model_attempts
                    WHERE status='COMPLETED' AND evidence_revision=1
                """)).scalar_one() == 1
                assert connection.execute(text("""
                    SELECT count(*) FROM agent_research.processing_grants
                    WHERE binding->>'purpose'=:purpose
                """), {"purpose": PURPOSE}).scalar_one() == 4
    finally:
        owner.dispose()
        worker.dispose()


if __name__ == "__main__":
    try:
        guest()
    except Exception as error:
        from traceback import extract_tb

        frames = [
            frame for frame in extract_tb(error.__traceback__)
            if frame.filename.startswith("/opt/lab/") and "/site-packages/" not in frame.filename
        ]
        locations = ",".join(f"{Path(frame.filename).name}:{frame.lineno}" for frame in frames[-6:])
        code = getattr(error, "code", None) or getattr(
            getattr(error, "orig", None), "sqlstate", None,
        )
        print(f"FAIL {type(error).__name__} {code or '-'} {locations}")
        raise SystemExit(1) from None
    print(PROOF)
