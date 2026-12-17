"""按原始规范输入解释占用来源，不改变输入、估算器或预算策略。"""

import hashlib
import json
from typing import Literal

from pydantic import Field

from opsswarm.investigation.budget.contracts import CallOperation
from opsswarm.investigation.budget.model_contracts import ModelBudgetPolicy
from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.loop.contracts import AnyModelInput
from opsswarm.investigation.tasks.contracts import TaskModel

InputLayer = Literal[
    "system_messages",
    "current_messages",
    "assistant_history",
    "tool_history",
    "output_schema",
    "tool_schema",
    "envelope",
]
InputViolation = Literal[
    "model_input_too_large",
    "model_input_budget_exceeded",
    "model_window_exceeded",
    "model_budget_profile_mismatch",
]


class InputLayerUsage(TaskModel):
    layer: InputLayer
    input_bytes: int = Field(ge=0, strict=True)


class InputDiagnostics(TaskModel):
    version: Literal["input-diagnostics-v1"] = "input-diagnostics-v1"
    estimator_version: Literal["utf8-json-v1"] = "utf8-json-v1"
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    input_bytes: int = Field(ge=0, strict=True)
    layers: tuple[InputLayerUsage, ...]
    largest_layer: InputLayer
    fixed_estimate_tokens: Literal[256] = 256
    estimated_input_tokens: int = Field(ge=256, strict=True)
    input_token_capacity: int = Field(ge=0, strict=True)
    remaining_input_tokens: int
    output_token_limit: int
    safety_margin_tokens: int
    violations: tuple[InputViolation, ...]


class ModelInputBudgetExceeded(CallBudgetExceeded):
    """仅附带计数与散列，通用错误码和清洗后的说明保持不变。"""

    def __init__(self, diagnostics: InputDiagnostics) -> None:
        super().__init__(diagnostics.violations[0])
        self.diagnostics = diagnostics


class RootInputBudgetExceeded(ModelInputBudgetExceeded):
    """将现场根阶段的预留前拒绝关联到业务轮次。"""

    def __init__(
        self, diagnostics: InputDiagnostics, *, operation: CallOperation, round_number: int
    ) -> None:
        super().__init__(diagnostics)
        self.operation = operation
        self.round_number = round_number


def diagnose_input(policy: ModelBudgetPolicy, model_input: AnyModelInput) -> InputDiagnostics:
    """分层字节精确相加为原估算载荷；不把项目估算解释成真实 Token。"""

    def encode(value: object) -> bytes:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")

    supplied = model_input.model_dump(mode="json")
    payload = encode(supplied)
    counts: dict[InputLayer, int] = {
        "system_messages": 0,
        "current_messages": 0,
        "assistant_history": 0,
        "tool_history": 0,
        "output_schema": len(encode(supplied["output_schema"])),
        "tool_schema": len(encode(supplied["tool_schema"])),
    }
    roles: dict[str, InputLayer] = {
        "system": "system_messages",
        "user": "current_messages",
        "assistant": "assistant_history",
        "tool": "tool_history",
    }
    for message in supplied["messages"]:
        counts[roles[message["role"]]] += len(encode(message))
    # 键名、数组括号、逗号及版本等元信息只计一次，避免分层重复计算。
    counts["envelope"] = len(payload) - sum(counts.values())
    estimated = len(payload) + 256
    window_capacity = (
        policy.profile.context_window_tokens
        - policy.max_output_tokens_per_call
        - policy.safety_margin_tokens
    )
    capacity = min(policy.max_input_tokens_per_call, window_capacity, 262144 + 256)
    violations: list[InputViolation] = []
    if len(payload) > 262144:
        violations.append("model_input_too_large")
    if estimated > policy.max_input_tokens_per_call:
        violations.append("model_input_budget_exceeded")
    if estimated > window_capacity:
        violations.append("model_window_exceeded")
    if model_input.structured_output_method != policy.profile.structured_output_method:
        violations.append("model_budget_profile_mismatch")
    return InputDiagnostics(
        input_sha256=hashlib.sha256(payload).hexdigest(),
        input_bytes=len(payload),
        layers=tuple(
            InputLayerUsage(layer=key, input_bytes=value) for key, value in counts.items()
        ),
        largest_layer=max(counts, key=lambda key: counts[key]),
        estimated_input_tokens=estimated,
        input_token_capacity=capacity,
        remaining_input_tokens=capacity - estimated,
        output_token_limit=policy.max_output_tokens_per_call,
        safety_margin_tokens=policy.safety_margin_tokens,
        violations=tuple(violations),
    )
