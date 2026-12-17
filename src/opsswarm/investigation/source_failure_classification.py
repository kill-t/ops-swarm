"""来源与传输异常归一化，供只读 MCP 服务复用，不加载模型及工作流框架。"""

import asyncio
import re
import ssl
from collections.abc import Callable
from datetime import datetime, timedelta

import httpcore2
import httpx2
from mcp.shared.exceptions import MCPError
from mcp.types import CONNECTION_CLOSED, REQUEST_TIMEOUT

from opsswarm.investigation.errors import InvestigationDataSourceFailure
from opsswarm.investigation.retry_policy import (
    FailureCategory as Category,
)
from opsswarm.investigation.retry_policy import (
    FailureDecision,
    http_failure,
    transient_source_failure,
)

CauseClassifier = Callable[[BaseException], FailureDecision]
ApplicationClassifier = Callable[[BaseException, CauseClassifier], FailureDecision | None]


def safe_error_code(value: str, fallback: str) -> str:
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,99}", value)
        else fallback
    )


def classify_source_failure(error: BaseException) -> FailureDecision:
    return classify_failure_tree(error)


def classify_failure_tree(
    error: BaseException, application: ApplicationClassifier | None = None
) -> FailureDecision:
    return _classify(error, frozenset(), 0, application)


def _transport_cause(error: BaseException) -> BaseException | None:
    cause = error.__cause__
    if (
        cause is None
        and isinstance(error, (httpcore2.NetworkError, httpcore2.TimeoutException))
        and len(error.args) == 1
        and isinstance(error.args[0], BaseException)
    ):
        # 连接池可能用 from None 清除 cause，底层映射仍在单一参数中保留原异常对象。
        return error.args[0]
    return cause


def classify_transport_error(
    error: BaseException, classify_cause: CauseClassifier, *, timeout: bool
) -> FailureDecision:
    original = _transport_cause(error)
    retry_after: tuple[timedelta | datetime, ...] = ()
    # wait_for 用内部取消实现超时；已转换的超时不能再当成调用方主动取消。
    if original is not None and not (timeout and isinstance(original, asyncio.CancelledError)):
        decision = classify_cause(original)
        if not decision.retryable:
            return decision
        retry_after = decision.retry_after
    return FailureDecision(
        Category.TRANSIENT,
        "operation_timeout" if timeout else "upstream_connection_failed",
        retry_after,
    )


def _classify(
    error: BaseException,
    seen: frozenset[int],
    depth: int,
    application: ApplicationClassifier | None,
) -> FailureDecision:
    if isinstance(error, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
        return FailureDecision(Category.CONTROL, "investigation_control_signal")
    if id(error) in seen or depth >= 32:
        return FailureDecision(Category.UNKNOWN, "exception_chain_unrecognized")
    seen = seen | {id(error)}

    def recurse(cause: BaseException) -> FailureDecision:
        return _classify(cause, seen, depth + 1, application)

    if application is not None:
        decision = application(error, recurse)
        if decision is not None:
            return decision
    if isinstance(error, BaseExceptionGroup):
        decisions = [recurse(child) for child in error.exceptions]
        for decision in decisions:
            if decision.propagate:
                return decision
        for decision in decisions:
            if not decision.retryable:
                return decision
        return FailureDecision(
            Category.TRANSIENT,
            "transient_failure_group",
            tuple(hint for decision in decisions for hint in decision.retry_after),
        )
    if isinstance(error, InvestigationDataSourceFailure):
        code = safe_error_code(error.error_code, "data_source_failure")
        if error.http_status is not None:
            retryable = transient_source_failure(error.error_code, error.http_status)
        elif error.error_code == "telemetry_mcp_tool_error":
            retryable = error.retryable is True
        elif error.error_code in ("telemetry_mcp_unavailable", "telemetry_mcp_timeout"):
            if error.__cause__ is not None:
                return recurse(error.__cause__)
            retryable = error.error_code == "telemetry_mcp_timeout"
        else:
            retryable = transient_source_failure(error.error_code, None)
        if retryable and error.__cause__ is not None:
            cause = recurse(error.__cause__)
            if not cause.retryable:
                return cause
            return FailureDecision(Category.TRANSIENT, code, cause.retry_after)
        return FailureDecision(Category.TRANSIENT if retryable else Category.INVALID, code)
    if isinstance(error, MCPError):
        if error.code in (REQUEST_TIMEOUT, CONNECTION_CLOSED):
            return classify_transport_error(error, recurse, timeout=error.code == REQUEST_TIMEOUT)
        return FailureDecision(Category.INVALID, "telemetry_mcp_rpc_error")
    if isinstance(error, httpx2.HTTPStatusError):
        return http_failure(error.response.status_code, error.response.headers.get("Retry-After"))
    if isinstance(error, ssl.SSLCertVerificationError):
        return FailureDecision(Category.INVALID, "tls_verification_failed")
    if type(error) is OSError and error.__cause__ is not None:
        # AnyIO 用通用 OSError 汇总拨号结果；只看显式原因，不放宽权限和 TLS 子类。
        return recurse(error.__cause__)
    if isinstance(error, (TimeoutError, httpcore2.TimeoutException, httpx2.TimeoutException)):
        return classify_transport_error(error, recurse, timeout=True)
    if isinstance(error, (httpcore2.NetworkError, httpx2.NetworkError, ConnectionError)):
        return classify_transport_error(error, recurse, timeout=False)
    if isinstance(
        error, (ValueError, TypeError, AssertionError, LookupError, httpx2.ProtocolError)
    ):
        return FailureDecision(Category.INVALID, "investigation_contract_invalid")
    if isinstance(error, PermissionError):
        return FailureDecision(Category.INVALID, "investigation_contract_invalid")
    return FailureDecision(Category.UNKNOWN, "unclassified_failure")
