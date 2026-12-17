"""处置计划领域的可预期错误。"""

from uuid import UUID


class PlanningError(Exception):
    """处置计划模块可预期错误的基类。"""


class ActionPlanNotFound(PlanningError):
    """目标调查尚无处置计划。"""

    def __init__(self, run_id: UUID) -> None:
        self.run_id = run_id
        super().__init__(f"调查运行尚无处置计划：{run_id}")


class UnsafeRollbackTarget(PlanningError):
    """证据无法给出唯一、明确的安全回滚目标。"""

    def __init__(self) -> None:
        super().__init__("变更证据缺少有效的发布前后版本，不能安全生成回滚计划")


class UnsafeConfigurationRollbackTarget(PlanningError):
    """证据无法给出白名单配置的安全旧值和当前值。"""

    def __init__(self) -> None:
        super().__init__("变更证据缺少有效的数据库连接池配置前后值，不能安全生成回滚计划")


class UnsafeDependencyRestoreTarget(PlanningError):
    """证据没有证明白名单依赖当前处于不可用状态。"""

    def __init__(self) -> None:
        super().__init__("证据没有明确证明 Redis 当前不可用，不能安全生成依赖恢复计划")
