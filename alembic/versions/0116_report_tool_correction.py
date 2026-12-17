"""固定专业报告参数纠正，并与原多读纠正共用每任务唯一防线。"""

from alembic import op

revision = "0116_report_tool_correction"
down_revision = "0115_review_read_scope"
branch_labels = None
depends_on = None

_V1 = "single-tool-correction-v1"
_V2 = "single-tool-correction-v2"
_READ = "parallel_evidence_reads"
_REPORT = "malformed_specialist_report"


def _configure(*, enabled: bool) -> None:
    policies = f"('{_V1}', '{_V2}')" if enabled else f"('{_V1}')"
    codes = f"('{_READ}', '{_REPORT}')" if enabled else f"('{_READ}')"
    old_name = "specialist_correction" if not enabled else "parallel_reads"
    new_name = "specialist_correction" if enabled else "parallel_reads"
    policy_check = (
        f"AND (NEW.error_code = '{_READ}' OR specialist_correction_policy = '{_V2}')"
        if enabled
        else ""
    )
    op.execute(f"""
    ALTER TABLE investigation_runs
      DROP CONSTRAINT ck_investigation_runs_specialist_correction_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_specialist_correction_policy
      CHECK (specialist_correction_policy IS NULL OR
        (specialist_correction_policy IN {policies} AND
         workflow_version IS NOT DISTINCT FROM 'v3' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         data_source_mode IS NOT DISTINCT FROM 'live' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND
         evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' AND
         evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2'));

    DROP INDEX uq_call_reservations_{old_name}_per_task;
    ALTER TABLE investigation_call_reservations DROP CONSTRAINT ck_call_reservations_{old_name};
    ALTER TABLE investigation_call_reservations ADD CONSTRAINT ck_call_reservations_{new_name}
      CHECK (error_code IS NULL OR error_code NOT IN {codes} OR
        (status = 'failed' AND kind = 'model' AND
         operation IN ('analyze_log', 'analyze_metric', 'analyze_change') AND
         task_id IS NOT NULL AND task_attempt_id IS NOT NULL AND
         model_input IS NOT NULL AND call_result IS NULL AND tool_request IS NULL));
    CREATE UNIQUE INDEX uq_call_reservations_{new_name}_per_task
      ON investigation_call_reservations (task_id) WHERE error_code IN {codes};

    CREATE OR REPLACE FUNCTION guard_specialist_correction_error() RETURNS trigger AS $$
    BEGIN
      IF NEW.error_code IN {codes} AND NOT EXISTS (
        SELECT 1 FROM investigation_runs WHERE id = NEW.investigation_run_id
          AND specialist_correction_policy IN {policies}
          {policy_check}
      ) THEN
        RAISE EXCEPTION '未启用对应的专业纠正策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    """)


def upgrade() -> None:
    _configure(enabled=True)


def downgrade() -> None:
    op.execute(f"""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE specialist_correction_policy = '{_V2}') THEN
        RAISE EXCEPTION '不能删除已固定的专业报告纠正策略';
      END IF;
    END $$;
    """)
    _configure(enabled=False)
