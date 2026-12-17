"""确定性恢复验证的可预期错误。"""

from uuid import UUID


class VerificationError(Exception):
    """恢复验证模块可预期错误基类。"""


class VerificationRunNotFound(VerificationError):
    def __init__(self, run_id: UUID) -> None:
        self.run_id = run_id
        super().__init__(f"恢复验证运行不存在：{run_id}")


class VerificationWorkItemNotFound(VerificationError):
    def __init__(self, work_item_id: UUID) -> None:
        self.work_item_id = work_item_id
        super().__init__(f"恢复验证调度任务不存在：{work_item_id}")
