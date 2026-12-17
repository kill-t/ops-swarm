"""固定专业历史预览策略，保留原工具事实与旧输入。"""

from alembic import op

revision = "0103_evidence_history_preview"
down_revision = "0102_reflow_summary_compaction"
branch_labels = None
depends_on = None


def _payload_constraint(*, preview: bool) -> None:
    # 在现行完整 CHECK 上追加版本，不复制各历史阶段的条件。
    old = "'runbook-loop-input-v1'" if preview else "'evidence-history-input-v1'::text, "
    new = "'evidence-history-input-v1'::text, 'runbook-loop-input-v1'" if preview else ""
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT;
    BEGIN
      SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
      WHERE conrelid='investigation_call_reservations'::regclass
        AND conname='ck_call_reservations_loop_payload';
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
        <> length($old${old}$old$) THEN
        RAISE EXCEPTION '历史预览迁移找不到唯一版本位置';
      END IF;
      ALTER TABLE investigation_call_reservations DROP CONSTRAINT ck_call_reservations_loop_payload;
      EXECUTE 'ALTER TABLE investigation_call_reservations ADD CONSTRAINT '
        ||'ck_call_reservations_loop_payload '||replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN evidence_history_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_evidence_history_policy
      CHECK (evidence_history_policy IS NULL OR
        (evidence_history_policy='evidence-history-preview-v1' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1'));
    CREATE FUNCTION guard_evidence_history_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.evidence_history_policy IS DISTINCT FROM OLD.evidence_history_policy THEN
        RAISE EXCEPTION '运行创建后不能变更专业历史策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_evidence_history_policy_guard BEFORE UPDATE
      ON investigation_runs FOR EACH ROW EXECUTE FUNCTION guard_evidence_history_policy();

    CREATE FUNCTION guard_evidence_history_input() RETURNS trigger AS $$
    DECLARE policy TEXT;
    BEGIN
      IF NEW.kind='model' AND NEW.operation IN
        ('analyze_log','analyze_metric','analyze_change') THEN
        SELECT evidence_history_policy INTO STRICT policy FROM investigation_runs
          WHERE id=NEW.investigation_run_id;
        IF (policy IS NOT NULL) IS DISTINCT FROM
          (COALESCE(NEW.model_input->>'version','')='evidence-history-input-v1')
          OR (policy IS NOT NULL) IS DISTINCT FROM
            (COALESCE(NEW.context_manifest->>'version','')='evidence-history-preview-v1')
          OR (policy IS NOT NULL) IS DISTINCT FROM
            (COALESCE(NEW.context_manifest->>'prompt_version','')='evidence-history-preview-v1')
          OR (policy IS NOT NULL) IS DISTINCT FROM
            (COALESCE(NEW.model_allocation->>'prompt_version','')='evidence-history-preview-v1')
          THEN
          RAISE EXCEPTION '专业输入与运行固定历史策略不一致' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_evidence_history_input_guard BEFORE INSERT OR UPDATE
      ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_evidence_history_input();
    """)
    _payload_constraint(preview=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations
      IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE evidence_history_policy IS NOT NULL)
        OR EXISTS (SELECT 1 FROM investigation_call_reservations
          WHERE model_input->>'version'='evidence-history-input-v1') THEN
        RAISE EXCEPTION '不能删除已固定的专业历史策略或输入审计';
      END IF;
    END $$;
    DROP TRIGGER investigation_calls_evidence_history_input_guard
      ON investigation_call_reservations;
    DROP FUNCTION guard_evidence_history_input();
    DROP TRIGGER investigation_runs_evidence_history_policy_guard ON investigation_runs;
    DROP FUNCTION guard_evidence_history_policy();
    ALTER TABLE investigation_runs DROP COLUMN evidence_history_policy;
    """)
    _payload_constraint(preview=False)
