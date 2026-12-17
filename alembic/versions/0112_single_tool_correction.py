"""固定现场专业单工具纠正并保护失败调用。"""

from alembic import op

revision = "0112_single_tool_correction"
down_revision = "0111_coordination_role_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN specialist_correction_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_specialist_correction_policy
      CHECK (specialist_correction_policy IS NULL OR
        (specialist_correction_policy IS NOT DISTINCT FROM 'single-tool-correction-v1' AND
         workflow_version IS NOT DISTINCT FROM 'v3' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         data_source_mode IS NOT DISTINCT FROM 'live' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND
         evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' AND
         evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2'));
    CREATE FUNCTION guard_specialist_correction_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.specialist_correction_policy IS DISTINCT FROM OLD.specialist_correction_policy THEN
        RAISE EXCEPTION '运行创建后不能变更专业纠正策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_specialist_correction_policy_guard
      BEFORE UPDATE ON investigation_runs FOR EACH ROW
      EXECUTE FUNCTION guard_specialist_correction_policy();

    ALTER TABLE investigation_call_reservations ADD CONSTRAINT ck_call_reservations_parallel_reads
      CHECK (error_code IS DISTINCT FROM 'parallel_evidence_reads' OR
        (status = 'failed' AND kind = 'model' AND
         operation IN ('analyze_log', 'analyze_metric', 'analyze_change') AND
         task_id IS NOT NULL AND task_attempt_id IS NOT NULL AND
         model_input IS NOT NULL AND call_result IS NULL AND tool_request IS NULL));
    CREATE UNIQUE INDEX uq_call_reservations_parallel_reads_per_task
      ON investigation_call_reservations (task_id) WHERE error_code = 'parallel_evidence_reads';
    CREATE FUNCTION guard_specialist_correction_error() RETURNS trigger AS $$
    BEGIN
      IF NEW.error_code = 'parallel_evidence_reads' AND NOT EXISTS (
        SELECT 1 FROM investigation_runs WHERE id=NEW.investigation_run_id
          AND specialist_correction_policy = 'single-tool-correction-v1'
      ) THEN
        RAISE EXCEPTION '未启用专业单工具纠正策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_specialist_correction_error_guard
      BEFORE INSERT OR UPDATE ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_specialist_correction_error();
    """)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs
          WHERE specialist_correction_policy IS NOT NULL) THEN
        RAISE EXCEPTION '不能删除已固定的专业纠正策略';
      END IF;
    END $$;
    DROP TRIGGER investigation_calls_specialist_correction_error_guard
      ON investigation_call_reservations;
    DROP FUNCTION guard_specialist_correction_error();
    DROP INDEX uq_call_reservations_parallel_reads_per_task;
    ALTER TABLE investigation_call_reservations DROP CONSTRAINT ck_call_reservations_parallel_reads;
    DROP TRIGGER investigation_runs_specialist_correction_policy_guard ON investigation_runs;
    DROP FUNCTION guard_specialist_correction_policy();
    ALTER TABLE investigation_runs DROP COLUMN specialist_correction_policy;
    """)
