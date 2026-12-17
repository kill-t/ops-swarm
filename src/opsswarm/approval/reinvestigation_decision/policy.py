"""重建历史回流审批决定及其当前适用性。"""

from datetime import datetime

from opsswarm.approval.decision.policy import target as target
from opsswarm.approval.reinvestigation_candidate.contracts import ReflowRequestRecord
from opsswarm.approval.reinvestigation_decision.contracts import (
    ReflowDecisionAction,
    ReflowDecisionAvailability,
    ReflowDecisionContent,
    ReflowDecisionError,
    ReflowDecisionRecord,
)
from opsswarm.investigation.context.hashing import content_hash
from opsswarm.planning.reinvestigation_candidate.contracts import ReflowPlanRecord


def build_content(
    request: ReflowRequestRecord, plan: ReflowPlanRecord, *, action: ReflowDecisionAction
) -> ReflowDecisionContent:
    if (
        request.plan_id != plan.id
        or request.investigation_run_id != plan.investigation_run_id
        or request.candidate_job_id != plan.candidate_job_id
        or request.plan_content_sha256 != plan.content_sha256
        or plan.content_sha256 != content_hash(plan.content)
        or request.previous_incident_version != plan.incident_version
        or plan.content.candidate_job_id != plan.candidate_job_id
    ):
        raise ReflowDecisionError("reflow_decision_source_invalid", "请求与完整原草案不一致")
    return ReflowDecisionContent(
        request_id=request.id,
        plan_id=plan.id,
        plan_content_sha256=plan.content_sha256,
        outcome=target(action)[0],
        plan=plan.content,
    )


def decision_availability(
    record: ReflowDecisionRecord,
    *,
    basis_current: bool,
    expires_at: datetime,
    now: datetime,
) -> ReflowDecisionAvailability:
    if any(value.tzinfo is None or value.utcoffset() is None for value in (now, expires_at)):
        raise ValueError("决定阶段时间必须包含时区")
    if record.outcome != "approved":
        return "recorded"
    if now >= expires_at:
        return "expired"
    return "current" if basis_current else "stale"
