"""有限重试的归一化信号与纯准入规则，不管理次数或调用外部系统。"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from enum import StrEnum


class FailureCategory(StrEnum):
    TRANSIENT = "transient"
    BUDGET = "budget"
    INVALID = "invalid"
    OWNERSHIP = "ownership"
    CONTROL = "control"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class FailureDecision:
    category: FailureCategory
    error_code: str
    retry_after: tuple[timedelta | datetime, ...] = ()

    @property
    def retryable(self) -> bool:
        return self.category is FailureCategory.TRANSIENT

    @property
    def propagate(self) -> bool:
        return self.category in (FailureCategory.CONTROL, FailureCategory.OWNERSHIP)


def transient_http_status(status: int | None) -> bool:
    """只准入明确的超时、限流及暂态服务错误，不把所有 5xx 当作可恢复。"""

    return type(status) is int and status in (408, 429, 500, 502, 503, 504)


def _parse_retry_after(value: str | None) -> timedelta | datetime | None:
    if not value:
        return None
    value = value.strip()
    if value.isascii() and value.isdecimal():
        digits = value.lstrip("0")
        # 保留超出任意 Worker 配置的等待语义，同时避免转换不受限的大整数。
        return timedelta(seconds=int(digits or "0")) if len(digits) <= 4 else timedelta.max
    if len(value) > 128:
        return None
    try:
        date = parsedate_to_datetime(value)
        return date.astimezone(UTC) if date.tzinfo is not None else date.replace(tzinfo=UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def http_failure(status: int | None, retry_after: str | None) -> FailureDecision:
    retryable = transient_http_status(status)
    hint = _parse_retry_after(retry_after) if retryable else None
    return FailureDecision(
        FailureCategory.TRANSIENT if retryable else FailureCategory.INVALID,
        f"upstream_http_{status}" if type(status) is int else "upstream_http_invalid",
        (hint,) if hint is not None else (),
    )


def choose_retry_delay(
    base: timedelta,
    limit: timedelta,
    *,
    attempt_count: int,
    jitter: float,
    observed_at: datetime,
    hints: tuple[timedelta | datetime, ...],
) -> timedelta | None:
    # 指数退避的顶部 20% 用于抖动，供应商提示是不可提前的下界。
    backoff = timedelta(
        seconds=min(base.total_seconds() * 2 ** max(attempt_count - 1, 0), limit.total_seconds())
    )
    minimum = max(
        (hint - observed_at if isinstance(hint, datetime) else hint for hint in hints),
        default=timedelta(0),
    )
    delay = max(backoff * (0.8 + 0.2 * jitter), minimum)
    return delay if delay <= limit else None


def transient_source_failure(error_code: str, http_status: int | None) -> bool:
    prefixes = ("loki", "prometheus")
    supported = {
        f"{prefix}_{suffix}"
        for prefix in prefixes
        for suffix in ("query_timeout", "query_unavailable", "unexpected_status")
    }
    if error_code not in supported:
        return False
    if http_status is not None:
        return transient_http_status(http_status)
    return not error_code.endswith("unexpected_status")


def transient_mcp_tool_failure(code: str, retryable: bool) -> bool:
    return code == "telemetry_source_unavailable" and retryable is True
