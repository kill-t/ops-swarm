"""执行一次冻结的审查结构化调用，保留供应商真实报告用量。"""

import warnings

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from opsswarm.investigation.budget.model_contracts import (
    ModelBudgetPolicy,
    ModelInput,
    ReportedModelUsage,
)
from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.budget.reported_usage import parse_budgeted_usage
from opsswarm.investigation.reinvestigation_review.output import ReflowReviewModelResult
from opsswarm.investigation.review.contracts import HypothesisReviewProposal


class ReflowReviewModel:
    def __init__(self, model: BaseChatModel, policy: ModelBudgetPolicy) -> None:
        self._model, self._policy = model, policy
        self.usage: ReportedModelUsage | None = None

    async def invoke(self, model_input: ModelInput) -> ReflowReviewModelResult:
        self.usage = None
        if (
            self._policy.profile.structured_output_method != "function_calling"
            or model_input.structured_output_method != "function_calling"
        ):
            raise CallBudgetExceeded("model_budget_profile_mismatch")
        if (
            model_input.output_schema != HypothesisReviewProposal.model_json_schema()
            or model_input.tool_schema != convert_to_openai_tool(HypothesisReviewProposal)
        ):
            raise CallBudgetExceeded("model_input_schema_mismatch")
        messages = [
            SystemMessage(content=message.content)
            if message.role == "system"
            else HumanMessage(content=message.content)
            for message in model_input.messages
        ]
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("error", message=r"(?s).*Overriding to method=.*")
                structured = self._model.with_structured_output(
                    model_input.tool_schema,
                    method="function_calling",
                    include_raw=True,
                    max_completion_tokens=self._policy.max_output_tokens_per_call,
                )
        except UserWarning:
            raise CallBudgetExceeded("model_budget_profile_mismatch") from None
        response = await structured.ainvoke(messages)
        if not isinstance(response, dict):
            raise ValueError("模型没有返回包含原始消息的结构化结果")
        raw = response.get("raw")
        self.usage = parse_budgeted_usage(
            raw.response_metadata.get("token_usage") if isinstance(raw, AIMessage) else None
        )
        if response.get("parsing_error") is not None:
            raise ValueError("模型结构化输出解析失败")
        return ReflowReviewModelResult(
            proposal=HypothesisReviewProposal.model_validate(response.get("parsed"))
        )
