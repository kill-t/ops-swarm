"""审批请求领域的可预期错误。"""

from uuid import UUID


class ApprovalError(Exception):
    """审批模块可预期错误的基类。"""


class ApprovalRequestNotFound(ApprovalError):
    """目标审批请求不存在。"""

    def __init__(self, request_id: UUID) -> None:
        self.request_id = request_id
        super().__init__(f"审批请求不存在：{request_id}")


class ApprovalPlanIntegrityViolation(ApprovalError):
    """当前计划内容与审批请求保存的摘要不一致。"""

    def __init__(self, request_id: UUID) -> None:
        self.request_id = request_id
        super().__init__(f"审批请求绑定的计划内容已发生变化：{request_id}")
