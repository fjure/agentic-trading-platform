"""Public projections of existing Research runs and immutable local analyses."""

from packages.agent_research.run_state import TRANSITIONS, RunState

RESEARCH_CONTEXT = {"context": "RESEARCH", "namespace": "research"}
_KNOWN_STATES = frozenset(state.value for state in RunState)


def action(kind, identifier, version=None, *, related=None):
    result = {"action": kind, "id": identifier, "version": version}
    return result if related is None else result | {"relatedId": related}


def navigation(kind, resource):
    return {"kind": kind, "resource": resource, "reasonCodes": []}


def _task(identifier, version, context, observed, created, updated, **fields):
    return {
        "schemaVersion": "1",
        "taskId": identifier,
        "sourceId": identifier,
        "sourceVersion": version,
        "statusVersion": version,
        "contextReference": context,
        "observedAt": observed,
        "createdAt": created,
        "updatedAt": updated,
        "lastActivityAt": updated,
        "approvalReferences": [],
        "reportReferences": [],
        "allowedActions": [],
        "capabilityAvailability": "AVAILABLE",
        **fields,
    }


def local_analysis(row, observed):
    identifier, version, created = row["analysisId"], row["version"], row["createdAt"]
    analysis_ref = {"kind": "PORTFOLIO_ANALYSIS", "id": identifier, "version": version}
    audit = {"auditTraceId": row["traceId"]} if row.get("traceId") else {}
    return _task(
        identifier,
        version,
        row["contextReference"],
        observed,
        created,
        created,
        kind="PORTFOLIO_ANALYSIS",
        title="Lokale Portfolioanalyse",
        sourceType="PORTFOLIO_ANALYSIS",
        runId=None,
        rawState=RunState.COMPLETED,
        displayState=RunState.COMPLETED,
        resultAvailability="AVAILABLE",
        reasonCodes=[],
        deadlineAt=None,
        agentId=None,
        agentVersion=None,
        policyVersion=None,
        intentVersion=version,
        intentPurpose="LOCAL_PORTFOLIO_ANALYSIS_V1",
        methodVersion=row["methodVersion"],
        sourceReferences=[
            {"kind": "SNAPSHOT", "id": row["snapshotId"], "version": row["snapshotVersion"]}
        ],
        toolAllowlist=[],
        boundedProgress={"completed": 1, "total": 1, "percentage": "100", "reasonCodes": []},
        budgetSummary={
            "currency": "USD",
            "reserved": "0",
            "settled": "0",
            "costState": "NOT_INCURRED",
            "reasonCodes": [],
        },
        taskActions=[action("OPEN_ANALYSIS", identifier, version)],
        allowedActions=[navigation("OPEN_ANALYSIS", analysis_ref)],
        **audit,
    )


def research_run(row, observed):
    identifier, version = row["runId"], row["version"]
    known_state = row["state"] in _KNOWN_STATES
    state = RunState(row["state"]) if known_state else RunState.BLOCKED
    outcome, usage = row["providerOutcome"], row["usage"]
    reason = row.get("reasonCode")
    reasons = [] if known_state else ["CAPABILITY_UNAVAILABLE"]
    intent_version = row.get("dialogueVersion")
    if intent_version is None:
        reasons.append("SOURCE_REVISION_UNAVAILABLE")
    budget_reasons = ["OUTCOME_UNKNOWN"] if usage["costState"] == "UNKNOWN" else []
    hints = []
    approvals = []
    links = []
    if RunState.CANCELLED in TRANSITIONS.get(state, ()):
        hints.append(action("CANCEL_RUN", identifier, version))
    if known_state and all(row.get(field) for field in ("dialogueId", "dialogueVersion", "ideaId")):
        hints.append(
            action(
                "OPEN_DIALOGUE", row["dialogueId"], row["dialogueVersion"], related=row["ideaId"]
            )
        )
    if state == RunState.WAITING_FOR_APPROVAL and row.get("approvalId"):
        approval = {"kind": "EVIDENCE", "id": row["approvalId"], "version": 1}
        approvals.append(approval)
        links.append(navigation("OPEN_APPROVAL", approval))
        hints.append(action("OPEN_APPROVAL", row["approvalId"], 1))
    if state == RunState.WAITING_FOR_BATCH and row.get("batchId"):
        hints.append(action("OPEN_BATCH", row["batchId"]))
    report_id, report_version = row.get("reportId"), row.get("reportVersion")
    reports = []
    if known_state and report_id and report_version:
        hints.append(action("OPEN_REPORT", report_id, report_version))
        reports.append({"kind": "REPORT", "id": report_id, "version": report_version})
        links.append(navigation("OPEN_REPORT", reports[-1]))
    if reports:
        result = "AVAILABLE"
    elif row.get("result") == "ABSTAINED" and known_state:
        result = "ABSTAINED"
    else:
        result = "UNAVAILABLE"
    model = {"modelBinding": row["modelBinding"]} if row.get("modelBinding") else {}
    run_reason = {"runReasonCode": reason} if reason and known_state else {}
    intent = {"intentVersion": intent_version} if intent_version is not None else {}
    dialogue = row["kind"] == "DIALOGUE"
    return _task(
        identifier,
        version,
        RESEARCH_CONTEXT,
        observed,
        row["createdAt"],
        row["updatedAt"],
        kind="RESEARCH",
        title="Research-Frage" if dialogue else "Research-Auswertung",
        sourceType="RUN",
        runId=identifier,
        rawState=state,
        displayState=state,
        resultAvailability=result,
        reasonCodes=reasons,
        deadlineAt=row["deadlineAt"],
        agentId=row.get("registeredAgentId", row["agentId"]),
        agentVersion=row["agentVersion"],
        policyVersion=row["policyVersion"],
        intentPurpose="HYPOTHESIS_INTERPRETATION_V1" if dialogue else "RESEARCH_MONITORING_V1",
        providerOutcome=outcome,
        auditTraceId=row["traceId"],
        limits=row["limits"],
        toolAllowlist=row.get("toolAllowlist", []),
        capabilityAvailability="AVAILABLE" if known_state else "UNAVAILABLE",
        boundedProgress={
            "completed": usage["steps"],
            "total": None,
            "percentage": None,
            "reasonCodes": ["TOTAL_WORK_UNKNOWN"],
        },
        budgetSummary={
            "currency": usage["currency"],
            "reserved": usage["reservedCost"],
            "settled": usage.get("confirmedCost") if usage["costState"] != "UNKNOWN" else None,
            "costState": usage["costState"],
            "reasonCodes": budget_reasons,
        },
        reportReferences=reports,
        approvalReferences=approvals,
        allowedActions=links,
        taskActions=hints,
        **model,
        **run_reason,
        **intent,
    )
