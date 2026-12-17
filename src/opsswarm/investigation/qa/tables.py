"""私有问答轮次与一次性处理预约。"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from opsswarm.database.base import Base


class QuestionRow(Base):
    __tablename__ = "incident_questions"
    __table_args__ = (
        UniqueConstraint("run_id", "subject_id", "request_id", name="uq_question_request"),
        CheckConstraint(
            "status IN ('queued', 'running', 'answered', 'failed')", name="ck_question_status"
        ),
        CheckConstraint("(status = 'answered') = (answer IS NOT NULL)", name="ck_question_answer"),
        CheckConstraint("(status = 'failed') = (error_code IS NOT NULL)", name="ck_question_error"),
        CheckConstraint(
            "(status = 'running') = (lease_until IS NOT NULL)", name="ck_question_lease"
        ),
        CheckConstraint(
            "deadline > created_at AND deadline <= credential_expires_at",
            name="ck_question_deadline",
        ),
        Index("ix_question_created", "created_at"),
        Index("ix_question_owner_history", "run_id", "subject_id", "created_at"),
        Index(
            "ix_question_active",
            "status",
            "created_at",
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID] = mapped_column(ForeignKey("investigation_runs.id", ondelete="RESTRICT"))
    subject_id: Mapped[str] = mapped_column(String(100))
    request_id: Mapped[UUID]
    question: Mapped[str] = mapped_column(String(600))
    status: Mapped[str] = mapped_column(String(12))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    credential_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    answer: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    usage: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(40))
