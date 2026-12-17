"""从成功审查的不可变清单读回试点所需的完整摘要。"""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.agents.memory.review_summary_facts import SUMMARY_FACTS_FIELD, restore_review_facts
from opsswarm.agents.memory.summary_projection import summary_payload
from opsswarm.investigation.budget.model_contracts import ModelInput
from opsswarm.investigation.context.contracts import ContextManifest
from opsswarm.investigation.context.review_policy import REVIEW_SUMMARY_FACTS
from opsswarm.investigation.context.summary_policy import SUMMARY_INPUT_POLICY
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.working_summary.contracts import WorkingSummaryRecord


async def load_review_facts_summaries(
    session: AsyncSession, round_id: UUID, model_input: ModelInput, manifest: ContextManifest
) -> tuple[WorkingSummaryRecord, ...] | None:
    """仅试点投影需要补全，调用方已验证成功审查及实际请求。"""
    if manifest.prompt_version != REVIEW_SUMMARY_FACTS:
        return None
    body = json.loads(model_input.messages[1].content)
    if SUMMARY_FACTS_FIELD not in body:
        return None
    result = await session.scalar(
        text("SELECT resolve_review_facts_summaries(:run, :round, CAST(:manifest AS jsonb))"),
        {
            "run": manifest.investigation_run_id,
            "round": round_id,
            "manifest": manifest.model_dump_json(),
        },
    )
    try:
        if not isinstance(result, list) or not 1 <= len(result) <= 3:
            raise ValueError("缺少试点摘要来源")
        summaries = tuple(WorkingSummaryRecord.model_validate(item) for item in result)
    except ValueError as error:
        raise TaskFactConflict(
            "review_facts_source_mismatch", "试点视图无法按原清单还原"
        ) from error
    return summaries


def restore_saved_review_material(
    body: dict[str, Any], summaries: tuple[WorkingSummaryRecord, ...] | None
) -> dict[str, Any]:
    if SUMMARY_FACTS_FIELD not in body and summaries is None:
        return body
    if summaries is None:
        raise ValueError("缺少完成审查的持久摘要")
    restored = restore_review_facts(
        body,
        [summary.model_dump(mode="json") for summary in summaries],
        version=REVIEW_SUMMARY_FACTS,
    )
    # 继续使用原有无损编码与收益门槛，避免把节约的输入转移到后续阶段。
    _, material = summary_payload(
        restored, "", run_id=str(summaries[0].investigation_run_id), policy=SUMMARY_INPUT_POLICY
    )
    return material
