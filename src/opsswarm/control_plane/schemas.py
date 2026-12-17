"""控制面通用字段约束、错误和健康响应。"""

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class StrictApiModel(BaseModel):
    """拒绝未声明字段，避免调用方误以为参数已经生效。"""

    model_config = ConfigDict(extra="forbid")


class ApiErrorResponse(StrictApiModel):
    """领域错误的稳定 HTTP 表示。"""

    error_code: str
    message: str
    details: dict[str, JsonValue] = Field(default_factory=dict)


class HealthResponse(StrictApiModel):
    """控制面进程存活响应。"""

    service: str = "opsswarm-control-plane"
    status: str = "healthy"
