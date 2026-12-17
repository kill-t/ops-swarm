"""历史处置记录的 HTTP 响应与转换。"""

from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import JsonValue

from opsswarm.approval.models import ApprovalRequestStatus
from opsswarm.approval.persistence import StoredApprovalRequest
from opsswarm.control_plane.schemas import StrictApiModel
from opsswarm.execution import ExecutionStatus
from opsswarm.execution.persistence import StoredOperationExecution
from opsswarm.incidents import ActorType
from opsswarm.planning.models import (
    ActionParameters,
    ActionPlanStatus,
    ActionType,
    RiskLevel,
    TargetType,
    VerificationRule,
)
from opsswarm.planning.persistence import StoredActionPlan, StoredActionStep
from opsswarm.verification import (
    VerificationSampleStatus,
    VerificationStatus,
    VerificationWorkItemStatus,
)
from opsswarm.verification.persistence import (
    StoredVerificationRun,
    StoredVerificationSample,
    StoredVerificationWorkItem,
)


class ActionStepResponse(StrictApiModel):
    """计划中尚未授权执行的白名单动作。"""

    id: UUID
    step_order: int
    action_type: ActionType
    target_type: TargetType
    target_name: str
    parameters: ActionParameters
    risk_level: RiskLevel
    requires_human_approval: bool
    risk_rule_code: str
    risk_rationale: str
    verification: VerificationRule
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredActionStep) -> Self:
        return cls.model_validate(stored.model_dump())


class ActionPlanResponse(StrictApiModel):
    """绑定根因假设版本的结构化处置计划草案。"""

    id: UUID
    investigation_run_id: UUID
    hypothesis_id: UUID
    version: int
    status: ActionPlanStatus
    summary: str
    risk_level: RiskLevel
    requires_human_approval: bool
    risk_policy_version: str
    steps: tuple[ActionStepResponse, ...]
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredActionPlan) -> Self:
        return cls(
            id=stored.id,
            investigation_run_id=stored.investigation_run_id,
            hypothesis_id=stored.hypothesis_id,
            version=stored.version,
            status=stored.status,
            summary=stored.summary,
            risk_level=stored.risk_level,
            requires_human_approval=stored.requires_human_approval,
            risk_policy_version=stored.risk_policy_version,
            steps=tuple(ActionStepResponse.from_stored(step) for step in stored.steps),
            created_at=stored.created_at,
        )


class ApprovalRequestResponse(StrictApiModel):
    """绑定精确计划版本和内容摘要的审批请求。"""

    id: UUID
    incident_id: UUID
    action_plan_id: UUID
    action_plan_version: int
    plan_content_hash: str
    status: ApprovalRequestStatus
    requested_by_type: ActorType
    requested_by_id: str
    request_reason: str
    expires_at: datetime
    created_at: datetime
    decided_by_type: ActorType | None
    decided_by_id: str | None
    decision_reason: str | None
    decided_at: datetime | None

    @classmethod
    def from_stored(cls, stored: StoredApprovalRequest) -> Self:
        return cls.model_validate(stored.model_dump())


class OperationExecutionResponse(StrictApiModel):
    """不暴露内部租约令牌的执行记录。"""

    id: UUID
    idempotency_key: str
    incident_id: UUID
    approval_request_id: UUID
    action_plan_id: UUID
    action_plan_version: int
    action_step_id: UUID
    status: ExecutionStatus
    executor_name: str
    incident_version_before: int
    attempt_count: int
    locked_until: datetime | None
    result: dict[str, JsonValue] | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_stored(cls, stored: StoredOperationExecution) -> Self:
        return cls(
            id=stored.id,
            idempotency_key=stored.idempotency_key,
            incident_id=stored.incident_id,
            approval_request_id=stored.approval_request_id,
            action_plan_id=stored.action_plan_id,
            action_plan_version=stored.action_plan_version,
            action_step_id=stored.action_step_id,
            status=stored.status,
            executor_name=stored.executor_name,
            incident_version_before=stored.incident_version_before,
            attempt_count=stored.attempt_count,
            locked_until=stored.locked_until,
            result=stored.result.output if stored.result is not None else None,
            error_code=stored.failure.error_code if stored.failure is not None else None,
            error_message=stored.failure.message if stored.failure is not None else None,
            created_at=stored.created_at,
            updated_at=stored.updated_at,
            completed_at=stored.completed_at,
        )


class VerificationSampleResponse(StrictApiModel):
    """一个不可由客户端提交观测值的持久样本。"""

    id: UUID
    verification_run_id: UUID
    idempotency_key: str
    sequence: int
    status: VerificationSampleStatus
    signal: str
    observed_value: float | None
    threshold: float
    http_status: int | None
    error_code: str | None
    error_message: str | None
    observed_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredVerificationSample) -> Self:
        return cls(
            id=stored.id,
            verification_run_id=stored.verification_run_id,
            idempotency_key=stored.idempotency_key,
            sequence=stored.sequence,
            status=stored.status,
            signal=stored.signal,
            observed_value=stored.observed_value,
            threshold=stored.threshold,
            http_status=stored.http_status,
            error_code=stored.failure.error_code if stored.failure is not None else None,
            error_message=stored.failure.message if stored.failure is not None else None,
            observed_at=stored.observed_at,
        )


class VerificationRunResponse(StrictApiModel):
    """冻结规则、进度、终态和全部样本的恢复验证。"""

    id: UUID
    operation_execution_id: UUID
    incident_id: UUID
    action_step_id: UUID
    status: VerificationStatus
    verifier_name: str
    incident_version_before: int
    rule: VerificationRule
    successful_sample_count: int
    first_success_at: datetime | None
    last_observed_at: datetime | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    samples: tuple[VerificationSampleResponse, ...]

    @classmethod
    def from_stored(cls, stored: StoredVerificationRun) -> Self:
        return cls(
            id=stored.id,
            operation_execution_id=stored.operation_execution_id,
            incident_id=stored.incident_id,
            action_step_id=stored.action_step_id,
            status=stored.status,
            verifier_name=stored.verifier_name,
            incident_version_before=stored.incident_version_before,
            rule=stored.rule,
            successful_sample_count=stored.successful_sample_count,
            first_success_at=stored.first_success_at,
            last_observed_at=stored.last_observed_at,
            error_code=stored.failure.error_code if stored.failure is not None else None,
            error_message=stored.failure.message if stored.failure is not None else None,
            created_at=stored.created_at,
            updated_at=stored.updated_at,
            completed_at=stored.completed_at,
            samples=tuple(VerificationSampleResponse.from_stored(item) for item in stored.samples),
        )


class VerificationWorkItemResponse(StrictApiModel):
    """不暴露租约令牌的恢复验证调度状态。"""

    id: UUID
    verification_run_id: UUID
    status: VerificationWorkItemStatus
    next_sample_sequence: int
    available_at: datetime
    locked_by: str | None
    locked_until: datetime | None
    attempt_count: int
    consecutive_failure_count: int
    last_error_code: str | None
    last_error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None

    @classmethod
    def from_stored(cls, stored: StoredVerificationWorkItem) -> Self:
        return cls(
            id=stored.id,
            verification_run_id=stored.verification_run_id,
            status=stored.status,
            next_sample_sequence=stored.next_sample_sequence,
            available_at=stored.available_at,
            locked_by=stored.locked_by,
            locked_until=stored.locked_until,
            attempt_count=stored.attempt_count,
            consecutive_failure_count=stored.consecutive_failure_count,
            last_error_code=(
                stored.last_error.error_code if stored.last_error is not None else None
            ),
            last_error_message=(
                stored.last_error.message if stored.last_error is not None else None
            ),
            created_at=stored.created_at,
            updated_at=stored.updated_at,
            completed_at=stored.completed_at,
        )
