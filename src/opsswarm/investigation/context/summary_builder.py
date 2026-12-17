"""将已完成工作的不可变摘要送入综合节点，保留全部有界证据。"""

import json
from typing import Literal

from opsswarm.agents.memory.summary_projection import (
    INPUT_VIEW_FIELD,
    render_root_messages,
    restore_root_payload,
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
    ContextPacket,
    ContextSources,
)
from opsswarm.investigation.context.deployment_evidence_view import (
    EVIDENCE_VIEW_FIELD,
    ROOT_DEPLOYMENT_VIEW_POLICIES,
    SYNTHESIS_EVIDENCE_PROMPT,
    ReviewEvidencePromptVersion,
    deployment_evidence_payload,
    restore_deployment_evidence,
)
from opsswarm.investigation.context.prompts import (
    FOLLOW_UP_OPEN_HYPOTHESIS_PROMPT,
    OPEN_HYPOTHESIS_PROMPT,
    SUMMARY_PROMPT,
    THIRD_ROUND_OPEN_HYPOTHESIS_PROMPT,
)
from opsswarm.investigation.context.summary_policy import (
    PROJECTION_PROMPTS,
    SUMMARY_INPUT_POLICY,
    ProjectionPromptVersion,
)
from opsswarm.investigation.context.validation import validate_context
from opsswarm.investigation.synthesis.abstention import (
    SYNTHESIS_OUTCOME_POLICY,
    SYNTHESIS_OUTCOME_PROMPT,
)
from opsswarm.investigation.tasks.errors import TaskFactConflict

SUMMARY_PROMPT_VERSION: Literal["summary-context-v1"] = "summary-context-v1"
OPEN_HYPOTHESIS_PROMPT_VERSION: Literal["open-hypothesis-synthesis-v1"] = (
    "open-hypothesis-synthesis-v1"
)
FOLLOW_UP_OPEN_HYPOTHESIS_PROMPT_VERSION: Literal["follow-up-open-hypothesis-synthesis-v1"] = (
    "follow-up-open-hypothesis-synthesis-v1"
)
THIRD_ROUND_OPEN_HYPOTHESIS_PROMPT_VERSION: Literal["third-round-open-hypothesis-synthesis-v1"] = (
    "third-round-open-hypothesis-synthesis-v1"
)


class SummaryContextBuilder:
    def build(
        self,
        supplied: ModelInput,
        sources: ContextSources,
        operation: CallOperation,
        policy: ModelBudgetPolicy,
    ) -> ContextPacket:
        if sources.context_policy_version != SUMMARY_PROMPT_VERSION or operation != (
            CallOperation.SYNTHESIZE
        ):
            raise TaskFactConflict("context_operation_invalid", "工作摘要仅供新版综合节点消费")
        tasks = sorted(sources.tasks, key=lambda task: task.assignment.role.value)
        project_evidence = (
            sources.review_evidence_policy in ROOT_DEPLOYMENT_VIEW_POLICIES
            and sources.workflow_version == "v3"
            and sources.round_number == 1
            and sources.summary_input_policy == SUMMARY_INPUT_POLICY
        )
        summaries = read_working_summaries(
            tasks,
            run_id=sources.run_id,
            mismatch_message="综合需要与任务、结果和证据一致的工作摘要",
        )

        normalized = supplied
        try:
            if len(supplied.messages) != 2 or tuple(m.role for m in supplied.messages) != (
                "system",
                "user",
            ):
                raise ValueError("上下文消息数量错误")
            payload = json.loads(supplied.messages[1].content)
            if not isinstance(payload, dict):
                raise ValueError("上下文必须是对象")
            projected_input = INPUT_VIEW_FIELD in payload or EVIDENCE_VIEW_FIELD in payload
            restore_root_payload(
                payload, run_id=str(sources.run_id), policy=sources.summary_input_policy
            )
            if EVIDENCE_VIEW_FIELD in payload:
                if not project_evidence:
                    raise ValueError("综合证据视图超出固定策略范围")
                frozen_evidence = sorted(
                    (item for task in tasks for item in task.evidence.snapshot.evidence),
                    key=lambda item: item.evidence_id,
                )
                restore_deployment_evidence(
                    payload, [item.model_dump(mode="json") for item in frozen_evidence]
                )
            if restore_reports_from_working_summaries(payload, summaries) or projected_input:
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
        except (KeyError, ValueError, TypeError):
            raise TaskFactConflict(
                "context_input_invalid", "无法解析或核对工作摘要上下文"
            ) from None
        validated = validate_context(normalized, sources, operation)
        assembled: dict[str, object] = {
            "incident": sources.request.model_dump(mode="json"),
            "evidence": [e.model_dump(mode="json") for e in validated.evidence],
            WORKING_SUMMARIES_FIELD: [s.model_dump(mode="json") for s in summaries],
            "task_context": {
                "investigation_run_id": str(sources.run_id),
                "tasks": [
                    {"task_id": str(t.task_id), **t.assignment.model_dump(mode="json")}
                    for t in tasks
                ],
                "completion_requirement": "综合工作摘要与完整证据，保留分歧和未确定判断",
            },
        }
        dynamic = sources.workflow_version == "v3"
        if dynamic and sources.round_number not in (1, 2, 3):
            raise TaskFactConflict("context_scope_mismatch", "动态综合上下文缺少受支持的业务轮次")
        follow_up = dynamic and sources.round_number == 2
        third_round = dynamic and sources.round_number == 3
        prompt = (
            THIRD_ROUND_OPEN_HYPOTHESIS_PROMPT
            if third_round
            else FOLLOW_UP_OPEN_HYPOTHESIS_PROMPT
            if follow_up
            else OPEN_HYPOTHESIS_PROMPT
            if dynamic
            else SUMMARY_PROMPT
        )
        prompt_version: (
            ProjectionPromptVersion
            | ReviewEvidencePromptVersion
            | Literal[
                "third-round-open-hypothesis-synthesis-v1",
                "follow-up-open-hypothesis-synthesis-v1",
                "open-hypothesis-synthesis-v1",
                "summary-context-v1",
                "synthesis-outcome-prompt-v1",
            ]
        ) = (
            THIRD_ROUND_OPEN_HYPOTHESIS_PROMPT_VERSION
            if third_round
            else FOLLOW_UP_OPEN_HYPOTHESIS_PROMPT_VERSION
            if follow_up
            else OPEN_HYPOTHESIS_PROMPT_VERSION
            if dynamic
            else SUMMARY_PROMPT_VERSION
        )
        role_version: Literal[
            "dynamic-third-round-synthesis-v1",
            "dynamic-follow-up-synthesis-v1",
            "dynamic-synthesis-v1",
            "fixed-roles-v1",
        ] = (
            "dynamic-third-round-synthesis-v1"
            if third_round
            else "dynamic-follow-up-synthesis-v1"
            if follow_up
            else "dynamic-synthesis-v1"
            if dynamic
            else "fixed-roles-v1"
        )
        if sources.summary_input_policy is not None:
            if not dynamic or sources.summary_input_policy != SUMMARY_INPUT_POLICY:
                raise TaskFactConflict(
                    "context_scope_mismatch", "根摘要投影仅支持固定的现场 v3 策略"
                )
            prompt_version = PROJECTION_PROMPTS[role_version]
        if sources.synthesis_outcome_policy == SYNTHESIS_OUTCOME_POLICY:
            prompt += (
                "仅在证据支持具体原因时提交 hypothesis。若缺测、仅有反证或冲突未解，"
                "改提交 abstention，记录同轮已知证据、反证、冲突和未解问题。"
                "补查建议仅供工程师核对。"
            )
        if supplied.structured_output_method == "json_mode":
            prompt += " 必须只输出符合下方 JSON Schema 的 JSON 对象。"
            assembled["output_json_schema"] = supplied.output_schema

        prompt, root = summary_payload(
            assembled, prompt, run_id=str(sources.run_id), policy=sources.summary_input_policy
        )
        if project_evidence:
            prompt_version = SYNTHESIS_EVIDENCE_PROMPT
            prompt, root = deployment_evidence_payload(prompt, root)
        if sources.synthesis_outcome_policy == SYNTHESIS_OUTCOME_POLICY:
            prompt_version = SYNTHESIS_OUTCOME_PROMPT
        model_input = ModelInput(
            messages=render_root_messages(prompt, root),
            output_schema=supplied.output_schema,
            tool_schema=supplied.tool_schema,
            structured_output_method=supplied.structured_output_method,
        )

        materials = working_summary_materials(validated.materials, summaries)
        # 仅对实际发送的完整输入做一次预算检查；必要材料超限时整体拒绝，不裁剪。
        allocation = allocate_input(policy, model_input, prompt_version=prompt_version)
        return ContextPacket(
            model_input=model_input,
            manifest=ContextManifest(
                version=SUMMARY_INPUT_POLICY
                if sources.summary_input_policy
                else "summary-context-v1",
                investigation_run_id=sources.run_id,
                task_id=None,
                role="synthesis",
                workflow_version=sources.workflow_version,
                role_version=role_version,
                prompt_version=prompt_version,
                evidence_policy_version=sources.evidence_policy_version,
                materials=materials,
                allocation=allocation,
            ),
        )
