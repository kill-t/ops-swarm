"""事故问答的公开输入输出及运行限额。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, field_validator

from opsswarm.investigation.budget.model_contracts import ReportedModelUsage
from opsswarm.investigation.tasks.contracts import TaskModel

MAX_TURNS = 12
MAX_DAILY_TURNS = 100
QUEUE_SECONDS = 180
LEASE_SECONDS = 45
MODEL_SECONDS = 30
INPUT_BYTES = 8192
OUTPUT_TOKENS = 512
MAX_MATERIALS = 18

TurnStatus = Literal["queued", "running", "answered", "failed"]
EvidenceRole = Literal["log", "metric", "change"]


class AskQuestion(TaskModel):
    request_id: UUID
    question: str = Field(min_length=1, max_length=600)

    @field_validator("question")
    @classmethod
    def reject_null_character(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("问题包含不可保存的字符")
        return value


class EvidenceReference(TaskModel):
    round: int = Field(ge=1, le=3)
    role: EvidenceRole
    evidence_id: str


class ModelAnswer(TaskModel):
    status: Literal["grounded", "insufficient"]
    text: str = Field(min_length=1, max_length=1600)
    citations: list[Annotated[int, Field(strict=True, ge=1, le=MAX_MATERIALS)]] = Field(
        max_length=6
    )

    @field_validator("text")
    @classmethod
    def reject_null_character(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("回答包含不可保存的字符")
        return value


class Answer(TaskModel):
    status: Literal["grounded", "insufficient"]
    text: str
    citations: list[EvidenceReference]


class Turn(TaskModel):
    id: UUID
    question: str
    status: TurnStatus
    answer: Answer | None
    error_code: str | None
    usage: ReportedModelUsage | None
    created_at: datetime
