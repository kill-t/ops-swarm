"""审批请求状态与策略常量。"""

from enum import StrEnum


class ApprovalRequestStatus(StrEnum):
    """审批请求从等待到不可变终态的生命周期。"""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
