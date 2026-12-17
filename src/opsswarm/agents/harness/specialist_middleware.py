"""在 LangChain 每次真实模型和业务工具调用两侧接入预算与审计。"""

import json
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.messages import ToolMessage as LangChainToolMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

from opsswarm.agents.memory.evidence_duplicates import (
    HISTORY_INPUT_VERSIONS,
    EvidenceHistoryScope,
    project_history,
)
from opsswarm.agents.memory.evidence_pages import project_page_history
from opsswarm.investigation.budget.contracts import CallOperation
from opsswarm.investigation.budget.model_assembly import capture_model_assembly
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy, ReportedModelUsage
from opsswarm.investigation.budget.runtime import BudgetedCallRunner
from opsswarm.investigation.context.contracts import ContextPacket
from opsswarm.investigation.context.evidence_pages import PAGE_INPUT_VERSION
from opsswarm.investigation.loop.contracts import (
    AssistantMessage,
    EvidenceToolRequest,
    LoopModelInput,
    LoopModelResult,
    LoopToolResult,
    PagedReadEvidenceArguments,
    ReadEvidenceArguments,
    RunbookToolRequest,
    ToolMessage,
    ToolRequest,
)
from opsswarm.investigation.loop.correction import (
    MALFORMED_SPECIALIST_REPORT,
    PARALLEL_EVIDENCE_READS,
    CorrectionReason,
    SpecialistCorrectionRequested,
    correction_hint,
)
from opsswarm.investigation.loop.messages import (
    SPECIALIST_REPORT_TOOL_NAME,
    from_langchain,
    model_result,
    reported_usage,
    to_langchain,
    validate_history,
)
from opsswarm.investigation.loop.policy import conflict, require_result_size, validate_model_result
from opsswarm.investigation.loop.prompts import PAGE_PROMPT, PROMPT
from opsswarm.investigation.loop.service import EvidenceLoopService
from opsswarm.investigation.runbooks.contracts import ReadRunbookArguments


class UsageCapture(AsyncCallbackHandler):
    """解析失败发生在框架返回前，因此先从模型回调保留供应商用量。"""

    def __init__(self) -> None:
        self.raw: AIMessage | None = None

    async def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        del kwargs
        if len(response.generations) == 1 and len(response.generations[0]) == 1:
            generation = response.generations[0][0]
            if isinstance(generation, ChatGeneration) and isinstance(generation.message, AIMessage):
                self.raw = generation.message


class EvidenceLoopMiddleware(AgentMiddleware):
    def __init__(
        self,
        *,
        runner: BudgetedCallRunner,
        service: EvidenceLoopService,
        policy: ModelBudgetPolicy,
        role: str,
        capture: UsageCapture,
    ) -> None:
        self.runner, self.service, self.policy = runner, service, policy
        self.role, self.capture = role, capture
        self.index = 0
        self.source_call_id: UUID | None = None
        self.assembly_order: tuple[str, ...] = ()
        task_id, attempt_id = runner.current_task_id, runner.current_attempt_id
        if task_id is None or attempt_id is None:
            raise conflict("专业循环缺少运行层注入的任务尝试")
        self.task_id, self.attempt_id = task_id, attempt_id

    async def prepare_model_call(self) -> tuple[CallOperation, ContextPacket]:
        """按当前尝试和调用序号重建输入，额度不足时停止准备。"""

        await self.runner.check()
        operation = CallOperation(f"analyze_{self.role}")
        packet = await self.service.prepare(
            self.task_id, self.attempt_id, operation, self.index, self.policy
        )
        return operation, packet

    async def awrap_model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
    ) -> ModelResponse[Any]:
        try:
            return await self._model_call(request, handler, correction=None)
        except SpecialistCorrectionRequested as error:
            # 失败请求已经结算。下一槽位重建同一历史，框架没有接收到违规回复。
            self.index += 1
            return await self._model_call(request, handler, correction=error.reason)

    async def _model_call(
        self,
        request: ModelRequest[Any],
        handler: Callable[[ModelRequest[Any]], Awaitable[ModelResponse[Any]]],
        *,
        correction: CorrectionReason | None,
    ) -> ModelResponse[Any]:
        operation, packet = await self.prepare_model_call()
        inputs = packet.model_input
        assert isinstance(inputs, LoopModelInput)
        actual = from_langchain(
            [
                *([request.system_message] if request.system_message is not None else []),
                *request.messages,
            ]
        )
        validate_history(actual)
        history = tuple(m for m in actual if isinstance(m, (AssistantMessage, ToolMessage)))
        expected_actual = actual
        normalized_input = inputs.version in (*HISTORY_INPUT_VERSIONS, PAGE_INPUT_VERSION)
        use_page_tool = "read_evidence_page" in packet.manifest.tool_names
        if normalized_input:
            if actual[0].content != (PAGE_PROMPT if use_page_tool else PROMPT):
                raise conflict("框架原始系统指令与固定专业提示不一致")
            reference = next(m for m in packet.manifest.materials if m.kind == "task_evidence")
            scope: EvidenceHistoryScope = dict(
                run_id=packet.manifest.investigation_run_id,
                task_id=self.task_id,
                snapshot_sha256=reference.content_sha256,
                evidence_ids=reference.evidence_ids,
            )
            projection = (
                project_page_history(history, **scope)
                if use_page_tool
                else project_history(
                    history,
                    policy="evidence-history-dedup-v2"
                    if inputs.version == PAGE_INPUT_VERSION
                    else packet.manifest.version,
                    guard_preview_gain=packet.manifest.preview_gain_policy is not None,
                    **scope,
                )
            )
            prompt = projection.prompt
            if packet.manifest.repeat_read_notice is not None:
                prompt += packet.manifest.repeat_read_notice.render()
            if (
                projection.trimming != packet.manifest.trimming
                or prompt + correction_hint(correction) != inputs.messages[0].content
            ):
                raise conflict("框架历史与持久裁剪清单不一致")
            expected_actual = (inputs.messages[0], actual[1], *projection.messages)
        if expected_actual != inputs.messages:
            raise conflict("框架输入与持久交互重新组装的输入不一致")
        result: LoopModelResult | None = None
        usage: ReportedModelUsage | None = None
        self.capture.raw = None
        model_settings = {
            "max_completion_tokens": self.policy.max_output_tokens_per_call,
            "parallel_tool_calls": False,
        }

        async def invoke() -> ModelResponse[Any]:
            nonlocal result, usage
            overrides: dict[str, Any] = {"model_settings": model_settings}
            if normalized_input:
                # 新策略固定规范视图；旧运行保留原请求透传，避免改变历史 SDK 属性。
                overrides.update(
                    system_message=SystemMessage(content=inputs.messages[0].content),
                    messages=list(to_langchain(inputs.messages))[1:],
                )
            try:
                response = await handler(request.override(**overrides))
            finally:
                if self.capture.raw is not None:
                    usage = reported_usage(self.capture.raw)
            if (
                correction is None
                and _multiple_catalog_reads(response, packet, paged=use_page_tool)
                and await self.service.can_correct(self.task_id, PARALLEL_EVIDENCE_READS)
            ):
                raise SpecialistCorrectionRequested(PARALLEL_EVIDENCE_READS)
            if (
                correction is None
                and _malformed_report(self.capture.raw)
                and await self.service.can_correct(self.task_id, MALFORMED_SPECIALIST_REPORT)
            ):
                raise SpecialistCorrectionRequested(MALFORMED_SPECIALIST_REPORT)
            normalized = model_result(response.result)
            validate_model_result(
                normalized,
                self.role,
                history,
                allow_runbook="read_runbook" in packet.manifest.tool_names,
                allow_paging=inputs.version == PAGE_INPUT_VERSION,
                correction=correction,
            )
            require_result_size(normalized)
            result = normalized
            return response

        response = await self.runner.execute(
            operation,
            invoke,
            model_input=inputs,
            model_assembly=capture_model_assembly(
                request.model,
                inputs,
                max_completion_tokens=self.policy.max_output_tokens_per_call,
                prompt_version=packet.manifest.prompt_version,
                context_version=packet.manifest.version,
                bound_tool_schema=inputs.tool_schema,
                parallel_tool_calls=False,
                middleware=self.assembly_order,
            ),
            context_manifest=packet.manifest,
            prompt_version=packet.manifest.prompt_version,
            invocation_index=self.index,
            usage_reader=lambda: usage,
            result_reader=lambda: result,
            reservation_observer=self._remember_call,
        )
        self.index += 1
        return response

    def _remember_call(self, call_id: UUID) -> None:
        self.source_call_id = call_id

    async def read_evidence(self, evidence_id: str, snapshot_sha256: str) -> str:
        if self.source_call_id is None:
            raise conflict("证据读取缺少已保存的模型来源")
        return await self.service.read(
            self.source_call_id,
            self.task_id,
            ReadEvidenceArguments(
                evidence_id=evidence_id,
                snapshot_sha256=snapshot_sha256,
            ),
        )

    async def read_runbook(self, runbook_id: str, version: str, content_sha256: str) -> str:
        if self.source_call_id is None:
            raise conflict("手册读取缺少已保存的模型来源")
        return await self.service.read_runbook(
            self.source_call_id,
            self.task_id,
            self.attempt_id,
            ReadRunbookArguments(
                runbook_id=runbook_id,
                version=version,
                content_sha256=content_sha256,
            ),
        )

    async def read_evidence_page(
        self, evidence_id: str, snapshot_sha256: str, offset: int = 0
    ) -> str:
        if self.source_call_id is None:
            raise conflict("证据分页缺少已保存的模型来源")
        return await self.service.read_page(
            self.source_call_id,
            self.task_id,
            PagedReadEvidenceArguments(
                evidence_id=evidence_id,
                snapshot_sha256=snapshot_sha256,
                offset=offset,
            ),
        )

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[LangChainToolMessage | Command[Any]]],
    ) -> LangChainToolMessage:
        tool_name = request.tool_call["name"]
        if (
            request.tool is None
            or tool_name not in ("read_evidence", "read_evidence_page", "read_runbook")
            or request.tool_call["id"] is None
            or self.source_call_id is None
        ):
            raise conflict("未授权的业务工具")
        tool_request: ToolRequest
        if tool_name in ("read_evidence", "read_evidence_page"):
            arguments = (
                PagedReadEvidenceArguments.model_validate(request.tool_call["args"])
                if tool_name == "read_evidence_page"
                else ReadEvidenceArguments.model_validate(request.tool_call["args"])
            )
            tool_request = EvidenceToolRequest(
                source_call_id=self.source_call_id,
                tool_call_id=request.tool_call["id"],
                arguments=arguments,
            )
            operation = CallOperation(f"read_{self.role}_evidence")
        else:
            runbook_arguments = ReadRunbookArguments.model_validate(request.tool_call["args"])
            tool_request = RunbookToolRequest(
                source_call_id=self.source_call_id,
                tool_call_id=request.tool_call["id"],
                arguments=runbook_arguments,
            )
            operation = CallOperation(f"read_{self.role}_runbook")
        result: LoopToolResult | None = None

        async def invoke() -> LangChainToolMessage:
            nonlocal result
            response = await handler(request)
            if not isinstance(response, LangChainToolMessage) or response.status != "success":
                raise conflict("证据工具失败，停止当前尝试")
            normalized = from_langchain([response])[0]
            if not isinstance(normalized, ToolMessage):
                raise conflict("证据读取没有返回工具消息")
            validated = LoopToolResult(message=normalized)
            require_result_size(validated)
            result = validated
            return response

        return await self.runner.execute(
            operation,
            invoke,
            invocation_index=self.index - 1,
            tool_request=tool_request,
            result_reader=lambda: result,
        )


def _malformed_report(raw: AIMessage | None) -> bool:
    if (
        raw is None
        or raw.response_metadata.get("finish_reason") != "tool_calls"
        or raw.tool_calls
        or len(raw.invalid_tool_calls) != 1
    ):
        return False
    (call,) = raw.invalid_tool_calls
    arguments = call["args"]
    if (
        call["name"] != SPECIALIST_REPORT_TOOL_NAME
        or not call["id"]
        or not isinstance(arguments, str)
        or not 0 < len(arguments) <= 32768
    ):
        return False
    try:
        # 对照 SDK 已使用的宽松字符串解析，只识别仍然无法解析的 JSON。
        json.loads(arguments, strict=False)
    except json.JSONDecodeError:
        return True
    return False


def _multiple_catalog_reads(
    response: ModelResponse[Any], packet: ContextPacket, *, paged: bool
) -> bool:
    if len(response.result) != 1 or not isinstance(raw := response.result[0], AIMessage):
        return False
    if raw.invalid_tool_calls or len(raw.tool_calls) < 2:
        return False
    name = "read_evidence_page" if paged else "read_evidence"
    argument_type = PagedReadEvidenceArguments if paged else ReadEvidenceArguments
    reference = next(item for item in packet.manifest.materials if item.kind == "task_evidence")
    for call in raw.tool_calls:
        if call["name"] != name or not call["id"]:
            return False
        try:
            args = argument_type.model_validate(call["args"])
        except ValueError:
            return False
        if (
            args.evidence_id not in reference.evidence_ids
            or args.snapshot_sha256 != reference.content_sha256
        ):
            return False
    return True
