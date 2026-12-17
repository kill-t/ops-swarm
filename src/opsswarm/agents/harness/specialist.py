"""装配专业 Agent 调用及结构化报告，外层持久任务负责恢复。"""

import json
from collections.abc import Sequence

from langchain.agents import create_agent
from langchain.agents.middleware.types import InputAgentState
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models.chat_models import BaseChatModel

from opsswarm.agents.harness.specialist_middleware import EvidenceLoopMiddleware, UsageCapture
from opsswarm.agents.tools.specialist import evidence_page_tool, evidence_tool, runbook_tool
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.budget.runtime import BudgetedCallRunner
from opsswarm.investigation.loop.contracts import LoopModelInput
from opsswarm.investigation.loop.messages import to_langchain
from opsswarm.investigation.loop.policy import conflict
from opsswarm.investigation.loop.service import EvidenceLoopService
from opsswarm.investigation.models import (
    EvidenceKind,
    EvidenceObservation,
    InvestigationRequest,
    SpecialistReport,
)


class EvidenceLoopAnalyst:
    def __init__(
        self,
        model: BaseChatModel,
        *,
        policy: ModelBudgetPolicy,
        runner: BudgetedCallRunner,
        service: EvidenceLoopService,
    ) -> None:
        self._model, self._policy, self._runner, self._service = model, policy, runner, service

    async def analyze(
        self,
        *,
        specialist: EvidenceKind,
        request: InvestigationRequest,
        evidence: Sequence[EvidenceObservation],
    ) -> SpecialistReport:
        capture = UsageCapture()
        middleware = EvidenceLoopMiddleware(
            runner=self._runner,
            service=self._service,
            policy=self._policy,
            role=specialist.value,
            capture=capture,
        )
        _, packet = await middleware.prepare_model_call()
        inputs = packet.model_input
        assert isinstance(inputs, LoopModelInput)
        payload = json.loads(inputs.messages[1].content)
        if (
            payload["incident"] != request.model_dump(mode="json")
            or {e.evidence_id for e in evidence}
            != {e["evidence_id"] for e in payload["evidence_catalog"]["entries"]}
            or any(e.kind != specialist for e in evidence)
        ):
            raise conflict("图输入与专业持久目录不一致")
        tools = [
            evidence_page_tool(middleware.read_evidence_page)
            if "read_evidence_page" in packet.manifest.tool_names
            else evidence_tool(middleware.read_evidence)
        ]
        if "read_runbook" in packet.manifest.tool_names:
            tools.append(runbook_tool(middleware.read_runbook))
        middlewares = [middleware]
        middleware.assembly_order = tuple(type(item).__name__ for item in middlewares)
        graph = create_agent(
            model=self._model,
            tools=tools,
            response_format=ToolStrategy(SpecialistReport, handle_errors=False),
            middleware=middlewares,
            # 内部循环不接入外层 checkpoint；技术重试使用新的任务尝试。
            checkpointer=False,
        )
        initial: InputAgentState = {"messages": list(to_langchain(inputs.messages))}
        result = await graph.ainvoke(
            initial,
            config={"callbacks": [capture], "recursion_limit": 32},
        )
        return SpecialistReport.model_validate(result["structured_response"])
