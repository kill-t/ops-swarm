"""用持久预留约束一次受限操作，隔离并发专业调用身份。"""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import UUID

from opsswarm.investigation.budget.contracts import CallErrorCode, CallOperation
from opsswarm.investigation.budget.model_assembly import ModelAssembly
from opsswarm.investigation.budget.model_contracts import ReportedModelUsage
from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.budget.store import CallBudgetStore
from opsswarm.investigation.context.contracts import ContextManifest
from opsswarm.investigation.errors import InvestigationDataSourceFailure, ReviewOutputRejected
from opsswarm.investigation.failure_classification import (
    classify_failure,
    is_model_response_disconnect,
)
from opsswarm.investigation.loop.contracts import AnyModelInput, CallResult, ToolRequest
from opsswarm.investigation.loop.correction import SpecialistCorrectionRequested
from opsswarm.investigation.tasks.errors import TaskFactConflict

_AUDITED_SOURCE_ERROR_CODES: dict[str, CallErrorCode] = {
    "telemetry_mcp_invalid_request": "telemetry_mcp_invalid_request",
    "telemetry_mcp_timeout": "telemetry_mcp_timeout",
    "telemetry_mcp_unavailable": "telemetry_mcp_unavailable",
    "telemetry_mcp_protocol_error": "telemetry_mcp_protocol_error",
    "telemetry_mcp_invalid_result": "telemetry_mcp_invalid_result",
    "telemetry_mcp_tool_error": "telemetry_mcp_tool_error",
}


class BudgetedCallRunner:
    def __init__(self, *, run_id: UUID, lease_token: UUID, store: CallBudgetStore) -> None:
        self._run_id = run_id
        self._lease_token = lease_token
        self._store = store
        self._scope: ContextVar[tuple[UUID, UUID] | None] = ContextVar(
            "professional_call_scope", default=None
        )

    @contextmanager
    def task_scope(self, task_id: UUID, attempt_id: UUID) -> Iterator[None]:
        token = self._scope.set((task_id, attempt_id))
        try:
            yield
        finally:
            self._scope.reset(token)

    @property
    def current_task_id(self) -> UUID | None:
        scope = self._scope.get()
        return scope[0] if scope else None

    @property
    def current_attempt_id(self) -> UUID | None:
        scope = self._scope.get()
        return scope[1] if scope else None

    async def check(self) -> None:
        await self._store.check(self._run_id, lease_token=self._lease_token)

    async def execute[T](
        self,
        operation: CallOperation,
        invoke: Callable[[], Awaitable[T]],
        *,
        model_input: AnyModelInput | None = None,
        model_assembly: ModelAssembly | None = None,
        prompt_version: str | None = None,
        context_manifest: ContextManifest | None = None,
        invocation_index: int = 0,
        tool_request: ToolRequest | None = None,
        result_reader: Callable[[], CallResult | None] = lambda: None,
        reservation_observer: Callable[[UUID], None] = lambda _: None,
        usage_reader: Callable[[], ReportedModelUsage | None] = lambda: None,
    ) -> T:
        scope = self._scope.get()
        grant = await self._store.reserve(
            self._run_id,
            lease_token=self._lease_token,
            operation=operation,
            task_id=scope[0] if scope else None,
            task_attempt_id=scope[1] if scope else None,
            model_input=model_input,
            model_assembly=model_assembly,
            prompt_version=prompt_version,
            context_manifest=context_manifest,
            invocation_index=invocation_index,
            tool_request=tool_request,
        )
        if not grant.created:
            raise TaskFactConflict("call_already_reserved", "相同预留不能再次执行操作")
        reservation_observer(grant.record.id)
        remaining = await self._store.check(self._run_id, lease_token=self._lease_token)
        timer = asyncio.timeout(remaining)
        try:
            async with timer:
                result = await invoke()
        except TimeoutError:
            await self._store.settle(
                self._run_id,
                grant.record.id,
                lease_token=self._lease_token,
                status="unknown",
                error_code="run_deadline_exceeded" if timer.expired() else "operation_failed",
                model_usage=usage_reader(),
                call_result=result_reader(),
            )
            if timer.expired():
                raise CallBudgetExceeded("run_deadline_exceeded") from None
            raise
        except asyncio.CancelledError as cancelled:
            # 取消结算失败时，父尝试收尾仍可把在途预留记为 unknown。
            try:
                await self._store.settle(
                    self._run_id,
                    grant.record.id,
                    lease_token=self._lease_token,
                    status="unknown",
                    error_code="operation_cancelled",
                    model_usage=usage_reader(),
                    call_result=result_reader(),
                )
            except Exception as error:
                raise cancelled from error
            raise
        except Exception as error:
            if classify_failure(error).propagate:
                raise
            disconnected = model_input is not None and is_model_response_disconnect(error)
            code: CallErrorCode = (
                "model_response_disconnected" if disconnected else _audit_error_code(error)
            )
            await self._store.settle(
                self._run_id,
                grant.record.id,
                lease_token=self._lease_token,
                status="unknown" if disconnected else "failed",
                error_code=code,
                model_usage=usage_reader(),
                call_result=result_reader(),
            )
            await self.check()
            raise
        await self._store.settle(
            self._run_id,
            grant.record.id,
            lease_token=self._lease_token,
            status="succeeded",
            model_usage=usage_reader(),
            call_result=result_reader(),
        )
        await self.check()
        return result


def _audit_error_code(error: Exception) -> CallErrorCode:
    """只允许项目固定的来源错误码进入审计账本。"""

    if isinstance(error, SpecialistCorrectionRequested):
        return error.reason
    if isinstance(error, ReviewOutputRejected):
        return error.code
    if (
        isinstance(error, InvestigationDataSourceFailure)
        and error.error_code in _AUDITED_SOURCE_ERROR_CODES
    ):
        return _AUDITED_SOURCE_ERROR_CODES[error.error_code]
    return "operation_failed"
