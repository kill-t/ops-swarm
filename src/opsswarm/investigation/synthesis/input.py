"""从同轮专业结果组装动态综合的原始模型输入。"""

import json
from collections.abc import Sequence

from langchain_core.utils.function_calling import convert_to_openai_tool

from opsswarm.investigation.budget.model_contracts import ModelInput, TextModelMessage
from opsswarm.investigation.context.prompts import (
    FOLLOW_UP_OPEN_HYPOTHESIS_PROMPT,
    OPEN_HYPOTHESIS_PROMPT,
    THIRD_ROUND_OPEN_HYPOTHESIS_PROMPT,
)
from opsswarm.investigation.models import InvestigationRequest
from opsswarm.investigation.synthesis.abstention import SynthesisDecision
from opsswarm.investigation.synthesis.contracts import OpenHypothesisProposal
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.results import SpecialistTaskResult


def build_synthesis_input(
    request: InvestigationRequest,
    specialist_results: Sequence[SpecialistTaskResult],
    *,
    round_number: int,
    allow_abstention: bool = False,
) -> ModelInput:
    evidence = sorted(
        (item for result in specialist_results for item in result.evidence),
        key=lambda item: item.evidence_id,
    )
    reports = sorted(
        (result.report for result in specialist_results),
        key=lambda item: item.specialist.value,
    )
    payload = {
        "incident": request.model_dump(mode="json"),
        "evidence": [item.model_dump(mode="json") for item in evidence],
        "reports": [item.model_dump(mode="json") for item in reports],
    }
    prompt = {
        1: OPEN_HYPOTHESIS_PROMPT,
        2: FOLLOW_UP_OPEN_HYPOTHESIS_PROMPT,
        3: THIRD_ROUND_OPEN_HYPOTHESIS_PROMPT,
    }.get(round_number)
    if prompt is None:
        raise TaskFactConflict("dynamic_synthesis_scope_invalid", "动态综合缺少受支持的业务轮次")
    schema = SynthesisDecision if allow_abstention else OpenHypothesisProposal
    return ModelInput(
        messages=(
            TextModelMessage(role="system", content=prompt),
            TextModelMessage(
                role="user",
                content=json.dumps(
                    payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ),
            ),
        ),
        output_schema=schema.model_json_schema(),
        tool_schema=convert_to_openai_tool(schema),
        structured_output_method="function_calling",
    )
