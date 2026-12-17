"""调查运行与 PostgreSQL 租约任务映射。"""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from opsswarm.database.base import Base

TERMINAL_CONTINUATION_SCOPE_SQL = (
    "((COALESCE(graph_version, '') = 'dynamic-investigation-graph-v15' "
    "AND data_source_mode = 'frozen') OR "
    "(COALESCE(graph_version, '') = 'dynamic-investigation-graph-v16' "
    "AND data_source_mode = 'live' "
    "AND COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1'))"
)

RUN_STATUS_SQL = (
    "'queued', 'running', 'succeeded', 'failed', 'await_human', 'await_candidate', "
    "'cancelled', 'settled'"
)
WORK_STATUS_SQL = "'pending', 'running', 'completed', 'failed'"
ATTEMPT_STATUS_SQL = "'running', 'succeeded', 'failed', 'lease_expired'"


class InvestigationRunRow(Base):
    """一次调查的业务状态与最终结构化结果。"""

    __tablename__ = "investigation_runs"
    __table_args__ = (
        CheckConstraint(
            "repeat_read_hint_policy IS NULL OR "
            "(repeat_read_hint_policy IS NOT DISTINCT FROM 'repeat-read-hint-v1' AND "
            "workflow_version IS NOT DISTINCT FROM 'v3' AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "data_source_mode IS NOT DISTINCT FROM 'live' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND "
            "evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' AND "
            "evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2' AND "
            "evidence_repeat_policy IS NOT DISTINCT FROM "
            "CASE WHEN evidence_read_policy IS NULL THEN 'evidence-repeat-v1' "
            "ELSE 'evidence-repeat-page-v2' END)",
            name="ck_investigation_runs_repeat_read_hint_policy",
        ),
        CheckConstraint(
            "specialist_correction_policy IS NULL OR "
            "(specialist_correction_policy IN "
            "('single-tool-correction-v1', 'single-tool-correction-v2') AND "
            "workflow_version IS NOT DISTINCT FROM 'v3' AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "data_source_mode IS NOT DISTINCT FROM 'live' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND "
            "evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' AND "
            "evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2')",
            name="ck_investigation_runs_specialist_correction_policy",
        ),
        CheckConstraint(
            "coordination_input_policy IS NULL OR "
            "(coordination_input_policy IS NOT DISTINCT FROM 'coordination-role-keys-v1' AND "
            "workflow_version IS NOT DISTINCT FROM 'v3' AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "data_source_mode IS NOT DISTINCT FROM 'live' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND "
            "evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1')",
            name="ck_investigation_runs_coordination_input_policy",
        ),
        CheckConstraint(
            "review_evidence_policy IS NULL OR "
            "(review_evidence_policy IN ('deployment-artifact-refs-v1', 'deployment-root-refs-v1', "
            "'deployment-root-refs-v2', 'review-summary-facts-v1', 'review-claim-citations-v1') "
            "AND summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1')",
            name="ck_investigation_runs_review_evidence_policy",
        ),
        CheckConstraint(
            "summary_input_policy IS NULL OR "
            "(summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1' AND "
            "workflow_version IS NOT DISTINCT FROM 'v3' AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "data_source_mode IS NOT DISTINCT FROM 'live' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND "
            "evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' "
            "AND COALESCE(working_summary_policy_version, '') IN "
            "('task-working-summary-v1', 'task-working-summary-page-v2'))",
            name="ck_investigation_runs_summary_input_policy",
        ),
        CheckConstraint(
            "synthesis_outcome_policy IS NULL OR "
            "(synthesis_outcome_policy = 'synthesis-outcome-v1' AND workflow_version = 'v3' "
            "AND graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' "
            "AND data_source_mode = 'live')",
            name="ck_investigation_runs_synthesis_outcome_policy",
        ),
        CheckConstraint(
            "follow_up_scope_policy IS NULL OR "
            "(follow_up_scope_policy = 'follow-up-scope-v1' AND workflow_version = 'v3' "
            "AND graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' "
            "AND data_source_mode = 'live')",
            name="ck_investigation_runs_follow_up_scope_policy",
        ),
        CheckConstraint(
            "(evidence_read_policy IS NULL AND "
            "working_summary_policy_version IS DISTINCT FROM 'task-working-summary-page-v2' AND "
            "evidence_repeat_policy IS DISTINCT FROM 'evidence-repeat-page-v2') OR "
            "(evidence_read_policy IS NOT DISTINCT FROM 'evidence-page-v1' AND "
            "workflow_version IS NOT DISTINCT FROM 'v3' AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "data_source_mode IS NOT DISTINCT FROM 'live' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND "
            "evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2' AND "
            "evidence_repeat_policy IS NOT DISTINCT FROM 'evidence-repeat-page-v2' AND "
            "working_summary_policy_version IS NOT DISTINCT FROM 'task-working-summary-page-v2')",
            name="ck_investigation_runs_evidence_read_policy",
        ),
        CheckConstraint(
            "evidence_repeat_policy IS NULL OR "
            "(evidence_repeat_policy IN ('evidence-repeat-v1', 'evidence-repeat-page-v2') AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1')",
            name="ck_investigation_runs_evidence_repeat_policy",
        ),
        CheckConstraint(
            "evidence_history_policy IS NULL OR "
            "(evidence_history_policy IN "
            "('evidence-history-preview-v1', 'evidence-history-dedup-v2') AND "
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "context_policy_version IS NOT DISTINCT FROM 'summary-context-v1')",
            name="ck_investigation_runs_evidence_history_policy",
        ),
        CheckConstraint(
            "reflow_input_policy IS NULL OR (reflow_input_policy IN "
            "('reflow-projection-v1', 'reflow-projection-v2') "
            "AND graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16')",
            name="ck_investigation_runs_reflow_input_policy",
        ),
        CheckConstraint(
            "(working_summary_policy_version IS NULL AND "
            "context_policy_version IS DISTINCT FROM 'summary-context-v1') OR "
            "(COALESCE(working_summary_policy_version, '') IN "
            "('task-working-summary-v1', 'task-working-summary-page-v2') AND "
            "COALESCE(context_policy_version, '') IN "
            "('evidence-read-v1', 'summary-context-v1'))",
            name="ck_investigation_runs_working_summary_policy",
        ),
        CheckConstraint(
            "context_policy_version IS NULL OR (context_policy_version IN "
            "('task-context-v1', 'evidence-read-v1', 'summary-context-v1', "
            "'runbook-read-v1') AND "
            "workflow_version IN ('v2', 'v3') AND model_budget IS NOT NULL AND "
            "evidence_policy_version IS NOT NULL AND "
            "(context_policy_version <> 'runbook-read-v1' OR workflow_version = 'v2') AND "
            "(context_policy_version = 'task-context-v1' OR "
            "COALESCE(model_budget #>> '{profile,structured_output_method}', '') = "
            "'function_calling'))",
            name="ck_investigation_runs_context_policy",
        ),
        CheckConstraint(
            "(workflow_version IN ('v2', 'v3') AND data_source_mode = 'live' AND "
            "observation_cutoff_at IS NOT NULL AND evidence_policy_version IS NOT NULL AND "
            "evidence_policy_version IN ('task-evidence-live-v1', "
            "'task-evidence-live-mcp-log-v1', 'task-evidence-live-mcp-v1', "
            "'task-evidence-live-dynamic-mcp-v1') AND observation_cutoff_at = "
            "date_trunc('second', observation_cutoff_at) AND observation_cutoff_at <= created_at "
            "AND observation_cutoff_at >= TIMESTAMPTZ '1970-01-01 06:00:00+00') OR "
            "((workflow_version NOT IN ('v2', 'v3') OR data_source_mode <> 'live') AND "
            "observation_cutoff_at IS NULL)",
            name="ck_investigation_runs_observation_cutoff",
        ),
        CheckConstraint(
            "((evidence_policy_version IS NULL OR (workflow_version IN ('v2', 'v3') AND "
            "call_budget IS NOT NULL AND ((evidence_policy_version = 'task-evidence-v1' AND "
            "data_source_mode = 'frozen') OR (evidence_policy_version IN "
            "('task-evidence-live-v1', 'task-evidence-live-mcp-log-v1', "
            "'task-evidence-live-mcp-v1') AND data_source_mode = 'live')))) OR (workflow_version "
            "= 'v3' AND COALESCE(graph_version, '') = 'dynamic-investigation-graph-v16' AND "
            "data_source_mode = 'live' AND COALESCE(evidence_policy_version, '') = "
            "'task-evidence-live-dynamic-mcp-v1' AND call_budget IS NOT NULL)) AND "
            "(evidence_policy_version IS DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' OR "
            "(workflow_version = 'v3' AND COALESCE(graph_version, '') = "
            "'dynamic-investigation-graph-v16' AND data_source_mode = 'live' AND "
            "COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1'))",
            name="ck_investigation_runs_evidence_policy",
        ),
        CheckConstraint(
            "model_budget IS NULL OR (workflow_version IN ('v2', 'v3') AND "
            "call_budget IS NOT NULL AND "
            "jsonb_typeof(model_budget) = 'object' AND octet_length(model_budget::text) <= 8192)",
            name="ck_investigation_runs_model_budget",
        ),
        CheckConstraint(
            "alert_title_view IS NULL OR ("
            "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
            "jsonb_typeof(alert_title_view) = 'object' AND "
            "octet_length(alert_title_view::text) <= 2048 AND "
            "(alert_title_view ->> 'version') IS NOT DISTINCT FROM 'alert-title-view-v1')",
            name="ck_investigation_runs_alert_title_view",
        ),
        CheckConstraint(
            "call_budget IS NULL OR (workflow_version IN ('v2', 'v3') AND "
            "jsonb_typeof(call_budget) = 'object' AND octet_length(call_budget::text) <= 8192)",
            name="ck_investigation_runs_call_budget",
        ),
        CheckConstraint(
            "workflow_version IN ('v1', 'v2', 'v3') AND "
            "(workflow_version = 'v1' OR mode = 'multi_agent')",
            name="ck_investigation_runs_workflow_version",
        ),
        CheckConstraint(
            "((workflow_version <> 'v3' AND graph_version IS NULL AND "
            "coordination_policy_version IS NULL) OR (workflow_version = 'v3' AND "
            "data_source_mode = 'frozen' AND COALESCE(graph_version, '') IN "
            "('dynamic-investigation-graph-v1', 'dynamic-investigation-graph-v2', "
            "'dynamic-investigation-graph-v3', 'dynamic-investigation-graph-v4', "
            "'dynamic-investigation-graph-v5', 'dynamic-investigation-graph-v6', "
            "'dynamic-investigation-graph-v7', 'dynamic-investigation-graph-v8', "
            "'dynamic-investigation-graph-v9', 'dynamic-investigation-graph-v10', "
            "'dynamic-investigation-graph-v11', 'dynamic-investigation-graph-v12', "
            "'dynamic-investigation-graph-v13', 'dynamic-investigation-graph-v14', "
            "'dynamic-investigation-graph-v15') AND COALESCE(coordination_policy_version, '') = "
            "'dynamic-coordination-v1' AND call_budget IS NOT NULL AND model_budget IS NOT NULL "
            "AND COALESCE(context_policy_version, '') = 'summary-context-v1' AND "
            "COALESCE(working_summary_policy_version, '') = 'task-working-summary-v1' AND "
            "COALESCE(evidence_policy_version, '') = 'task-evidence-v1' AND prompt_version = "
            "'summary-context-v1' AND COALESCE(model_budget #>> "
            "'{profile,structured_output_method}', '') = 'function_calling')) OR "
            "(workflow_version = 'v3' AND COALESCE(graph_version, '') = "
            "'dynamic-investigation-graph-v16' AND data_source_mode = 'live' AND "
            "COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1' AND "
            "status IN ('queued', 'running', 'failed', 'await_human', 'await_candidate', "
            "'cancelled', 'settled') AND "
            "COALESCE(coordination_policy_version, '') = 'dynamic-coordination-v1' AND "
            "call_budget IS NOT NULL AND model_budget IS NOT NULL AND "
            "COALESCE(context_policy_version, '') = 'summary-context-v1' AND "
            "COALESCE(working_summary_policy_version, '') IN "
            "('task-working-summary-v1', 'task-working-summary-page-v2') AND "
            "prompt_version = 'summary-context-v1' AND COALESCE(model_budget #>> "
            "'{profile,structured_output_method}', '') = 'function_calling')",
            name="ck_investigation_runs_dynamic_policy",
        ),
        CheckConstraint(
            "(coordination_experience_policy_version IS NULL OR "
            "(coordination_experience_policy_version = 'coordination-experience-v1' AND "
            "workflow_version = 'v3' AND graph_version = 'dynamic-investigation-graph-v15' AND "
            "data_source_mode = 'frozen' AND context_policy_version = 'summary-context-v1' AND "
            "working_summary_policy_version = 'task-working-summary-v1' AND "
            "evidence_policy_version = 'task-evidence-v1' AND prompt_version = "
            "'summary-context-v1' AND model_budget IS NOT NULL AND COALESCE(model_budget #>> "
            "'{profile,structured_output_method}', '') = 'function_calling')) OR "
            "(coordination_experience_policy_version = 'coordination-experience-v1' AND "
            "workflow_version = 'v3' AND COALESCE(graph_version, '') = "
            "'dynamic-investigation-graph-v16' AND data_source_mode = 'live' AND "
            "COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1' AND "
            "status IN ('queued', 'running', 'failed', 'await_human', 'await_candidate', "
            "'cancelled', 'settled') AND "
            "COALESCE(coordination_policy_version, '') = 'dynamic-coordination-v1' AND "
            "call_budget IS NOT NULL AND model_budget IS NOT NULL AND "
            "COALESCE(context_policy_version, '') = 'summary-context-v1' AND "
            "COALESCE(working_summary_policy_version, '') IN "
            "('task-working-summary-v1', 'task-working-summary-page-v2') AND "
            "prompt_version = 'summary-context-v1' AND COALESCE(model_budget #>> "
            "'{profile,structured_output_method}', '') = 'function_calling')",
            name="ck_investigation_runs_coordination_experience_policy",
        ),
        CheckConstraint(
            "mode IN ('single_agent', 'multi_agent')",
            name="ck_investigation_runs_mode",
        ),
        CheckConstraint(
            "data_source_mode IN ('frozen', 'live')",
            name="ck_investigation_runs_data_source_mode",
        ),
        CheckConstraint(
            "mode <> 'multi_agent' OR graph_thread_id IS NOT NULL",
            name="ck_investigation_runs_multi_thread",
        ),
        CheckConstraint(f"status IN ({RUN_STATUS_SQL})", name="ck_investigation_runs_status"),
        CheckConstraint(
            "status <> 'cancelled' OR (workflow_version = 'v3' AND "
            f"{TERMINAL_CONTINUATION_SCOPE_SQL})",
            name="ck_investigation_runs_cancelled_scope",
        ),
        CheckConstraint(
            "status <> 'settled' OR (workflow_version = 'v3' AND "
            f"{TERMINAL_CONTINUATION_SCOPE_SQL} "
            "AND result IS NULL AND metrics IS NULL AND last_error IS NULL)",
            name="ck_investigation_runs_settled_scope",
        ),
        CheckConstraint(
            "candidate_slot_released_at IS NULL OR "
            "(status = 'settled' AND isfinite(candidate_slot_released_at))",
            name="ck_investigation_runs_candidate_slot",
        ),
        CheckConstraint(
            "status NOT IN ('await_human', 'await_candidate') OR (workflow_version = 'v3' AND "
            "graph_version = 'dynamic-investigation-graph-v15' AND data_source_mode = 'frozen') "
            "OR (workflow_version = 'v3' AND COALESCE(graph_version, '') = "
            "'dynamic-investigation-graph-v16' AND data_source_mode = 'live' AND "
            "COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1')",
            name="ck_investigation_runs_handoff_scope",
        ),
        CheckConstraint(
            "workflow_version <> 'v3' OR status <> 'succeeded'",
            name="ck_investigation_runs_v3_no_success",
        ),
        CheckConstraint(
            "result IS NULL OR jsonb_typeof(result) = 'object'",
            name="ck_investigation_runs_result_object",
        ),
        CheckConstraint(
            "metrics IS NULL OR jsonb_typeof(metrics) = 'object'",
            name="ck_investigation_runs_metrics_object",
        ),
        CheckConstraint(
            "last_error IS NULL OR jsonb_typeof(last_error) = 'object'",
            name="ck_investigation_runs_error_object",
        ),
        CheckConstraint(
            "(status = 'succeeded' AND result IS NOT NULL) OR "
            "(status <> 'succeeded' AND result IS NULL)",
            name="ck_investigation_runs_result_shape",
        ),
        CheckConstraint(
            "metrics IS NULL OR status = 'succeeded'",
            name="ck_investigation_runs_metrics_shape",
        ),
        CheckConstraint(
            "status <> 'succeeded' OR "
            "(data_source_mode = 'frozen' AND metrics IS NOT NULL) OR "
            "(data_source_mode = 'live' AND metrics IS NULL)",
            name="ck_investigation_runs_metric_scope",
        ),
        CheckConstraint(
            "status <> 'failed' OR last_error IS NOT NULL",
            name="ck_investigation_runs_failure_shape",
        ),
        CheckConstraint(
            "(status IN ('queued', 'running', 'await_human', 'await_candidate') "
            "AND completed_at IS NULL) OR "
            "(status IN ('succeeded', 'failed', 'cancelled', 'settled') "
            "AND completed_at IS NOT NULL)",
            name="ck_investigation_runs_completion_shape",
        ),
        CheckConstraint(
            "status = 'queued' OR started_at IS NOT NULL",
            name="ck_investigation_runs_started_shape",
        ),
        CheckConstraint("created_at <= updated_at", name="ck_investigation_runs_time_order"),
        CheckConstraint(
            "completed_at IS NULL OR completed_at >= created_at",
            name="ck_investigation_runs_completed_time",
        ),
        Index(
            "uq_investigation_runs_active_incident",
            "incident_id",
            unique=True,
            postgresql_where=text(
                "status IN ('queued', 'running', 'await_human', 'await_candidate') OR "
                "(status = 'settled' AND candidate_slot_released_at IS NULL)"
            ),
        ),
        Index("ix_investigation_runs_incident_created", "incident_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    incident_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("incidents.id", ondelete="RESTRICT"),
        nullable=False,
    )
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    data_source_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(100), nullable=False)
    working_summary_policy_version: Mapped[str | None] = mapped_column(String(32))
    reflow_input_policy: Mapped[str | None] = mapped_column(String(32))
    evidence_history_policy: Mapped[str | None] = mapped_column(String(32))
    evidence_repeat_policy: Mapped[str | None] = mapped_column(String(32))
    evidence_read_policy: Mapped[str | None] = mapped_column(String(32))
    synthesis_outcome_policy: Mapped[str | None] = mapped_column(String(32))
    follow_up_scope_policy: Mapped[str | None] = mapped_column(String(32))
    summary_input_policy: Mapped[str | None] = mapped_column(String(32))
    coordination_input_policy: Mapped[str | None] = mapped_column(String(32))
    specialist_correction_policy: Mapped[str | None] = mapped_column(String(32))
    review_evidence_policy: Mapped[str | None] = mapped_column(String(32))
    repeat_read_hint_policy: Mapped[str | None] = mapped_column(String(32))
    context_policy_version: Mapped[str | None] = mapped_column(String(32))
    evidence_policy_version: Mapped[str | None] = mapped_column(String(40))
    observation_cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_budget: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model_budget: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    alert_title_view: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    workflow_version: Mapped[str] = mapped_column(String(16), nullable=False, server_default="v1")
    graph_version: Mapped[str | None] = mapped_column(String(64))
    coordination_policy_version: Mapped[str | None] = mapped_column(String(32))
    coordination_experience_policy_version: Mapped[str | None] = mapped_column(String(40))
    graph_thread_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    model_name: Mapped[str | None] = mapped_column(String(200))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    candidate_slot_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class WorkItemRow(Base):
    """由 Worker 使用租约领取的至少一次处理任务。"""

    __tablename__ = "work_items"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('run_single_agent_investigation', 'run_multi_agent_investigation')",
            name="ck_work_items_kind",
        ),
        CheckConstraint(f"status IN ({WORK_STATUS_SQL})", name="ck_work_items_status"),
        CheckConstraint(
            "attempt_count >= 0 AND max_attempts >= 1 AND attempt_count <= max_attempts",
            name="ck_work_items_attempts",
        ),
        CheckConstraint(
            "last_error IS NULL OR jsonb_typeof(last_error) = 'object'",
            name="ck_work_items_error_object",
        ),
        CheckConstraint(
            "trace_context IS NULL OR jsonb_typeof(trace_context) = 'object'",
            name="ck_work_items_trace_context_object",
        ),
        CheckConstraint(
            "(status = 'running' AND locked_by IS NOT NULL AND locked_until IS NOT NULL "
            "AND lease_token IS NOT NULL) OR "
            "(status <> 'running' AND locked_by IS NULL AND locked_until IS NULL "
            "AND lease_token IS NULL)",
            name="ck_work_items_lease_shape",
        ),
        CheckConstraint(
            "(status IN ('pending', 'running') AND completed_at IS NULL) OR "
            "(status IN ('completed', 'failed') AND completed_at IS NOT NULL)",
            name="ck_work_items_completion_shape",
        ),
        CheckConstraint(
            "status <> 'failed' OR last_error IS NOT NULL",
            name="ck_work_items_failure_shape",
        ),
        CheckConstraint("created_at <= updated_at", name="ck_work_items_time_order"),
        Index(
            "ix_work_items_pending_claim",
            "available_at",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "ix_work_items_expired_lease",
            "locked_until",
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    trace_context: Mapped[dict[str, str] | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InvestigationAttemptRow(Base):
    """每次租约领取对应的可结算尝试历史。"""

    __tablename__ = "investigation_attempts"
    __table_args__ = (
        UniqueConstraint("id", "investigation_run_id", name="uq_investigation_attempts_id_run"),
        CheckConstraint(
            f"status IN ({ATTEMPT_STATUS_SQL})",
            name="ck_investigation_attempts_status",
        ),
        CheckConstraint(
            "attempt_number >= 1",
            name="ck_investigation_attempts_number",
        ),
        CheckConstraint(
            "model_request_count >= 0 AND input_tokens >= 0 AND output_tokens >= 0 "
            "AND total_tokens = input_tokens + output_tokens",
            name="ck_investigation_attempts_usage",
        ),
        CheckConstraint(
            "usage_complete OR (NOT usage_complete AND estimated_cost_usd IS NULL)",
            name="ck_investigation_attempts_usage_complete",
        ),
        CheckConstraint(
            "(input_cost_per_million_usd IS NULL AND output_cost_per_million_usd IS NULL) OR "
            "(input_cost_per_million_usd IS NOT NULL "
            "AND output_cost_per_million_usd IS NOT NULL "
            "AND input_cost_per_million_usd >= 0 AND output_cost_per_million_usd >= 0)",
            name="ck_investigation_attempts_pricing_pair",
        ),
        CheckConstraint(
            "status IN ('running', 'lease_expired') OR "
            "(usage_complete AND input_cost_per_million_usd IS NOT NULL "
            "AND estimated_cost_usd >= 0) OR "
            "(input_cost_per_million_usd IS NULL AND estimated_cost_usd IS NULL) OR "
            "(NOT usage_complete AND estimated_cost_usd IS NULL)",
            name="ck_investigation_attempts_cost_shape",
        ),
        CheckConstraint(
            "status <> 'lease_expired' OR (NOT usage_complete AND estimated_cost_usd IS NULL)",
            name="ck_investigation_attempts_expired_usage",
        ),
        CheckConstraint(
            "(status = 'running' AND finished_at IS NULL AND duration_ms IS NULL "
            "AND will_retry IS NULL AND error_code IS NULL AND error_message IS NULL "
            "AND estimated_cost_usd IS NULL) OR "
            "(status IN ('succeeded', 'handed_off') AND finished_at IS NOT NULL "
            "AND duration_ms >= 0 "
            "AND will_retry = false AND error_code IS NULL AND error_message IS NULL) OR "
            "(status IN ('failed', 'lease_expired') AND finished_at IS NOT NULL "
            "AND duration_ms >= 0 AND will_retry IS NOT NULL "
            "AND error_code IS NOT NULL AND error_message IS NOT NULL)",
            name="ck_investigation_attempts_terminal_shape",
        ),
        CheckConstraint(
            "started_at <= lease_expires_at AND (finished_at IS NULL OR finished_at >= started_at)",
            name="ck_investigation_attempts_time_order",
        ),
        UniqueConstraint(
            "work_item_id",
            "attempt_number",
            name="uq_investigation_attempts_work_number",
        ),
        Index(
            "ix_investigation_attempts_run_number",
            "investigation_run_id",
            "attempt_number",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    work_item_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("work_items.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    lease_token: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        nullable=False,
        unique=True,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    worker_id: Mapped[str] = mapped_column(String(100), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(200))
    input_cost_per_million_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    output_cost_per_million_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    model_request_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    usage_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    will_retry: Mapped[bool | None] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(String(500))


class EvidenceItemRow(Base):
    """经过大小限制和结构化的只读调查证据。"""

    __tablename__ = "evidence_items"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('log', 'metric', 'change')",
            name="ck_evidence_items_kind",
        ),
        CheckConstraint(
            "jsonb_typeof(attributes) = 'object'",
            name="ck_evidence_items_attributes_object",
        ),
        CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_evidence_items_content_hash",
        ),
        UniqueConstraint(
            "investigation_run_id",
            "evidence_key",
            name="uq_evidence_items_run_key",
        ),
        UniqueConstraint(
            "investigation_run_id",
            "id",
            name="uq_evidence_items_run_id",
        ),
        Index(
            "ix_evidence_items_run_kind_observed",
            "investigation_run_id",
            "kind",
            text("observed_at DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    evidence_key: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    summary: Mapped[str] = mapped_column(String(500), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SpecialistReportRow(Base):
    """专业调查节点提交的结构化报告。"""

    __tablename__ = "specialist_reports"
    __table_args__ = (
        CheckConstraint(
            "specialist IN ('log', 'metric', 'change')",
            name="ck_specialist_reports_specialist",
        ),
        CheckConstraint(
            "jsonb_typeof(findings) = 'array' AND jsonb_array_length(findings) BETWEEN 1 AND 20",
            name="ck_specialist_reports_findings_array",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_specialist_reports_confidence",
        ),
        UniqueConstraint(
            "investigation_run_id",
            "specialist",
            name="uq_specialist_reports_run_specialist",
        ),
        UniqueConstraint(
            "investigation_run_id",
            "id",
            name="uq_specialist_reports_run_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    specialist: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    findings: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SpecialistReportEvidenceRow(Base):
    """在数据库层保证报告只能关联同一次调查的证据。"""

    __tablename__ = "specialist_report_evidence"
    __table_args__ = (
        ForeignKeyConstraint(
            ["investigation_run_id", "specialist_report_id"],
            ["specialist_reports.investigation_run_id", "specialist_reports.id"],
            ondelete="RESTRICT",
            name="fk_report_evidence_same_run_report",
        ),
        ForeignKeyConstraint(
            ["investigation_run_id", "evidence_item_id"],
            ["evidence_items.investigation_run_id", "evidence_items.id"],
            ondelete="RESTRICT",
            name="fk_report_evidence_same_run_item",
        ),
    )

    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
    )
    specialist_report_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
    )
    evidence_item_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
    )


class HypothesisRow(Base):
    """一次调查的主根因假设及确定性质疑状态。"""

    __tablename__ = "hypotheses"
    __table_args__ = (
        CheckConstraint(
            "root_cause IN ('release_500_regression', 'database_pool_misconfiguration', "
            "'redis_unavailable', 'undetermined')",
            name="ck_hypotheses_root_cause",
        ),
        CheckConstraint(
            "status IN ('supported', 'contested', 'insufficient_evidence')",
            name="ck_hypotheses_status",
        ),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1",
            name="ck_hypotheses_confidence",
        ),
        UniqueConstraint(
            "investigation_run_id",
            name="uq_hypotheses_run",
        ),
        UniqueConstraint(
            "investigation_run_id",
            "id",
            name="uq_hypotheses_run_id",
        ),
    )

    id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey("investigation_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    root_cause: Mapped[str] = mapped_column(String(64), nullable=False)
    statement: Mapped[str] = mapped_column(String(1000), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    challenge_summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class HypothesisEvidenceRow(Base):
    """证据对同一次调查主根因假设的支持、反驳或上下文关系。"""

    __tablename__ = "hypothesis_evidence"
    __table_args__ = (
        CheckConstraint(
            "relation IN ('supports', 'refutes', 'context')",
            name="ck_hypothesis_evidence_relation",
        ),
        ForeignKeyConstraint(
            ["investigation_run_id", "hypothesis_id"],
            ["hypotheses.investigation_run_id", "hypotheses.id"],
            ondelete="RESTRICT",
            name="fk_hypothesis_evidence_same_run_hypothesis",
        ),
        ForeignKeyConstraint(
            ["investigation_run_id", "evidence_item_id"],
            ["evidence_items.investigation_run_id", "evidence_items.id"],
            ondelete="RESTRICT",
            name="fk_hypothesis_evidence_same_run_item",
        ),
    )

    investigation_run_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
    )
    hypothesis_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
    )
    evidence_item_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        primary_key=True,
    )
    relation: Mapped[str] = mapped_column(String(16), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(100), nullable=False)
    rationale: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
