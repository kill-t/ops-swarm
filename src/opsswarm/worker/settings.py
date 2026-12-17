"""调查 Worker 的显式运行能力配置。"""

from typing import Any, Self, cast

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class InvestigationWorkerSettings(BaseSettings):
    """现场调查 Worker 的轮询与租约配置。"""

    model_config = SettingsConfigDict(env_prefix="OPSSWARM_WORKER_", extra="ignore")

    poll_interval_seconds: float = Field(default=1.0, ge=0.1, le=60.0)
    lease_duration_seconds: float = Field(default=360.0, ge=10.0, le=1800.0)
    processing_timeout_seconds: float = Field(default=300.0, ge=180.0, le=1770.0)
    base_retry_delay_seconds: float = Field(default=5.0, ge=0.0, le=3600.0)
    max_retry_delay_seconds: float = Field(default=300.0, ge=0.0, le=3600.0)

    @model_validator(mode="after")
    def validate_timing_relationships(self) -> Self:
        """处理超时必须给租约结算留出余量，退避上限不能小于起点。"""

        if self.processing_timeout_seconds >= self.lease_duration_seconds:
            raise ValueError("processing_timeout_seconds 必须小于 lease_duration_seconds")
        if self.max_retry_delay_seconds < self.base_retry_delay_seconds:
            raise ValueError("max_retry_delay_seconds 不能小于 base_retry_delay_seconds")
        if self.lease_duration_seconds - self.processing_timeout_seconds < 30:
            raise ValueError("v3 需要至少 30 秒租约结算余量")
        return self

    @classmethod
    def from_dotenv(cls) -> Self:
        """仅供显式本地命令读取项目根目录的 .env。"""

        constructor = cast(Any, cls)
        return cast(Self, constructor(_env_file=".env", _env_file_encoding="utf-8"))
