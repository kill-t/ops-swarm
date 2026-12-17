"""上下文输入、材料引用与每次调用的不可变清单。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from opsswarm.investigation.budget.model_contracts import ModelAllocation
from opsswarm.investigation.context.deployment_evidence_view import (
    REVIEW_EVIDENCE_PROMPT,
    REVIEW_EVIDENCE_READ_SCOPE_PROMPT,
    SYNTHESIS_EVIDENCE_PROMPT,
    ReviewEvidencePromptVersion,
)
from opsswarm.investigation.context.review_policy import (
    REVIEW_CLAIM_CITATIONS,
    REVIEW_SUMMARY_FACTS,
    ReviewClaimCitationsVersion,
    ReviewSummaryFactsVersion,
)
from opsswarm.investigation.context.summary_policy import (
    PROJECTION_PROMPTS,
    SUMMARY_INPUT_POLICY,
    ProjectionPromptVersion,
)
from opsswarm.investigation.coordination.contracts import CoordinationPromptVersion
from opsswarm.investigation.loop.contracts import AnyModelInput
from opsswarm.investigation.loop.prompts import PreviewGainPolicy
from opsswarm.investigation.loop.repetition import RepeatReadNotice
from opsswarm.investigation.models import (
    EvidenceKind,
    EvidenceObservation,
    InvestigationRequest,
    SpecialistReport,
)
from opsswarm.investigation.tasks.contracts import TaskAssignment, TaskModel
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion, TaskEvidenceRecord
from opsswarm.investigation.tasks.results import TaskResultRecord

if TYPE_CHECKING:
    from opsswarm.investigation.synthesis.contracts import OpenHypothesisRecord
    from opsswarm.investigation.working_summary.contracts import WorkingSummaryRecord

ContextPolicyVersion = Literal[
    "task-context-v1",
    "evidence-read-v1",
    "summary-context-v1",
    "runbook-read-v1",
]
CONTEXT_POLICY_VERSION: ContextPolicyVersion = "task-context-v1"
CONTEXT_PROMPT_VERSION: Literal["fixed-task-context-v1"] = "fixed-task-context-v1"


class TaskContextInput(TaskModel):
    """固定图传递的材料契约，不接受任意聊天历史或授权。"""

    incident: InvestigationRequest
    specialist: EvidenceKind | None = None
    evidence: tuple[EvidenceObservation, ...] = Field(max_length=60)
    reports: tuple[SpecialistReport, ...] = Field(default=(), max_length=3)


class ContextMaterial(TaskModel):
    kind: Literal[
        "incident_input",
        "coordination_policy",
        "task_assignment",
        "task_evidence",
        "task_result",
        "task_working_summary",
        "open_hypothesis",
        "runbook_catalog",
        "runbook_content",
        "experience_selection",
        "confirmed_experience",
    ]
    material_id: UUID
    version: str = Field(min_length=1, max_length=100)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_ids: tuple[str, ...] = Field(default=(), max_length=20)


class ContextManifest(TaskModel):
    version: (
        ContextPolicyVersion
        | Literal[
            "coordination-context-v1",
            "coordination-experience-v1",
            "evidence-history-preview-v1",
            "evidence-history-dedup-v2",
            "evidence-page-context-v1",
            "summary-projection-v1",
        ]
    ) = CONTEXT_POLICY_VERSION
    investigation_run_id: UUID
    task_id: UUID | None
    role: Literal["log", "metric", "change", "synthesis", "coordinator", "reviewer"]
    role_version: Literal[
        "fixed-roles-v1",
        "dynamic-coordinator-v1",
        "dynamic-coordinator-experience-v1",
        "dynamic-synthesis-v1",
        "dynamic-follow-up-synthesis-v1",
        "dynamic-third-round-synthesis-v1",
        "independent-review-v1",
        "independent-follow-up-review-v1",
        "independent-third-round-review-v1",
    ] = "fixed-roles-v1"
    workflow_version: Literal["v2", "v3"] = "v2"
    prompt_version: (
        ProjectionPromptVersion
        | ReviewEvidencePromptVersion
        | ReviewSummaryFactsVersion
        | ReviewClaimCitationsVersion
        | CoordinationPromptVersion
        | Literal[
            "fixed-task-context-v1",
            "evidence-read-v1",
            "summary-context-v1",
            "runbook-read-v1",
            "evidence-history-preview-v1",
            "evidence-history-dedup-v2",
            "evidence-page-v1",
            "open-hypothesis-synthesis-v1",
            "synthesis-outcome-prompt-v1",
            "follow-up-open-hypothesis-synthesis-v1",
            "third-round-open-hypothesis-synthesis-v1",
            "open-hypothesis-review-v1",
            "follow-up-open-hypothesis-review-v1",
            "third-round-open-hypothesis-review-v1",
        ]
    ) = CONTEXT_PROMPT_VERSION
    evidence_policy_version: EvidencePolicyVersion
    materials: tuple[ContextMaterial, ...] = Field(min_length=2, max_length=11)
    tool_names: tuple[str, ...] = Field(default=(), max_length=2)
    trimming: tuple[str, ...] = Field(default=(), max_length=6)
    repeat_read_notice: RepeatReadNotice | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    preview_gain_policy: PreviewGainPolicy | None = Field(
        default=None, exclude_if=lambda v: v is None
    )
    allocation: ModelAllocation

    @model_validator(mode="after")
    def validate_strategy(self) -> Self:
        if self.preview_gain_policy is not None and (
            self.version not in ("evidence-history-dedup-v2", "evidence-page-context-v1")
            or self.tool_names != ("read_evidence",)
        ):
            raise ValueError("预览收益回退只适用于现场全文读取历史")
        notice = self.repeat_read_notice
        if notice is not None and (
            self.version not in ("evidence-history-dedup-v2", "evidence-page-context-v1")
            or self.tool_names
            != (("read_evidence",) if notice.offset is None else ("read_evidence_page",))
            or not any(
                item.kind == "task_evidence" and notice.evidence_id in item.evidence_ids
                for item in self.materials
            )
        ):
            raise ValueError("重复读取提醒必须绑定当前专业证据和工具")
        if self.version == SUMMARY_INPUT_POLICY:
            synthesis = self.role == "synthesis"
            kinds = tuple(item.kind for item in self.materials)
            expected_prompt: str | None = PROJECTION_PROMPTS.get(self.role_version)
            if (self.role_version, self.prompt_version) in (
                ("independent-review-v1", REVIEW_EVIDENCE_PROMPT),
                ("independent-review-v1", REVIEW_EVIDENCE_READ_SCOPE_PROMPT),
                ("dynamic-synthesis-v1", SYNTHESIS_EVIDENCE_PROMPT),
            ):
                expected_prompt = self.prompt_version
            if (
                synthesis
                and expected_prompt
                and self.prompt_version == "synthesis-outcome-prompt-v1"
            ):
                expected_prompt = self.prompt_version
            if (
                not synthesis
                and expected_prompt
                and self.prompt_version
                in (
                    REVIEW_SUMMARY_FACTS,
                    REVIEW_CLAIM_CITATIONS,
                )
            ):
                expected_prompt = self.prompt_version
            if (
                self.workflow_version != "v3"
                or self.role not in ("synthesis", "reviewer")
                or self.task_id is not None
                or self.evidence_policy_version != "task-evidence-live-dynamic-mcp-v1"
                or self.prompt_version != expected_prompt
                or synthesis != self.role_version.startswith("dynamic-")
                or self.allocation.prompt_version != self.prompt_version
                or self.tool_names
                or self.trimming
                or not 4 <= len(kinds) - (not synthesis) <= 10
                or (synthesis and "open_hypothesis" in kinds)
                or (
                    not synthesis
                    and (kinds.count("open_hypothesis") != 1 or kinds[-1] != "open_hypothesis")
                )
            ):
                raise ValueError("根摘要投影与现场角色、材料或提示不匹配")
            return self
        if self.version == "evidence-page-context-v1":
            if (
                self.workflow_version != "v3"
                or self.role not in ("log", "metric", "change")
                or self.role_version != "fixed-roles-v1"
                or self.task_id is None
                or self.prompt_version != "evidence-page-v1"
                or self.evidence_policy_version != "task-evidence-live-dynamic-mcp-v1"
                or self.tool_names not in (("read_evidence",), ("read_evidence_page",))
                or tuple(item.kind for item in self.materials)
                != ("incident_input", "task_assignment", "task_evidence")
                or len(set(self.trimming)) != len(self.trimming)
            ):
                raise ValueError("分页上下文与现场专业材料不匹配")
            return self
        if self.version in ("evidence-history-preview-v1", "evidence-history-dedup-v2"):
            if (
                self.workflow_version != "v3"
                or self.role not in ("log", "metric", "change")
                or self.role_version != "fixed-roles-v1"
                or self.task_id is None
                or self.prompt_version != self.version
                or self.evidence_policy_version != "task-evidence-live-dynamic-mcp-v1"
                or self.tool_names != ("read_evidence",)
                or tuple(item.kind for item in self.materials)
                != ("incident_input", "task_assignment", "task_evidence")
                or len(set(self.trimming)) != len(self.trimming)
            ):
                raise ValueError("历史预览策略与现场专业材料不匹配")
            return self
        if self.trimming:
            raise ValueError("旧上下文策略不能保存历史预览记录")
        if self.role == "coordinator":
            if self.prompt_version in (
                "coordination-role-key-plan-v1",
                "coordination-experience-role-key-v1",
            ) and (
                self.workflow_version != "v3"
                or self.evidence_policy_version != "task-evidence-live-dynamic-mcp-v1"
                or self.allocation.prompt_version != self.prompt_version
            ):
                raise ValueError("任务键提示版本必须绑定现场协调调用")
            if self.version == "coordination-experience-v1":
                kinds = tuple(item.kind for item in self.materials)
                if (
                    self.workflow_version != "v3"
                    or self.task_id is not None
                    or self.role_version != "dynamic-coordinator-experience-v1"
                    or self.prompt_version
                    not in (
                        "coordination-experience-plan-v1",
                        "coordination-experience-role-key-v1",
                    )
                    or self.evidence_policy_version
                    not in ("task-evidence-v1", "task-evidence-live-dynamic-mcp-v1")
                    or self.tool_names
                    or self.trimming
                    or not 3 <= len(kinds) <= 6
                    or kinds[:3]
                    != ("incident_input", "coordination_policy", "experience_selection")
                    or any(kind != "confirmed_experience" for kind in kinds[3:])
                    or any(item.evidence_ids for item in self.materials[2:])
                ):
                    raise ValueError("协调经验上下文策略、材料或权限不匹配")
                return self
            if (
                self.version != "coordination-context-v1"
                or self.task_id is not None
                or self.role_version != "dynamic-coordinator-v1"
                or self.prompt_version
                not in ("coordination-plan-v1", "coordination-role-key-plan-v1")
                or self.evidence_policy_version
                not in ("task-evidence-v1", "task-evidence-live-dynamic-mcp-v1")
                or (
                    self.evidence_policy_version == "task-evidence-live-dynamic-mcp-v1"
                    and self.workflow_version != "v3"
                )
                or self.tool_names
                or self.trimming
                or tuple(item.kind for item in self.materials)
                != ("incident_input", "coordination_policy")
            ):
                raise ValueError("协调上下文策略、材料或权限不匹配")
            return self
        if self.role == "synthesis" and self.workflow_version == "v3":
            synthesis_version = (
                self.role_version,
                self.prompt_version,
            ) in (
                ("dynamic-synthesis-v1", "open-hypothesis-synthesis-v1"),
                (
                    "dynamic-follow-up-synthesis-v1",
                    "follow-up-open-hypothesis-synthesis-v1",
                ),
                (
                    "dynamic-third-round-synthesis-v1",
                    "third-round-open-hypothesis-synthesis-v1",
                ),
            )
            if (
                self.prompt_version == "synthesis-outcome-prompt-v1"
                and self.evidence_policy_version == "task-evidence-live-dynamic-mcp-v1"
                and self.role_version
                in (
                    "dynamic-synthesis-v1",
                    "dynamic-follow-up-synthesis-v1",
                    "dynamic-third-round-synthesis-v1",
                )
            ):
                synthesis_version = True
            if (
                self.version != "summary-context-v1"
                or self.task_id is not None
                or not synthesis_version
                or self.tool_names
                or self.trimming
                or len(self.materials) < 4
            ):
                raise ValueError("动态综合上下文策略、材料或权限不匹配")
            return self
        if self.role == "reviewer":
            review_version = (
                self.role_version,
                self.prompt_version,
            ) in (
                ("independent-review-v1", "open-hypothesis-review-v1"),
                (
                    "independent-follow-up-review-v1",
                    "follow-up-open-hypothesis-review-v1",
                ),
                (
                    "independent-third-round-review-v1",
                    "third-round-open-hypothesis-review-v1",
                ),
            )
            if (
                self.version != "summary-context-v1"
                or self.workflow_version != "v3"
                or self.task_id is not None
                or not review_version
                or self.tool_names
                or self.trimming
                or len(self.materials) < 5
                or tuple(item.kind for item in self.materials).count("open_hypothesis") != 1
                or self.materials[-1].kind != "open_hypothesis"
            ):
                raise ValueError("独立审查上下文策略、材料或权限不匹配")
            return self
        if (
            self.version in ("coordination-context-v1", "coordination-experience-v1")
            or self.role_version != "fixed-roles-v1"
            or len(self.materials) < 3
        ):
            raise ValueError("任务上下文策略、角色版本或材料不匹配")
        loop = (
            self.version
            in (
                "evidence-read-v1",
                "summary-context-v1",
                "runbook-read-v1",
            )
            and self.role != "synthesis"
        )
        prompt = (
            "runbook-read-v1"
            if self.version == "runbook-read-v1" and loop
            else "evidence-read-v1"
            if loop
            else (
                "summary-context-v1"
                if self.version == "summary-context-v1"
                else "fixed-task-context-v1"
            )
        )
        expected_tools = ("read_evidence",) if loop else ()
        tools_valid = self.tool_names == expected_tools
        if self.version == "runbook-read-v1" and self.role != "synthesis":
            tools_valid = self.tool_names in (
                ("read_evidence",),
                ("read_evidence", "read_runbook"),
            )
        runbook_kinds = tuple(
            item.kind
            for item in self.materials
            if item.kind in ("runbook_catalog", "runbook_content")
        )
        runbook_materials_valid = (
            runbook_kinds.count("runbook_catalog") == 1
            if self.version == "runbook-read-v1" and self.role != "synthesis"
            else not runbook_kinds
        )
        if (
            not tools_valid
            or self.prompt_version != prompt
            or not runbook_materials_valid
            or (self.version == "runbook-read-v1" and self.workflow_version != "v2")
        ):
            raise ValueError("上下文策略与提示、工具集合不匹配")
        return self


class ContextPacket(TaskModel):
    model_input: AnyModelInput
    manifest: ContextManifest


@dataclass(frozen=True)
class ContextTaskMaterial:
    task_id: UUID
    assignment: TaskAssignment
    evidence: TaskEvidenceRecord
    result: TaskResultRecord | None
    working_summary: WorkingSummaryRecord | None = None


@dataclass(frozen=True)
class ContextSources:
    run_id: UUID
    task_id: UUID | None
    request: InvestigationRequest
    evidence_policy_version: EvidencePolicyVersion
    tasks: tuple[ContextTaskMaterial, ...]
    workflow_version: Literal["v2", "v3"] = "v2"
    context_policy_version: ContextPolicyVersion = CONTEXT_POLICY_VERSION
    round_number: int | None = None
    open_hypothesis: OpenHypothesisRecord | None = None
    source_synthesis_manifest: ContextManifest | None = None
    evidence_history_policy: str | None = None
    evidence_read_policy: str | None = None
    summary_input_policy: str | None = None
    synthesis_outcome_policy: str | None = None
    follow_up_scope_policy: str | None = None
    review_evidence_policy: str | None = None
    repeat_read_hint_policy: str | None = None
