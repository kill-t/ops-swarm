"""调用预留账本的 PostgreSQL 映射与归属约束。"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from opsswarm.database.base import Base


class CallReservationRow(Base):
    __tablename__ = "investigation_call_reservations"
    __table_args__ = (
        Index(
            "uq_call_reservations_specialist_correction_per_task",
            "task_id",
            unique=True,
            postgresql_where=text(
                "error_code IN ('parallel_evidence_reads', 'malformed_specialist_report')"
            ),
        ),
        CheckConstraint(
            "error_code IS NULL OR "
            "error_code NOT IN ('parallel_evidence_reads', 'malformed_specialist_report') OR "
            "(status = 'failed' AND kind = 'model' AND "
            "operation IN ('analyze_log', 'analyze_metric', 'analyze_change') AND "
            "task_id IS NOT NULL AND task_attempt_id IS NOT NULL AND "
            "model_input IS NOT NULL AND call_result IS NULL AND tool_request IS NULL)",
            name="ck_call_reservations_specialist_correction",
        ),
        CheckConstraint(
            "(operation='evaluate_reinvestigation_candidate')=(reflow_candidate_attempt_id "
            "IS NOT NULL)",
            name="ck_call_reservations_reflow_candidate_owner",
        ),
        ForeignKeyConstraint(
            ["reflow_candidate_attempt_id", "investigation_run_id"],
            [
                "investigation_reflow_candidate_attempts.id",
                "investigation_reflow_candidate_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_reflow_candidate_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "(operation='review_reinvestigation')=(reflow_review_attempt_id IS NOT NULL)",
            name="ck_call_reservations_reflow_review_owner",
        ),
        ForeignKeyConstraint(
            ["reflow_review_attempt_id", "investigation_run_id"],
            [
                "investigation_reflow_review_attempts.id",
                "investigation_reflow_review_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_reflow_review_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "(operation='synthesize_reinvestigation')=(reflow_synthesis_attempt_id IS NOT NULL)",
            name="ck_call_reservations_synthesis_owner",
        ),
        ForeignKeyConstraint(
            ["reflow_synthesis_attempt_id", "investigation_run_id"],
            [
                "investigation_reflow_synthesis_attempts.id",
                "investigation_reflow_synthesis_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_synthesis_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "(operation IN ('collect_reinvestigation','analyze_reinvestigation')) = "
            "(reflow_task_id IS NOT NULL AND reflow_task_attempt_id IS NOT NULL) AND "
            "((reflow_task_id IS NULL)=(reflow_task_attempt_id IS NULL)) AND "
            "(operation NOT IN ('collect_reinvestigation','analyze_reinvestigation') OR "
            "(reinvestigation_attempt_id IS NULL AND human_review_attempt_id IS NULL AND "
            "candidate_attempt_id IS NULL))",
            name="ck_call_reservations_execution_owner",
        ),
        ForeignKeyConstraint(
            ["reflow_task_attempt_id", "reflow_task_id", "investigation_run_id"],
            [
                "investigation_reflow_task_attempts.id",
                "investigation_reflow_task_attempts.task_id",
                "investigation_reflow_task_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_execution_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        UniqueConstraint(
            "id",
            "reflow_task_id",
            "reflow_task_attempt_id",
            "investigation_run_id",
            name="uq_call_reservations_execution_scope",
        ),
        CheckConstraint(
            "(operation='coordinate_reinvestigation') = (reinvestigation_attempt_id IS NOT NULL)",
            name="ck_call_reservations_reflow_owner",
        ),
        ForeignKeyConstraint(
            ["reinvestigation_attempt_id", "investigation_run_id"],
            [
                "investigation_reflow_attempts.id",
                "investigation_reflow_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_reflow_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "(operation='evaluate_candidate') = (candidate_attempt_id IS NOT NULL)",
            name="ck_call_reservations_candidate_owner",
        ),
        ForeignKeyConstraint(
            ["candidate_attempt_id", "investigation_run_id"],
            [
                "investigation_candidate_evaluation_attempts.id",
                "investigation_candidate_evaluation_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_candidate_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "(operation='human_review') = (human_review_attempt_id IS NOT NULL)",
            name="ck_call_reservations_human_owner",
        ),
        ForeignKeyConstraint(
            ["human_review_attempt_id", "investigation_run_id"],
            [
                "investigation_human_review_attempts.id",
                "investigation_human_review_attempts.investigation_run_id",
            ],
            name="fk_call_reservations_human_attempt",
            ondelete="RESTRICT",
            use_alter=True,
        ),
        CheckConstraint(
            "((operation IN ('read_log_evidence','read_metric_evidence','read_change_eviden"
            "ce','read_log_runbook','read_metric_runbook','read_change_runbook')) = (tool_r"
            "equest IS NOT NULL)) AND (tool_request IS NULL OR (jsonb_typeof(tool_request) "
            "= 'object' AND octet_length(tool_request::text) <= 8192)) AND (call_result IS "
            "NULL OR (status <> 'reserved' AND jsonb_typeof(call_result) = 'object' AND oct"
            "et_length(call_result::text) <= 65536 AND COALESCE(call_result ->> 'kind', '')"
            " = kind AND ((kind = 'model' AND ((operation = 'coordinate' AND COALESCE(model"
            "_input ->> 'version', '') IN ('coordination-model-input-v1','coordination-expe"
            "rience-input-v1') AND COALESCE(call_result ->> 'version', '') = 'coordination-"
            "model-result-v1') OR (operation = 'synthesize' AND NOT (model_input ? 'version"
            "') AND COALESCE(call_result ->> 'version', '') IN "
            "('open-hypothesis-synthesis-result-v1', 'synthesis-abstention-result-v1')) OR "
            "(operation IN ('review', 'human_review') AND NOT (model_input ? 'version')"
            " AND COALESCE(call_result ->> 'version', '') = 'hypothesis-review-res"
            "ult-v1') OR (operation = 'evaluate_candidate' AND NOT (model_input ? 'version'"
            ") AND COALESCE(call_result ->> 'version', '') = 'candidate-model-result-v1') O"
            "R (operation='coordinate_reinvestigation' AND NOT (model_input ? 'version') AN"
            "D COALESCE(call_result ->> 'version', '') = 'reinvestigation-coordination-resu"
            "lt-v1') OR (operation='analyze_reinvestigation' AND NOT (model_input ? 'versio"
            "n') AND call_result->>'version'= 'reinvestigation-task-model-result-v1') OR (o"
            "peration='synthesize_reinvestigation' AND NOT (model_input ? 'version') AND ca"
            "ll_result->>'version'='reinvestigation-synthesis-result-v1') OR (operation='ev"
            "aluate_reinvestigation_candidate' AND NOT (model_input ? 'version') AND call_r"
            "esult->>'version'='candidate-model-result-v1') OR (operation='review_reinvesti"
            "gation' AND NOT (model_input ? 'version') AND call_result->>'version'='reinves"
            "tigation-review-result-v1') OR (operation NOT IN ('coordinate', 'synthesize', "
            "'review', 'human_review', 'evaluate_candidate', 'coordinate_reinvestigation', "
            "'analyze_reinvestigation', 'synthesize_reinvestigation', 'review_reinvestigati"
            "on', 'evaluate_reinvestigation_candidate') AND COALESCE(model_input ->> 'versi"
            "on', '') IN ('evidence-loop-input-v1','runbook-loop-input-v1',"
            "'evidence-history-input-v1','evidence-history-input-v2',"
            "'evidence-page-input-v1')))) OR (kind = '"
            "tool' AND tool_request IS NOT NULL))))",
            name="ck_call_reservations_loop_payload",
        ),
        CheckConstraint(
            "invocation_index BETWEEN 0 AND 99 AND (operation <> 'coordinate' OR invocation"
            "_index = 0) AND (operation <> 'review' OR invocation_index IN (0, 1, 2)) AND ("
            "operation NOT IN ('human_review', 'evaluate_candidate', 'coordinate_reinvestig"
            "ation', 'collect_reinvestigation', 'analyze_reinvestigation', 'synthesize_rein"
            "vestigation', 'review_reinvestigation', 'evaluate_reinvestigation_candidate') "
            "OR invocation_index = 0)",
            name="ck_call_reservations_invocation_index",
        ),
        CheckConstraint(
            "CASE WHEN operation='evaluate_reinvestigation_candidate' THEN idempotency_key="
            "'reflow-candidate:' || reflow_candidate_attempt_id::text WHEN operation='revie"
            "w_reinvestigation' THEN idempotency_key='reflow-review:' || reflow_review_atte"
            "mpt_id::text WHEN operation='synthesize_reinvestigation' THEN idempotency_key="
            "'synthesis:' || reflow_synthesis_attempt_id::text WHEN operation IN ('collect_"
            "reinvestigation','analyze_reinvestigation') THEN idempotency_key='exec:' || re"
            "flow_task_attempt_id::text || ':' || operation WHEN operation='human_review' T"
            "HEN idempotency_key='human-review:' || human_review_attempt_id::text WHEN oper"
            "ation='evaluate_candidate' THEN idempotency_key='candidate:' || candidate_atte"
            "mpt_id::text WHEN operation='coordinate_reinvestigation' THEN idempotency_key="
            "'reflow:' || reinvestigation_attempt_id::text ELSE idempotency_key = investiga"
            "tion_attempt_id::text || ':' || COALESCE(task_attempt_id::text, 'root') || ':'"
            " || operation || CASE WHEN invocation_index = 0 THEN '' ELSE ':' || invocation"
            "_index::text END END",
            name="ck_call_reservations_invocation_key",
        ),
        CheckConstraint(
            "context_manifest IS NULL OR (model_input IS NOT NULL AND kind = 'model' "
            "AND jsonb_typeof(context_manifest) = 'object' AND "
            "octet_length(context_manifest::text) <= 32768)",
            name="ck_call_reservations_context_manifest",
        ),
        CheckConstraint(
            "model_assembly IS NULL OR (kind = 'model' AND model_input IS NOT NULL AND "
            "jsonb_typeof(model_assembly) = 'object' AND "
            "octet_length(model_assembly::text) <= 4096 "
            "AND (model_assembly ->> 'version') IS NOT DISTINCT FROM 'model-assembly-v1')",
            name="ck_call_reservations_model_assembly",
        ),
        UniqueConstraint(
            "id",
            "task_id",
            "task_attempt_id",
            "investigation_run_id",
            name="uq_call_reservations_evidence_scope",
        ),
        UniqueConstraint("id", "investigation_run_id", name="uq_call_reservations_id_run"),
        CheckConstraint(
            "(model_input IS NULL) = (model_allocation IS NULL) AND "
            "(model_allocation IS NULL OR (kind = 'model' AND "
            "jsonb_typeof(model_input) = 'object' AND "
            "octet_length(model_input::text) <= 524288 AND "
            "jsonb_typeof(model_allocation) = 'object' AND "
            "octet_length(model_allocation::text) <= 8192)) AND (model_usage IS NULL "
            "OR (model_allocation IS NOT NULL AND status <> 'reserved' AND "
            "jsonb_typeof(model_usage) = 'object' AND "
            "octet_length(model_usage::text) <= 8192))",
            name="ck_call_reservations_model_budget",
        ),
        ForeignKeyConstraint(
            ["investigation_attempt_id", "investigation_run_id"],
            ["investigation_attempts.id", "investigation_attempts.investigation_run_id"],
            ondelete="RESTRICT",
            name="fk_call_reservations_parent",
        ),
        ForeignKeyConstraint(
            ["task_attempt_id", "task_id", "investigation_run_id"],
            [
                "agent_task_attempts.id",
                "agent_task_attempts.task_id",
                "agent_task_attempts.investigation_run_id",
            ],
            ondelete="RESTRICT",
            name="fk_call_reservations_task",
        ),
        UniqueConstraint("investigation_run_id", "sequence", name="uq_call_reservations_sequence"),
        UniqueConstraint(
            "investigation_run_id", "idempotency_key", name="uq_call_reservations_key"
        ),
        CheckConstraint("sequence BETWEEN 1 AND 160", name="ck_call_reservations_sequence"),
        CheckConstraint(
            "status IN ('reserved', 'succeeded', 'failed', 'unknown')",
            name="ck_call_reservations_status",
        ),
        CheckConstraint(
            "(status = 'reserved') = (finished_at IS NULL) AND finished_at >= reserved_at",
            name="ck_call_reservations_time",
        ),
        CheckConstraint(
            "(status IN ('failed', 'unknown')) = (error_code IS NOT NULL)",
            name="ck_call_reservations_error",
        ),
        CheckConstraint(
            "(operation IN ('query_logs', 'query_metrics', 'list_changes', 'read_log_eviden"
            "ce', 'read_metric_evidence', 'read_change_evidence', 'read_log_runbook', 'read"
            "_metric_runbook', 'read_change_runbook', 'collect_reinvestigation') AND kind ="
            " 'tool') OR (operation IN ('coordinate', 'analyze_log', 'analyze_metric', 'ana"
            "lyze_change', 'synthesize', 'review', 'human_review', 'evaluate_candidate', 'c"
            "oordinate_reinvestigation', 'analyze_reinvestigation', 'synthesize_reinvestiga"
            "tion', 'review_reinvestigation', 'evaluate_reinvestigation_candidate') AND kin"
            "d = 'model')",
            name="ck_call_reservations_operation",
        ),
        CheckConstraint(
            "(operation IN ('coordinate', 'synthesize', 'review', 'human_review', 'evaluate"
            "_candidate', 'coordinate_reinvestigation', 'collect_reinvestigation', 'analyze"
            "_reinvestigation', 'synthesize_reinvestigation', 'review_reinvestigation', 'ev"
            "aluate_reinvestigation_candidate') AND task_id IS NULL AND task_attempt_id IS "
            "NULL) OR (operation NOT IN ('coordinate', 'synthesize', 'review', 'human_revie"
            "w', 'evaluate_candidate', 'coordinate_reinvestigation', 'collect_reinvestigati"
            "on', 'analyze_reinvestigation', 'synthesize_reinvestigation', 'review_reinvest"
            "igation', 'evaluate_reinvestigation_candidate') AND task_id IS NOT NULL AND ta"
            "sk_attempt_id IS NOT NULL)",
            name="ck_call_reservations_scope",
        ),
    )

    reflow_candidate_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    reflow_review_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    reflow_synthesis_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=False)
    investigation_attempt_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), nullable=False
    )
    reinvestigation_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    candidate_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    human_review_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    reflow_task_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    reflow_task_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    task_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    task_attempt_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    invocation_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    operation: Mapped[str] = mapped_column(String(40), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100))
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    context_manifest: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model_input: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model_assembly: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model_allocation: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    tool_request: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    call_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class ReportedUsageDetailsRow(Base):
    """独立保存单笔调用的供应商细分，预算原值仍留在调用账本。"""

    __tablename__ = "investigation_reported_usage_details"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(cache_read_input_tokens, cache_miss_input_tokens, "
            "cache_write_input_tokens, reasoning_output_tokens) >= 1 AND "
            "(cache_read_input_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE AND "
            "(cache_miss_input_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE AND "
            "(cache_write_input_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE AND "
            "(reasoning_output_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE",
            name="ck_reported_usage_details_counts",
        ),
    )

    call_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("investigation_call_reservations.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    cache_read_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_miss_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cache_write_input_tokens: Mapped[int | None] = mapped_column(Integer)
    reasoning_output_tokens: Mapped[int | None] = mapped_column(Integer)
