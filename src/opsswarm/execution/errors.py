"""确定性执行领域的可预期错误。"""

from uuid import UUID


class ExecutionError(Exception):
    """执行模块可预期错误基类。"""


class OperationExecutionNotFound(ExecutionError):
    def __init__(self, execution_id: UUID) -> None:
        self.execution_id = execution_id
        super().__init__(f"操作执行记录不存在：{execution_id}")
