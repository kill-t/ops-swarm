"""冻结现场重复读取提醒并保护已有审计来源。"""

from alembic import op

revision = "0113_repeat_read_hint"
down_revision = "0112_single_tool_correction"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN repeat_read_hint_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_repeat_read_hint_policy
      CHECK (repeat_read_hint_policy IS NULL OR
        (repeat_read_hint_policy IS NOT DISTINCT FROM 'repeat-read-hint-v1' AND
         workflow_version IS NOT DISTINCT FROM 'v3' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         data_source_mode IS NOT DISTINCT FROM 'live' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND
         evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' AND
         evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2' AND
         evidence_repeat_policy IS NOT DISTINCT FROM
           CASE WHEN evidence_read_policy IS NULL THEN 'evidence-repeat-v1'
                ELSE 'evidence-repeat-page-v2' END));
    CREATE FUNCTION guard_repeat_read_hint_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.repeat_read_hint_policy IS DISTINCT FROM OLD.repeat_read_hint_policy THEN
        RAISE EXCEPTION '运行创建后不能变更重复读取提醒策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_repeat_read_hint_policy_guard
      BEFORE UPDATE ON investigation_runs FOR EACH ROW
      EXECUTE FUNCTION guard_repeat_read_hint_policy();

    CREATE FUNCTION guard_repeat_read_notice() RETURNS trigger AS $$
    BEGIN
      IF NEW.context_manifest ? 'repeat_read_notice' AND (
        NEW.operation NOT IN ('analyze_log', 'analyze_metric', 'analyze_change')
        OR NOT EXISTS (SELECT 1 FROM investigation_runs WHERE id=NEW.investigation_run_id
          AND repeat_read_hint_policy = 'repeat-read-hint-v1')
      ) THEN
        RAISE EXCEPTION '重复读取提醒与运行固定策略不一致' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_repeat_read_notice_guard
      BEFORE INSERT OR UPDATE ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_repeat_read_notice();
    """)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE repeat_read_hint_policy IS NOT NULL) THEN
        RAISE EXCEPTION '不能删除已固定的重复读取提醒策略';
      END IF;
    END $$;
    DROP TRIGGER investigation_calls_repeat_read_notice_guard ON investigation_call_reservations;
    DROP FUNCTION guard_repeat_read_notice();
    DROP TRIGGER investigation_runs_repeat_read_hint_policy_guard ON investigation_runs;
    DROP FUNCTION guard_repeat_read_hint_policy();
    ALTER TABLE investigation_runs DROP COLUMN repeat_read_hint_policy;
    """)
