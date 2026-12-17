"""历史评测运行、报告和尝试的 HTTP 响应转换。"""

from datetime import datetime
from typing import Self
from uuid import UUID

from opsswarm.control_plane.schemas import StrictApiModel
from opsswarm.evaluation.attempts import (
    EvaluationAttemptBudget,
    EvaluationAttemptPage,
    EvaluationAttemptStatus,
    EvaluationFailureCategory,
    StoredEvaluationAttempt,
)
from opsswarm.evaluation.metadata import (
    EvaluationExperimentSpec,
    EvaluationModeTelemetry,
    EvaluationRunTelemetry,
)
from opsswarm.evaluation.models import (
    InvestigationAggregateDelta,
    InvestigationAggregateMetrics,
    InvestigationBenchmarkReport,
    InvestigationModeBenchmark,
)
from opsswarm.evaluation.persistence import (
    EvaluationRunPage,
    StoredEvaluationRun,
    StoredEvaluationRunSummary,
)
from opsswarm.investigation.models import InvestigationMode


class EvaluationRunSummaryResponse(StrictApiModel):
    """评测面板列表所需的版本、运行器和聚合指标。"""

    id: UUID
    sequence: int
    dataset_key: str
    dataset_content_hash: str
    scoring_policy_version: str
    scenario_count: int
    runner_name: str
    experiment: EvaluationExperimentSpec
    repetition_index: int
    telemetry: EvaluationRunTelemetry
    generated_at: datetime
    created_at: datetime
    single_agent: InvestigationAggregateMetrics
    multi_agent: InvestigationAggregateMetrics
    delta: InvestigationAggregateDelta

    @classmethod
    def from_stored(cls, stored: StoredEvaluationRunSummary) -> Self:
        return cls.model_validate(stored.model_dump())


class EvaluationRunPageResponse(StrictApiModel):
    """按运行序号倒序游标返回的评测历史。"""

    items: list[EvaluationRunSummaryResponse]
    next_before_sequence: int | None

    @classmethod
    def from_page(cls, page: EvaluationRunPage) -> Self:
        return cls(
            items=[EvaluationRunSummaryResponse.from_stored(item) for item in page.items],
            next_before_sequence=page.next_before_sequence,
        )


class EvaluationRunResponse(EvaluationRunSummaryResponse):
    """一次评测运行的完整、可复核报告。"""

    idempotency_key: str
    report_content_hash: str
    report: InvestigationBenchmarkReport

    @classmethod
    def from_run(cls, stored: StoredEvaluationRun) -> Self:
        return cls.model_validate(stored.model_dump())


class EvaluationAttemptResponse(StrictApiModel):
    """一条真实模型评测尝试的预算、遥测和终态。"""

    id: UUID
    sequence: int
    dataset_key: str
    dataset_content_hash: str
    experiment: EvaluationExperimentSpec
    runner_name: str
    repetition_index: int
    scenario_id: str
    mode: InvestigationMode
    idempotency_key: str
    status: EvaluationAttemptStatus
    budget: EvaluationAttemptBudget
    telemetry: EvaluationModeTelemetry
    result: InvestigationModeBenchmark | None
    failure_category: EvaluationFailureCategory | None
    failure_message: str | None
    started_at: datetime
    finished_at: datetime | None
    created_at: datetime

    @classmethod
    def from_stored(cls, stored: StoredEvaluationAttempt) -> Self:
        return cls.model_validate(stored.model_dump())


class EvaluationAttemptPageResponse(StrictApiModel):
    """按尝试序号倒序游标返回的真实模型调用历史。"""

    items: list[EvaluationAttemptResponse]
    next_before_sequence: int | None

    @classmethod
    def from_page(cls, page: EvaluationAttemptPage) -> Self:
        return cls(
            items=[EvaluationAttemptResponse.from_stored(item) for item in page.items],
            next_before_sequence=page.next_before_sequence,
        )
