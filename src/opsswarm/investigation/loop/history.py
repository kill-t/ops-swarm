"""从已结算账本重建完整配对历史与固定手册目录。"""

import json
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.budget.tables import CallReservationRow
from opsswarm.investigation.loop.contracts import (
    AssistantMessage,
    LoopModelInput,
    LoopModelResult,
    LoopToolResult,
    ToolMessage,
)
from opsswarm.investigation.loop.correction import (
    MALFORMED_SPECIALIST_REPORT,
    CorrectionReason,
    allowed_correction,
)
from opsswarm.investigation.loop.policy import conflict
from opsswarm.investigation.loop.prompts import PREVIEW_GAIN_POLICY
from opsswarm.investigation.runbooks.contracts import RunbookCatalog


class SavedLoopHistory(NamedTuple):
    messages: tuple[AssistantMessage | ToolMessage, ...]
    correction: CorrectionReason | None
    guard_preview_gain: bool


async def saved_history(
    session: AsyncSession,
    run_id: UUID,
    attempt_id: UUID,
    invocation_index: int,
    *,
    correction_policy: str | None = None,
) -> SavedLoopHistory:
    rows = list(
        await session.scalars(
            select(CallReservationRow)
            .where(
                CallReservationRow.investigation_run_id == run_id,
                CallReservationRow.task_attempt_id == attempt_id,
            )
            .order_by(CallReservationRow.sequence)
        )
    )
    models = [r for r in rows if r.kind == "model" and r.invocation_index < invocation_index]
    if [r.invocation_index for r in models] != list(range(invocation_index)):
        raise conflict("模型调用槽位不连续")
    history: list[AssistantMessage | ToolMessage] = []
    rejected_index = None
    correction: CorrectionReason | None = None
    for model in models:
        matches = [
            r
            for r in rows
            if r.tool_request is not None and r.tool_request["source_call_id"] == str(model.id)
        ]
        reason = allowed_correction(correction_policy, model.error_code)
        if reason is not None:
            if (
                rejected_index is not None
                or model.status != "failed"
                or model.call_result is not None
                or matches
            ):
                raise conflict("纠正来源不能包含工具交互或重复纠正")
            rejected_index = model.invocation_index
            correction = reason
            continue
        if correction == MALFORMED_SPECIALIST_REPORT:
            raise conflict("报告纠正后不能继续调用")
        if model.status != "succeeded" or model.call_result is None:
            raise conflict("不能越过未成功保存的模型返回")
        result = LoopModelResult.model_validate(model.call_result)
        assistant = result.messages[0]
        if (
            len(result.messages) != 1
            or not isinstance(assistant, AssistantMessage)
            or len(assistant.tool_calls) != 1
            or assistant.tool_calls[0].name
            not in ("read_evidence", "read_evidence_page", "read_runbook")
        ):
            raise conflict("不能在已结束的报告之后继续调用")
        if len(matches) != 1 or matches[0].status != "succeeded":
            raise conflict("模型工具请求缺少唯一成功响应")
        tool = LoopToolResult.model_validate(matches[0].call_result)
        if (
            tool.message.tool_call_id != assistant.tool_calls[0].id
            or tool.message.name != assistant.tool_calls[0].name
        ):
            raise conflict("模型请求与工具响应不配对")
        history.extend((assistant, tool.message))
    current = next(
        (row for row in rows if row.kind == "model" and row.invocation_index == invocation_index),
        None,
    )
    # 已经预留的同槽调用要重建原视图，新槽才采用完整请求收益守卫。
    guard_preview_gain = (
        current is None
        or (current.context_manifest or {}).get("preview_gain_policy") == PREVIEW_GAIN_POLICY
    )
    return SavedLoopHistory(
        tuple(history),
        correction if rejected_index == invocation_index - 1 else None,
        guard_preview_gain,
    )


async def saved_runbook_catalog(
    session: AsyncSession, run_id: UUID, task_id: UUID
) -> RunbookCatalog | None:
    """同一任务的后续调用与技术重试复用首次目录。"""

    rows = list(
        await session.scalars(
            select(CallReservationRow)
            .where(
                CallReservationRow.investigation_run_id == run_id,
                CallReservationRow.task_id == task_id,
                CallReservationRow.kind == "model",
            )
            .order_by(CallReservationRow.sequence)
        )
    )
    if not rows:
        return None
    catalogs: list[RunbookCatalog] = []
    try:
        for row in rows:
            model_input = LoopModelInput.model_validate(row.model_input)
            if model_input.version != "runbook-loop-input-v1":
                raise ValueError
            payload = json.loads(model_input.messages[1].content)
            catalogs.append(RunbookCatalog.model_validate(payload["runbook_catalog"]))
    except (KeyError, TypeError, ValueError):
        raise conflict("已保存的调查手册目录无法校验") from None
    if any(item != catalogs[0] for item in catalogs[1:]):
        raise conflict("同一专业任务的调查手册目录发生漂移")
    return catalogs[0]
