"""调查应用异常适配，不在分类器内重试或改变持久状态。"""

import httpcore2
import httpx2
from langchain.agents.structured_output import StructuredOutputError
from langgraph.errors import GraphBubbleUp, GraphRecursionError
from openai import APIConnectionError, APIResponseValidationError, APIStatusError, APITimeoutError
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError

from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.errors import (
    InvestigationDataSourceFailure,
    InvestigationError,
    ReviewOutputRejected,
    WorkItemLeaseLost,
)
from opsswarm.investigation.live_window import UnsupportedLiveTaskSource
from opsswarm.investigation.query_execution import EvidenceQueryCapacityExceeded
from opsswarm.investigation.retry_policy import (
    FailureCategory as Category,
)
from opsswarm.investigation.retry_policy import FailureDecision, http_failure
from opsswarm.investigation.source_failure_classification import (
    CauseClassifier,
    classify_failure_tree,
    classify_transport_error,
    safe_error_code,
)
from opsswarm.investigation.tasks.errors import TaskFactConflict


def is_model_response_disconnect(error: BaseException) -> bool:
    """只识别模型 SDK 包装下收到响应前的 HTTP/1.1 EOF。"""

    if not isinstance(error, APIConnectionError):
        return False
    # SDK 的认证传输与请求层都可能包装连接错误，且只信任显式原因。
    for _ in range(32):
        if not isinstance(error, APIConnectionError):
            break
        if isinstance(error, APITimeoutError) or error.__cause__ is None:
            return False
        error = error.__cause__
    cause = error.__cause__
    # RemoteProtocolError 同时承载无效 HTTP 响应，只准入传输层为 EOF 生成的标记。
    return (
        isinstance(error, httpx2.RemoteProtocolError)
        and isinstance(cause, httpcore2.RemoteProtocolError)
        and cause.__cause__ is None
        and cause.args == ("Server disconnected without sending a response.",)
    )


def classify_failure(error: BaseException) -> FailureDecision:
    """只根据受支持类型、状态及显式原因链准入；未知异常停止。"""

    return classify_failure_tree(error, _application_failure)


def _application_failure(
    error: BaseException, classify_cause: CauseClassifier
) -> FailureDecision | None:
    if isinstance(error, GraphBubbleUp):
        return FailureDecision(Category.CONTROL, "investigation_control_signal")
    if isinstance(error, WorkItemLeaseLost) or (
        isinstance(error, TaskFactConflict)
        and error.code in ("task_lease_lost", "task_attempt_lease_lost")
    ):
        return FailureDecision(Category.OWNERSHIP, "investigation_lease_lost")
    if isinstance(error, CallBudgetExceeded):
        return FailureDecision(Category.BUDGET, safe_error_code(error.code, "call_budget_exceeded"))
    if isinstance(error, UnsupportedLiveTaskSource):
        return FailureDecision(Category.INVALID, "unsupported_live_task_source")
    if isinstance(error, TaskFactConflict):
        category = (
            Category.TRANSIENT
            if error.code in ("task_version_conflict", "task_attempt_not_acquired")
            else Category.INVALID
        )
        return FailureDecision(category, safe_error_code(error.code, "task_fact_conflict"))
    if isinstance(error, DBAPIError):
        state = getattr(error.orig, "sqlstate", None)
        if state in ("40001", "40P01", "08000", "08003", "08006", "57P01", "57P02", "57P03"):
            return FailureDecision(Category.TRANSIENT, "database_transient_failure")
        return FailureDecision(Category.INVALID, "database_failure")
    if isinstance(error, APIStatusError):
        return http_failure(error.status_code, error.response.headers.get("Retry-After"))
    if isinstance(error, (APITimeoutError, APIConnectionError)):
        if is_model_response_disconnect(error):
            return FailureDecision(Category.TRANSIENT, "model_response_disconnected")
        return classify_transport_error(
            error, classify_cause, timeout=isinstance(error, APITimeoutError)
        )
    if isinstance(error, EvidenceQueryCapacityExceeded):
        return FailureDecision(Category.TRANSIENT, "evidence_query_capacity_exceeded")
    if isinstance(error, ReviewOutputRejected):
        return FailureDecision(Category.INVALID, error.code)
    if isinstance(error, (ValidationError, StructuredOutputError, APIResponseValidationError)):
        return FailureDecision(Category.INVALID, "structured_output_invalid")
    if isinstance(error, GraphRecursionError):
        return FailureDecision(Category.INVALID, "agent_recursion_limit_exceeded")
    if isinstance(error, InvestigationError) and not isinstance(
        error, InvestigationDataSourceFailure
    ):
        return FailureDecision(Category.INVALID, "investigation_contract_invalid")
    return None
