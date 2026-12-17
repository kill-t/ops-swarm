"""为独立审查组装与原综合调用精确同源的材料。"""

import json
from typing import Literal

from opsswarm.agents.memory.review_summary_facts import (
    METRIC_STATES_FIELD,
    SUMMARY_FACTS_FIELD,
    SUMMARY_FACTS_HINT,
    project_review_facts,
    restore_review_facts,
)
from opsswarm.agents.memory.summary_projection import (
    render_root_messages,
    restore_root_payload,
    root_view_saves,
    summary_payload,
)
from opsswarm.agents.memory.working_summaries import (
    WORKING_SUMMARIES_FIELD,
    read_working_summaries,
    restore_reports_from_working_summaries,
    working_summary_materials,
)
from opsswarm.investigation.budget.contracts import CallOperation
from opsswarm.investigation.budget.model_contracts import (
    ModelBudgetPolicy,
    ModelInput,
    TextModelMessage,
)
from opsswarm.investigation.budget.model_policy import allocate_input
from opsswarm.investigation.context.contracts import (
    ContextManifest,
    ContextMaterial,
    ContextPacket,
    ContextSources,
)
from opsswarm.investigation.context.deployment_evidence_view import (
    DEPLOYMENT_ROOT_REFS_V2,
    DEPLOYMENT_VIEW_POLICIES,
    EVIDENCE_VIEW_FIELD,
    REVIEW_EVIDENCE_PROMPT,
    REVIEW_EVIDENCE_READ_SCOPE_PROMPT,
    ReviewEvidencePromptVersion,
    deployment_evidence_payload,
    restore_deployment_evidence,
)
from opsswarm.investigation.context.prompts import (
    FOLLOW_UP_HYPOTHESIS_REVIEW_PROMPT,
    HYPOTHESIS_REVIEW_PROMPT,
    REVIEW_READ_SCOPE_HINT,
    THIRD_ROUND_HYPOTHESIS_REVIEW_PROMPT,
)
from opsswarm.investigation.context.review_policy import (
    REVIEW_CLAIM_CITATIONS,
    REVIEW_EVIDENCE_POLICIES,
    REVIEW_SUMMARY_FACTS,
    ReviewClaimCitationsVersion,
    ReviewSummaryFactsVersion,
)
from opsswarm.investigation.context.summary_policy import (
    PROJECTION_PROMPTS,
    SUMMARY_INPUT_POLICY,
    ProjectionPromptVersion,
)
from opsswarm.investigation.context.validation import validate_context
from opsswarm.investigation.review.contracts import FOLLOW_UP_SCOPE_POLICY
from opsswarm.investigation.synthesis.contracts import OpenHypothesisRecord
from opsswarm.investigation.tasks.errors import TaskFactConflict

FOLLOW_UP_SCOPE_HINT = (
    " 补查建议保留完整 question，并在 targets 拆出所有取证目标，包括可能超出权限的目标。"
    " 每个目标写服务、专业、单一信号、仅针对该目标的问题和时间范围。"
    " lookback_seconds 是窗口长度，end_offset_seconds 是窗口结束距固定现场截止的秒数。"
    " 现场只支持订单服务的 fault_lab_events 日志、deployment_changes 变更及固定指标"
    " http_5xx_ratio、database_pool_saturation、redis_unavailable_ratio。"
    " 其他信号写出实际所需名称；不要用已有信号代替缺失信号或删去跨服务目标。"
    " 查到或读到材料仅代表已取证，空结果不能证明服务正常。"
)
REVIEW_PROMPT_VERSION: Literal["open-hypothesis-review-v1"] = "open-hypothesis-review-v1"
CLAIM_CITATION_HINT = (
    " rationale 中最多三条关键主张各占一行，并可在句末附一条出处，格式为"
    "“主张句。【证据:证据ID｜属性中的连续原文摘录】”。标记内不换行，摘录取 4 至 120 个字符。"
    " 仅引用已填在支持或反证列表中的证据。保留原判断、反证和未知，无法逐字引用时省略标记。"
    " 同一证据 ID 只放一个结构化引用列表。若有直接反驳当前假设的事实，将该 ID 仅列为反证，"
    " 早先不同时间的信号在理由中说明。"
)
FOLLOW_UP_REVIEW_PROMPT_VERSION: Literal["follow-up-open-hypothesis-review-v1"] = (
    "follow-up-open-hypothesis-review-v1"
)
THIRD_ROUND_REVIEW_PROMPT_VERSION: Literal["third-round-open-hypothesis-review-v1"] = (
    "third-round-open-hypothesis-review-v1"
)
ReviewPromptVersion = Literal[
    "open-hypothesis-review-v1",
    "follow-up-open-hypothesis-review-v1",
    "third-round-open-hypothesis-review-v1",
]
ReviewRoleVersion = Literal[
    "independent-review-v1",
    "independent-follow-up-review-v1",
    "independent-third-round-review-v1",
]


class ReviewContextBuilder:
    """核对假设来源，并为审查调用形成不可扩大范围的上下文。"""

    def build(
        self,
        supplied: ModelInput,
        sources: ContextSources,
        operation: CallOperation,
        policy: ModelBudgetPolicy,
    ) -> ContextPacket:
        if (
            sources.context_policy_version != "summary-context-v1"
            or sources.workflow_version != "v3"
            or operation != CallOperation.REVIEW
            or sources.open_hypothesis is None
            or sources.source_synthesis_manifest is None
            or sources.round_number not in (1, 2, 3)
        ):
            raise TaskFactConflict("context_operation_invalid", "独立审查缺少固定的假设来源")
        hypothesis = OpenHypothesisRecord.model_validate(
            sources.open_hypothesis.model_dump(mode="json")
        )
        tasks = sorted(sources.tasks, key=lambda task: task.assignment.role.value)
        review_evidence_policy = sources.review_evidence_policy
        if review_evidence_policy is not None and (
            review_evidence_policy not in REVIEW_EVIDENCE_POLICIES
            or sources.summary_input_policy != SUMMARY_INPUT_POLICY
        ):
            raise TaskFactConflict("context_scope_mismatch", "审查证据投影策略不受支持")
        project_evidence = (
            sources.round_number == 1 and review_evidence_policy in DEPLOYMENT_VIEW_POLICIES
        )
        project_facts = review_evidence_policy == REVIEW_SUMMARY_FACTS
        summaries = read_working_summaries(
            tasks,
            run_id=sources.run_id,
            mismatch_message="独立审查需要与当前轮次事实一致的工作摘要",
        )

        try:
            if len(supplied.messages) != 2 or tuple(m.role for m in supplied.messages) != (
                "system",
                "user",
            ):
                raise ValueError("上下文消息数量错误")
            payload = json.loads(supplied.messages[1].content)
            if not isinstance(payload, dict):
                raise ValueError("上下文必须是对象")
            if SUMMARY_FACTS_FIELD in payload or METRIC_STATES_FIELD in payload:
                if not project_facts:
                    raise ValueError("审查摘要事实超出固定策略范围")
                payload = restore_review_facts(
                    payload,
                    [summary.model_dump(mode="json") for summary in summaries],
                    version=REVIEW_SUMMARY_FACTS,
                )
            restore_root_payload(
                payload, run_id=str(sources.run_id), policy=sources.summary_input_policy
            )
            if EVIDENCE_VIEW_FIELD in payload:
                if not project_evidence:
                    raise ValueError("审查证据视图超出固定策略范围")
                frozen_evidence = sorted(
                    (item for task in tasks for item in task.evidence.snapshot.evidence),
                    key=lambda item: item.evidence_id,
                )
                restore_deployment_evidence(
                    payload, [item.model_dump(mode="json") for item in frozen_evidence]
                )
            actual_hypothesis = OpenHypothesisRecord.model_validate(payload.pop("open_hypothesis"))
            if actual_hypothesis != hypothesis:
                raise ValueError("图输入与持久假设不符")
            restore_reports_from_working_summaries(payload, summaries)
            normalized = supplied.model_copy(
                update={
                    "messages": (
                        supplied.messages[0],
                        TextModelMessage(
                            role="user",
                            content=json.dumps(
                                payload,
                                ensure_ascii=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            ),
                        ),
                    )
                }
            )
        except (KeyError, TypeError, ValueError):
            raise TaskFactConflict(
                "context_input_invalid", "无法解析或核对独立审查上下文"
            ) from None
        validated = validate_context(normalized, sources, operation)
        base_materials = working_summary_materials(validated.materials, summaries)
        source_manifest = sources.source_synthesis_manifest
        expected_version = (
            SUMMARY_INPUT_POLICY if sources.summary_input_policy else "summary-context-v1"
        )
        if (
            base_materials != source_manifest.materials
            or source_manifest.version != expected_version
        ):
            raise TaskFactConflict(
                "hypothesis_review_material_mismatch",
                "独立审查材料与开放假设来源综合调用不一致",
            )
        evidence = [item.model_dump(mode="json") for item in validated.evidence]
        assembled: dict[str, object] = {
            "incident": sources.request.model_dump(mode="json"),
            "evidence": evidence,
            WORKING_SUMMARIES_FIELD: [s.model_dump(mode="json") for s in summaries],
            "open_hypothesis": hypothesis.model_dump(mode="json"),
            "task_context": {
                "investigation_run_id": str(sources.run_id),
                "tasks": [
                    {"task_id": str(t.task_id), **t.assignment.model_dump(mode="json")}
                    for t in tasks
                ],
                "completion_requirement": "独立核对支持、反证、缺口和竞争性解释",
            },
        }
        if supplied.structured_output_method == "json_mode":
            assembled["output_json_schema"] = supplied.output_schema

        prompt_version: (
            ReviewPromptVersion
            | ProjectionPromptVersion
            | ReviewEvidencePromptVersion
            | ReviewSummaryFactsVersion
            | ReviewClaimCitationsVersion
        )
        role_version: ReviewRoleVersion
        if sources.round_number == 1:
            prompt = HYPOTHESIS_REVIEW_PROMPT
            prompt_version = REVIEW_PROMPT_VERSION
            role_version = "independent-review-v1"
        elif sources.round_number == 2:
            prompt = FOLLOW_UP_HYPOTHESIS_REVIEW_PROMPT
            prompt_version = FOLLOW_UP_REVIEW_PROMPT_VERSION
            role_version = "independent-follow-up-review-v1"
        elif sources.round_number == 3:
            prompt = THIRD_ROUND_HYPOTHESIS_REVIEW_PROMPT
            prompt_version = THIRD_ROUND_REVIEW_PROMPT_VERSION
            role_version = "independent-third-round-review-v1"
        else:
            raise TaskFactConflict("context_operation_invalid", "独立审查轮次不受支持")
        if sources.summary_input_policy is not None:
            if sources.summary_input_policy != SUMMARY_INPUT_POLICY:
                raise TaskFactConflict("context_scope_mismatch", "根摘要投影策略不受支持")
            prompt_version = PROJECTION_PROMPTS[role_version]
        base_prompt = prompt
        prompt, root = summary_payload(
            assembled, prompt, run_id=str(sources.run_id), policy=sources.summary_input_policy
        )
        if project_evidence:
            prompt_version = REVIEW_EVIDENCE_PROMPT
            if review_evidence_policy == DEPLOYMENT_ROOT_REFS_V2:
                prompt_version = REVIEW_EVIDENCE_READ_SCOPE_PROMPT
                prompt += REVIEW_READ_SCOPE_HINT
            prompt, root = deployment_evidence_payload(prompt, root)
        if project_facts:
            prompt_version = REVIEW_SUMMARY_FACTS
            facts = project_review_facts(assembled, version=REVIEW_SUMMARY_FACTS)
            facts_prompt = base_prompt + SUMMARY_FACTS_HINT
            if root_view_saves(prompt, root, facts_prompt, facts):
                prompt, root = facts_prompt, facts
        if review_evidence_policy == REVIEW_CLAIM_CITATIONS:
            prompt_version = REVIEW_CLAIM_CITATIONS
            prompt += CLAIM_CITATION_HINT
        if sources.follow_up_scope_policy == FOLLOW_UP_SCOPE_POLICY:
            prompt += FOLLOW_UP_SCOPE_HINT
        model_input = ModelInput(
            messages=render_root_messages(prompt, root),
            output_schema=supplied.output_schema,
            tool_schema=supplied.tool_schema,
            structured_output_method=supplied.structured_output_method,
        )

        materials = base_materials + (
            ContextMaterial(
                kind="open_hypothesis",
                material_id=hypothesis.id,
                version=hypothesis.version,
                content_sha256=hypothesis.content_sha256,
            ),
        )
        allocation = allocate_input(policy, model_input, prompt_version=prompt_version)
        return ContextPacket(
            model_input=model_input,
            manifest=ContextManifest(
                version=expected_version,
                investigation_run_id=sources.run_id,
                task_id=None,
                role="reviewer",
                role_version=role_version,
                workflow_version="v3",
                prompt_version=prompt_version,
                evidence_policy_version=sources.evidence_policy_version,
                materials=materials,
                allocation=allocation,
            ),
        )
