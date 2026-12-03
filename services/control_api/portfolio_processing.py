"""Purpose-specific portfolio consent over the shared research processing store."""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from hmac import compare_digest
from uuid import UUID

from sqlalchemy import text

from packages.agent_research.runs import RunConflict
from packages.domain.models import decimal_string
from packages.persistence.transaction import ReadOnlyScopedConnection, ScopedConnection
from services.control_api.agent_processing_projection import _bound_wire, _canonical, _timestamp
from services.control_api.agent_research_routes import AgentResearchError
from services.llm_gateway.portfolio_explanation import DATA_CLASSES, PURPOSE, valid_projection

_AGENT = "portfolio-explanation-agent-v1"


def _hash(value):
    return sha256(_canonical(value)).hexdigest()


def _id(value):
    try:
        return UUID(value)
    except (ValueError, TypeError):
        raise RunConflict("PROCESSING_GRANT_INVALID") from None


def _cost_ref(preview, authority):
    return _hash(
        [
            preview.commitment,
            decimal_string(authority.cost_upper_bound),
            authority.budget_policy_version,
            preview.binding.tariff_revision,
        ]
    )


class PortfolioProcessingProjection:
    """Only immutable, redacted analysis findings enter the volatile consent vault."""

    def __init__(self, engine, processing):
        self.engine = engine
        self.processing = processing
        self.resolve_authority = None
        self.enqueue = None
        self.notify_cancel = None
        self.preview_profile = None

    @staticmethod
    def _version(subject, expected=None):
        version = subject["version"]
        if (
            type(version) is not int
            or version != 1
            or (expected is not None and version != expected)
        ):
            raise RunConflict("VERSION_CONFLICT")
        return version

    def _projection(self, subject):
        content = _canonical(subject["projection"])
        if not valid_projection(content, DATA_CLASSES):
            raise RunConflict("PROCESSING_GRANT_INVALID")
        return content

    def _authority(self, scope, actor, analysis, revision, run, profile, content=None):
        resolve = self.resolve_authority
        if resolve is None:
            raise AgentResearchError(503, "PROVIDER_UNAVAILABLE")
        authority = resolve(scope, actor, analysis, revision, run, profile)
        binding = authority.binding
        cost = authority.cost_upper_bound
        if (
            binding.actor != actor
            or binding.dialogue_id != analysis
            or binding.dialogue_version != revision
            or binding.run_id != run
            or binding.profile_id != profile
            or binding.purpose != PURPOSE
            or binding.data_classes != DATA_CLASSES
            or binding.evidence_revision is None
            or binding.tariff_revision is None
            or binding.budget_binding_sha256 is None
            or type(authority.budget_policy_version) is not int
            or authority.budget_policy_version < 1
            or not isinstance(cost, Decimal)
            or not cost.is_finite()
            or cost < 0
            or authority.deadline <= datetime.now(UTC)
            or (content is not None and not authority.permits(content))
        ):
            raise RunConflict("PROCESSING_GRANT_INVALID")
        if content is None:
            return authority, binding
        wire = _bound_wire(authority, content)
        if wire is None:
            raise RunConflict("PROCESSING_GRANT_INVALID")
        binding = replace(binding, provider_request_sha256=sha256(wire).hexdigest())
        return authority, binding

    @staticmethod
    def _operation(connection, actor, analysis, kind, key, payload, session=None):
        lock = "portfolio-processing:" + actor + ":" + analysis
        connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock,0))"), {"lock": lock}
        )
        params = {
            "actor": actor,
            "analysis": analysis,
            "kind": kind,
            "key": _hash([session, key]),
            "request": _hash([analysis, payload]),
        }
        prior = connection.execute(
            text("""
            SELECT request_hash,preview_id,response
            FROM agent_research.portfolio_processing_operations
            WHERE actor=:actor AND operation=:kind AND key_hash=:key
        """),
            params,
        ).one_or_none()
        if prior is not None and not compare_digest(prior.request_hash, params["request"]):
            raise RunConflict("IDEMPOTENCY_CONFLICT")
        return params, prior

    @staticmethod
    def _record(connection, params, *, preview=None, response=None):
        inserted = connection.execute(
            text("""
            INSERT INTO agent_research.portfolio_processing_operations
              (actor,analysis_id,operation,key_hash,request_hash,preview_id,response)
            VALUES (:actor,:analysis,:kind,:key,:request,:preview,CAST(:response AS jsonb))
            ON CONFLICT DO NOTHING RETURNING 1
        """),
            params
            | {
                "preview": preview,
                "response": _canonical(response).decode() if response else None,
            },
        ).scalar_one_or_none()
        if inserted is None:
            raise RunConflict("IDEMPOTENCY_CONFLICT")

    @staticmethod
    def _grant(connection, actor, analysis, receipt=None):
        return connection.execute(
            text("""
            SELECT g.*, r.state AS run_state, m.status AS attempt_status, m.confirmed_cost,
                   g.expires_at>clock_timestamp() AS live,
                   (SELECT e.occurred_at FROM agent_research.processing_events e
                    WHERE e.receipt_id=g.receipt_id AND e.state='REVOKED'
                    ORDER BY e.revision DESC LIMIT 1) AS revoked_at
            FROM agent_research.processing_grants g
            JOIN agent_research.runs r ON r.run_id=g.run_id
            LEFT JOIN agent_research.model_attempts m ON m.attempt_id=g.attempt_id
            WHERE g.actor=:actor AND r.kind='PORTFOLIO_EXPLANATION' AND r.input_ref=:analysis
            AND (CAST(:receipt AS uuid) IS NULL OR g.receipt_id=:receipt)
            ORDER BY g.created_at DESC,g.receipt_id DESC LIMIT 1
        """),
            {"actor": actor, "analysis": analysis, "receipt": receipt},
        ).one_or_none()

    @staticmethod
    def _latest_decline(connection, actor, analysis):
        return connection.execute(
            text("""
            SELECT response FROM agent_research.portfolio_processing_operations
            WHERE actor=:actor AND analysis_id=:analysis AND operation='DECISION'
              AND response->>'state'='DECLINED'
            ORDER BY created_at DESC LIMIT 1
        """),
            {"actor": actor, "analysis": analysis},
        ).scalar_one_or_none()

    @staticmethod
    def _status(analysis, version, state, *, reason=None):
        return {
            "purpose": PURPOSE,
            "analysisId": analysis,
            "analysisVersion": version,
            "state": state,
            "delivery": "NOT_SENT",
            "costState": "NOT_INCURRED",
            "receiptId": None,
            "previewConsumed": False,
            "revokedAt": None,
            "runId": None,
            "resultReference": None,
            "reasonCodes": [reason] if reason else [],
        }

    def _grant_status(self, analysis, version, row):
        state = {
            "AUTHORIZED": "SEND_AUTHORIZED",
            "DISPATCHED": "IN_FLIGHT",
            "ACCEPTED": "PROPOSAL_VALIDATED",
            "REVOKED": "REVOKED",
            "UNAVAILABLE": "BLOCKED",
        }[row.state]
        if row.state == "AUTHORIZED" and (
            not row.live or row.run_state not in {"QUEUED", "RUNNING"}
            or not self.processing.vault._available(row.preview_id)
        ):
            state = "BLOCKED"
        if row.state == "DISPATCHED" and row.attempt_status in {
            "OUTCOME_UNKNOWN",
            "RESULT_UNAVAILABLE",
            "UNSENT",
        }:
            state = "BLOCKED"
        reason = "PROVIDER_UNAVAILABLE" if state == "BLOCKED" else None
        result = self._status(analysis, version, state, reason=reason)
        result.update(
            receiptId=str(row.receipt_id),
            runId=str(row.run_id),
            previewConsumed=True,
            revokedAt=_timestamp(row.revoked_at) if row.revoked_at else None,
        )
        if row.attempt_id is not None and row.attempt_status != "UNSENT":
            result.update(
                delivery="SENT" if row.result_ref else "MAY_HAVE_BEEN_SENT",
                costState="KNOWN" if row.confirmed_cost is not None else "UNKNOWN",
            )
        if row.state == "ACCEPTED":
            result["resultReference"] = {"kind": "REPORT", "id": row.result_ref, "version": 1}
        return result

    def _preview_view(self, preview, authority, source, content):
        b = preview.binding
        return {
            "purpose": PURPOSE,
            "previewId": str(preview.preview_id),
            "analysisId": b.dialogue_id,
            "analysisVersion": source["version"],
            "purposeVersion": 1,
            "projectorVersion": 1,
            "schemaVersion": 1,
            "agentVersion": 1,
            "toolPolicyVersion": 1,
            "profileGeneration": b.profile_generation,
            "credentialGeneration": b.credential_generation,
            "modelGeneration": b.model_generation,
            "policyGeneration": b.policy_generation,
            "pricePolicyVersion": b.tariff_revision,
            "budgetPolicyVersion": authority.budget_policy_version,
            "projectionHash": sha256(content).hexdigest(),
            "projectionBinding": preview.commitment,
            "provider": b.provider,
            "profileId": b.profile_id,
            "modelId": b.model_id,
            "agentId": _AGENT,
            "toolAllowlist": ["READ_APPROVED_PORTFOLIO_FINDINGS"],
            "dataClasses": list(DATA_CLASSES),
            "projection": source["projection"],
            "observedAt": _timestamp(datetime.now(UTC)),
            "validUntil": _timestamp(preview.expires_at),
            "costCurrency": "USD",
            "costUpperBound": decimal_string(authority.cost_upper_bound),
            "costDecisionReference": _cost_ref(preview, authority),
        }

    def preview(self, actor, session, analysis, payload, key, trace, source):
        with self.engine.begin() as connection:
            scope = ReadOnlyScopedConnection(connection)
            self._version(source, payload["expectedAnalysisVersion"])
            if (self.enqueue is None or self.resolve_authority is None
                    or self.preview_profile is None):
                raise AgentResearchError(503, "PROVIDER_UNAVAILABLE")
            if payload["profileId"] != self.preview_profile["profileId"]:
                raise RunConflict("PROCESSING_GRANT_INVALID")
            params, prior = self._operation(
                connection, actor, analysis, "PREVIEW", key, payload, session
            )
            if self._grant(connection, actor, analysis) is not None or self._latest_decline(
                connection,
                actor,
                analysis,
            ):
                raise RunConflict("PROCESSING_GRANT_INVALID")
            content = self._projection(source)
            previous = self.processing.vault._entry(prior.preview_id).preview if prior else None
            run = previous.binding.run_id if previous else self.enqueue(actor, analysis, key, trace)
            authority, binding = self._authority(
                scope,
                actor,
                analysis,
                source["version"],
                run,
                payload["profileId"],
                content,
            )
            if previous:
                if (
                    previous.binding != binding
                    or previous.expires_at > authority.deadline
                    or self.processing.vault.read(previous, session=session) != content
                ):
                    raise RunConflict("PROCESSING_GRANT_INVALID")
                return self._preview_view(previous, authority, source, content)
            preview = self.processing.vault.issue(
                binding, session=session, content=content, deadline=authority.deadline
            )
            try:
                self._record(connection, params, preview=preview.preview_id)
            except Exception:
                self.processing.vault.discard(preview.preview_id)
                raise
            return self._preview_view(preview, authority, source, content)

    def check_dispatch(self, scope, binding):
        _, current = self._authority(
            scope,
            binding.actor,
            binding.dialogue_id,
            binding.dialogue_version,
            binding.run_id,
            binding.profile_id,
        )
        if current != replace(binding, provider_request_sha256=None):
            raise RunConflict("PROCESSING_GRANT_INVALID")

    def _send(self, connection, actor, session, analysis, source, payload, key):
        preview = self.processing.vault._entry(_id(payload["previewId"])).preview
        b = preview.binding
        if (b.actor, b.dialogue_id, b.dialogue_version, b.purpose) != (
            actor,
            analysis,
            source["version"],
            PURPOSE,
        ):
            raise RunConflict("PROCESSING_GRANT_INVALID")
        content = self.processing.vault.read(preview, session=session)
        if content != self._projection(source):
            raise RunConflict("PROCESSING_GRANT_INVALID")
        authority, current = self._authority(
            ReadOnlyScopedConnection(connection),
            actor,
            analysis,
            source["version"],
            b.run_id,
            b.profile_id,
            content,
        )
        if (
            current != b
            or preview.expires_at > authority.deadline
            or not compare_digest(payload["projectionBinding"], preview.commitment)
            or not compare_digest(payload["costDecisionReference"], _cost_ref(preview, authority))
        ):
            raise RunConflict("PROCESSING_GRANT_INVALID")
        receipt = self.processing.confirm(
            preview.preview_id,
            preview.commitment,
            b,
            session=session,
            key=key,
            check_current=self.check_dispatch,
            scope=ScopedConnection(connection),
        )
        row = self._grant(connection, actor, analysis, receipt.receipt_id)
        return self._grant_status(analysis, source["version"], row)

    def decide(self, actor, session, analysis, payload, key, source):
        discard = None
        cancel = None
        with self.engine.begin() as connection:
            self._version(source, payload["expectedAnalysisVersion"])
            params, previous = self._operation(
                connection, actor, analysis, "DECISION", key, payload
            )
            if previous:
                return previous.response
            current = self._grant(connection, actor, analysis)
            if payload["action"] == "SEND":
                if current is not None or self._latest_decline(connection, actor, analysis):
                    raise RunConflict("PROCESSING_GRANT_INVALID")
                response = self._send(connection, actor, session, analysis, source, payload, key)
            elif payload["action"] == "DECLINE":
                if current is not None:
                    raise RunConflict("PROCESSING_GRANT_INVALID")
                response = self._status(analysis, source["version"], "DECLINED")
            elif payload["action"] == "REVOKE":
                if current is None or current.receipt_id != _id(payload["receiptId"]):
                    raise RunConflict("PROCESSING_GRANT_REQUIRED")
                self.processing.revoke(
                    current.receipt_id,
                    actor=actor,
                    expected_revision=current.revision,
                    scope=ScopedConnection(connection),
                )
                row = self._grant(connection, actor, analysis, current.receipt_id)
                response = self._grant_status(analysis, source["version"], row)
                discard = current.preview_id
                if current.attempt_id:
                    cancel = (current.attempt_id, current.commitment)
            else:
                raise RunConflict("INVALID_REQUEST")
            self._record(connection, params, response=response)
        if discard:
            self.processing.vault.discard(discard)
        if cancel and self.notify_cancel:
            try:
                self.notify_cancel(*cancel)
            except Exception:
                pass  # Durably revoked before cancellation is requested.
        return response

    def status(self, actor, analysis, subject):
        with self.engine.connect() as connection:
            version = self._version(subject)
            row = self._grant(connection, actor, analysis)
            if row is not None:
                return self._grant_status(analysis, version, row)
            declined = self._latest_decline(connection, actor, analysis)
            if declined:
                return declined
            enabled = (
                self.resolve_authority is not None and self.enqueue is not None
                and self.preview_profile is not None
            )
            status = self._status(
                analysis,
                version,
                "AWAITING_DECISION" if enabled else "BLOCKED",
                reason="PROCESSING_GRANT_REQUIRED" if enabled else "CAPABILITY_UNAVAILABLE",
            )
            if enabled:
                status["previewProfile"] = self.preview_profile
            return status

    def persist_result(self, scope, binding, result_id, output):
        scope.execute(
            text("""
            INSERT INTO agent_research.portfolio_explanations
              (result_id,run_id,actor,analysis_id,analysis_version,document)
            VALUES (:result,:run,:actor,:analysis,:revision,CAST(:document AS jsonb))
        """),
            {
                "result": result_id,
                "run": binding.run_id,
                "actor": binding.actor,
                "analysis": binding.dialogue_id,
                "revision": binding.dialogue_version,
                "document": _canonical(output).decode(),
            },
        )

    def result(self, actor, analysis, result_id, subject):
        with self.engine.connect() as connection:
            version = self._version(subject)
            output = connection.execute(
                text("""
                SELECT r.document FROM agent_research.portfolio_explanations r
                JOIN agent_research.processing_grants g ON g.run_id=r.run_id
                  AND g.actor=r.actor AND g.result_ref=r.result_id
                WHERE r.actor=:actor AND r.analysis_id=:analysis AND r.analysis_version=:version
                  AND r.result_id=:result AND g.state='ACCEPTED'
            """),
                {"actor": actor, "analysis": analysis, "version": version, "result": result_id},
            ).scalar_one_or_none()
            if output is None:
                raise AgentResearchError(404, "RESOURCE_NOT_FOUND")
            return output | {
                "resultId": result_id,
                "analysisId": analysis,
                "analysisVersion": version,
            }
