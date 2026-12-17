"""终端交接的不可变来源与当前父尝试映射。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from opsswarm.database.base import Base


class InvestigationTerminalHandoffRow(Base):
    __tablename__ = "investigation_terminal_handoffs"
    __table_args__ = (
        UniqueConstraint("investigation_run_id", name="uq_terminal_handoffs_run"),
        UniqueConstraint("id", "investigation_run_id", name="uq_terminal_handoffs_id_run"),
        ForeignKeyConstraint(
            ["source_review_route_id", "investigation_run_id"],
            [
                "investigation_hypothesis_review_routes.id",
                "investigation_hypothesis_review_routes.investigation_run_id",
            ],
            ondelete="RESTRICT",
            name="fk_terminal_handoffs_route",
        ),
        ForeignKeyConstraint(
            ["investigation_attempt_id", "investigation_run_id"],
            ["investigation_attempts.id", "investigation_attempts.investigation_run_id"],
            ondelete="RESTRICT",
            name="fk_terminal_handoffs_attempt",
        ),
        ForeignKeyConstraint(
            ["unreviewed_hypothesis_id", "unreviewed_round_id", "investigation_run_id"],
            [
                "investigation_open_hypotheses.id",
                "investigation_open_hypotheses.round_id",
                "investigation_open_hypotheses.investigation_run_id",
            ],
            ondelete="RESTRICT",
            name="fk_terminal_handoffs_unreviewed_hypothesis",
        ),
        ForeignKeyConstraint(
            ["unreviewed_round_id", "investigation_run_id"],
            ["investigation_rounds.id", "investigation_rounds.investigation_run_id"],
            ondelete="RESTRICT",
            name="fk_terminal_handoffs_unreviewed_round",
        ),
        CheckConstraint(
            "((source_review_route_id IS NOT NULL AND insufficient_evidence IS NULL) AND ("
            "(version = 'terminal-handoff-v1' AND unreviewed_round_id IS NULL "
            "AND unreviewed_hypothesis_id IS NULL AND synthesis_input_rejection IS NULL) OR "
            "(version = 'terminal-handoff-budget-v2' AND destination = 'await_human' "
            "AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NOT NULL "
            "AND synthesis_input_rejection IS NULL) OR "
            "(version = 'terminal-handoff-synth-input-v3' AND destination = 'await_human' "
            "AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NULL "
            "AND synthesis_input_rejection IS NOT NULL "
            "AND jsonb_typeof(synthesis_input_rejection) = 'object'))) OR "
            "(version = 'terminal-handoff-insufficient-v4' AND destination = 'await_human' "
            "AND source_review_route_id IS NULL AND unreviewed_round_id IS NOT NULL "
            "AND unreviewed_hypothesis_id IS NULL AND synthesis_input_rejection IS NULL "
            "AND insufficient_evidence IS NOT NULL "
            "AND jsonb_typeof(insufficient_evidence) = 'object')",
            name="ck_terminal_handoffs_version",
        ),
        CheckConstraint(
            "destination IN ('await_human', 'candidate_evaluation')",
            name="ck_terminal_handoffs_destination",
        ),
        CheckConstraint("source_sha256 ~ '^[0-9a-f]{64}$'", name="ck_terminal_handoffs_hash"),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    investigation_attempt_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), nullable=False
    )
    source_review_route_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    insufficient_evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    destination: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    unreviewed_round_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    unreviewed_hypothesis_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    synthesis_input_rejection: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
