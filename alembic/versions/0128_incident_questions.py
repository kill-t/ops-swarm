"""持久保存按操作者和调查隔离的问答。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0128_incident_questions"
down_revision = "0127_follow_up_scope"
branch_labels = None
depends_on = None

TABLE = "incident_questions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("investigation_runs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("subject_id", sa.String(100), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("question", sa.String(600), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("credential_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("answer", JSONB()),
        sa.Column("usage", JSONB()),
        sa.Column("error_code", sa.String(40)),
        sa.UniqueConstraint("run_id", "subject_id", "request_id", name="uq_question_request"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'answered', 'failed')", name="ck_question_status"
        ),
        sa.CheckConstraint(
            "(status = 'answered') = (answer IS NOT NULL)", name="ck_question_answer"
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)", name="ck_question_error"
        ),
        sa.CheckConstraint(
            "(status = 'running') = (lease_until IS NOT NULL)", name="ck_question_lease"
        ),
        sa.CheckConstraint(
            "deadline > created_at AND deadline <= credential_expires_at",
            name="ck_question_deadline",
        ),
    )
    op.create_index("ix_question_created", TABLE, ["created_at"])
    op.create_index("ix_question_owner_history", TABLE, ["run_id", "subject_id", "created_at"])
    op.create_index(
        "ix_question_active",
        TABLE,
        ["status", "created_at"],
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM incident_questions)")):
        raise RuntimeError("已有问答记录，不能降级并丢弃持久历史")
    op.drop_table(TABLE)
