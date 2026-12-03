"""Supervise one explicitly approved no-tool portfolio explanation attempt."""

from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text

from packages.agent_research.budget import Tokens, reserve_model
from packages.agent_research.model_attempts import _scope, preview_budget_binding
from packages.agent_research.processing import ProcessingBinding
from packages.agent_research.registry import PORTFOLIO_AGENT_ID, require_agent
from packages.agent_research.run_state import RunState
from packages.agent_research.runs import RunConflict, RunKind, _agent_binding
from services.control_api.agent_processing_projection import ProcessingAuthority
from services.llm_gateway.portfolio_explanation import (
    DATA_CLASSES,
    ENVELOPE,
    INSTRUCTIONS,
    PURPOSE,
    SCHEMA_JSON,
    STEP,
    result_validator,
    valid_projection,
)
from services.llm_gateway.provider_http import provider_request_bytes
from services.llm_gateway.provider_wire import ProviderResult, ResultState
from services.setup.llm_credentials import CredentialDenied, CredentialState

from .agent_interpretation import ProcessingDispatchStep, ProviderDialogueProfile
from .agent_research import StepResult


class PortfolioExplanationStep(ProcessingDispatchStep):
    """Use the existing queue, consent journal, budget, gateway and claim fence."""

    def __init__(self, engine, runs, attempts, projection, profile):
        self.production = isinstance(profile, ProviderDialogueProfile)
        agent, capability = profile.agent, profile.capability
        model = agent.model_binding
        if (
            agent.agent_id != PORTFOLIO_AGENT_ID or agent.tools or agent.limits.max_tool_calls != 0
            or require_agent(agent.agent_id, agent.version, agent.policy_version) != agent
            or capability.envelope_version != ENVELOPE
            or capability.instructions != INSTRUCTIONS or capability.schema_json != SCHEMA_JSON
            or model is None or (
                model.provider, model.profile_id, model.profile_generation, model.model_id,
                model.model_generation,
            ) != (
                capability.provider.value, capability.profile_id, capability.profile_generation,
                capability.model, capability.model_generation,
            )
            or profile.tokens.input > agent.limits.max_input_tokens
            or profile.tokens.output > agent.limits.max_output_tokens
            or capability.max_output_tokens != profile.tokens.output
            or (self.production and profile.data_classes != DATA_CLASSES)
        ):
            raise RunConflict("MODEL_CONTEXT_DENIED")
        self.cost_upper_bound = reserve_model(
            profile.prices, profile.tokens, profile.context_window,
        ).bound.cost
        if self.cost_upper_bound > agent.limits.max_cost:
            raise RunConflict("BUDGET_EXHAUSTED")
        super().__init__(engine, runs, attempts, projection, profile, purpose=PURPOSE)

    def enqueue(self, actor, analysis_id, key, trace):
        # The signed Control relay already verified ownership in the source ledger.
        return self.runs.enqueue(
            actor=actor, key=key, kind=RunKind.PORTFOLIO_EXPLANATION,
            input_ref=analysis_id, trace_id=trace, agent=self.profile.agent,
        )

    def authority(self, scope, actor, analysis_id, analysis_version, run_id, profile_id):
        capability = self.profile.capability
        agent = self.profile.agent
        if profile_id != capability.profile_id:
            raise RunConflict("MODEL_CONTEXT_DENIED")
        deadline = scope.execute(text("""
            SELECT deadline_at FROM agent_research.runs
            WHERE run_id=:run AND actor=:actor AND input_ref=:analysis
              AND kind='PORTFOLIO_EXPLANATION' AND agent_binding=CAST(:agent AS jsonb)
              AND state IN ('QUEUED','RUNNING','WAITING_FOR_PROCESSING_DECISION')
              AND deadline_at>clock_timestamp()
        """), {
            "run": run_id, "actor": actor, "analysis": analysis_id, "agent": _agent_binding(agent),
        }).scalar_one_or_none()
        if deadline is None:
            raise RunConflict("MODEL_CONTEXT_DENIED")
        budget_version = scope.execute(text("""
            SELECT version FROM agent_research.model_budget_policies
            WHERE scope=:work AND enabled
        """), {"work": _scope("work", RunKind.PORTFOLIO_EXPLANATION)}).scalar_one_or_none()
        if budget_version is None:
            raise RunConflict("BUDGET_POLICY_UNAVAILABLE")
        production = (
            {
                "evidence_revision": self.profile.evidence_revision,
                "tariff_revision": self.profile.tariff_revision,
                "budget_binding_sha256": preview_budget_binding(
                    scope, agent, agent.model_binding, analysis_id,
                    kind=RunKind.PORTFOLIO_EXPLANATION,
                ),
            }
            if self.production else {}
        )
        binding = ProcessingBinding(
            run_id, actor, analysis_id, analysis_version, analysis_id, 1,
            capability.provider.value, capability.profile_id, capability.profile_generation,
            capability.model, capability.model_generation, capability.credential_generation,
            self.profile.policy_generation, capability.envelope_version, DATA_CLASSES, STEP,
            purpose=PURPOSE, **production,
        )
        if self.profile.current(scope, binding) is not True:
            raise RunConflict("MODEL_CONTEXT_DENIED")
        if not self.production:
            try:
                credential = self.profile.credentials.status(
                    capability.provider, capability.credential_generation,
                )
            except CredentialDenied:
                raise RunConflict("MODEL_CONTEXT_DENIED") from None
            if credential.state is not CredentialState.ACTIVE:
                raise RunConflict("MODEL_CONTEXT_DENIED")

        def permits(content):
            return valid_projection(content, DATA_CLASSES) and self.profile.permits(content) is True

        return ProcessingAuthority(
            binding, deadline, permits,
            wire=(lambda content: provider_request_bytes(capability, content))
            if self.production else None,
            cost_upper_bound=self.cost_upper_bound, budget_policy_version=budget_version,
        )

    def result_check(self, content):
        valid = result_validator(content)

        def check(result):
            if result.state is ResultState.ACCEPTED and not valid(result.output):
                return ProviderResult(ResultState.INVALID_OUTPUT, result.usage)
            return result

        return check

    def run(self, claim, request, _recovered):
        prepared = self.dispatch_authorized(claim, request)
        if isinstance(prepared, StepResult):
            return prepared
        binding, receipt_id, dispatch, result = prepared
        if result.state is not ResultState.ACCEPTED or result.usage is None:
            self._settle_failure(claim, dispatch, result)
            return StepResult(RunState.WAITING_FOR_INPUT)
        result_id = str(uuid5(NAMESPACE_URL, f"portfolio-explanation:{dispatch.attempt_id}"))
        try:
            accepted = self.projection.processing.accept_result(
                claim, receipt_id, dispatch.attempt_id, result_id, binding=binding,
                check_policy=self.check_dispatch,
                persist_result=lambda scope: self.projection.persist_result(
                    scope, binding, result_id, result.output,
                ),
                reported_tokens=Tokens(result.usage.input_tokens, result.usage.output_tokens),
            )
        except RunConflict as error:
            if error.code == "LEASE_LOST":
                raise
            self._settle_failure(claim, dispatch, result)
            return StepResult(RunState.WAITING_FOR_INPUT)
        if accepted.state != "ACCEPTED":
            return StepResult(RunState.WAITING_FOR_INPUT)
        return StepResult(RunState.COMPLETED, result_id)
