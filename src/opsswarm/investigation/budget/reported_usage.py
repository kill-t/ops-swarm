"""仅从 OpenAI 兼容聊天响应的原始用量读取细分。"""

from pydantic import Field, ValidationError

from opsswarm.investigation.budget.model_contracts import ReportedModelUsage
from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.tasks.contracts import TaskModel


class ReportedUsageDetails(TaskModel):
    cache_read_input_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    cache_miss_input_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    cache_write_input_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)
    reasoning_output_tokens: int | None = Field(default=None, ge=0, le=1_000_000_000, strict=True)


class CapturedModelUsage(ReportedModelUsage):
    # 细分单独入库，业务账本与已持久的来源散列仍序列化为原三字段。
    details: ReportedUsageDetails = Field(exclude=True)


class CallUsageDiagnostics(TaskModel):
    usage: ReportedModelUsage | None
    details: ReportedUsageDetails | None
    estimated_input_tokens: int | None
    reported_input_minus_estimate: int | None


def _counter(value: object, ceiling: int) -> int | None:
    return value if type(value) is int and 0 <= value <= ceiling else None


def parse_reported_usage(raw: object) -> ReportedModelUsage | None:
    if not isinstance(raw, dict):
        return None
    tokens = (raw.get("prompt_tokens"), raw.get("completion_tokens"), raw.get("total_tokens"))
    if None in tokens:
        return None
    totals = ReportedModelUsage.model_validate(
        {"input_tokens": tokens[0], "output_tokens": tokens[1], "total_tokens": tokens[2]}
    )
    inputs = raw.get("prompt_tokens_details")
    inputs = inputs if isinstance(inputs, dict) else {}
    outputs = raw.get("completion_tokens_details")
    outputs = outputs if isinstance(outputs, dict) else {}
    hits = [
        _counter(value, totals.input_tokens)
        for value in (inputs.get("cached_tokens"), raw.get("prompt_cache_hit_tokens"))
        if value is not None
    ]
    read = hits[0] if hits and all(value == hits[0] for value in hits) else None
    miss = _counter(raw.get("prompt_cache_miss_tokens"), totals.input_tokens)
    if read is not None and miss is not None and read + miss != totals.input_tokens:
        read = miss = None
    details = ReportedUsageDetails(
        cache_read_input_tokens=read,
        cache_miss_input_tokens=miss,
        cache_write_input_tokens=_counter(inputs.get("cache_write_tokens"), totals.input_tokens),
        reasoning_output_tokens=_counter(outputs.get("reasoning_tokens"), totals.output_tokens),
    )
    if all(value is None for value in details.model_dump().values()):
        return totals
    return CapturedModelUsage(**totals.model_dump(), details=details)


def parse_budgeted_usage(raw: object) -> ReportedModelUsage | None:
    try:
        return parse_reported_usage(raw)
    except ValidationError:
        raise CallBudgetExceeded("model_usage_invalid") from None
