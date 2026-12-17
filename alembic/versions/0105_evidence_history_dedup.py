"""扩展不可变专业历史策略，保留旧输入并保护新引用审计。"""

from alembic import op

revision = "0105_evidence_history_dedup"
down_revision = "0104_evidence_repeat_admission"
branch_labels = None
depends_on = None


def _payload_constraint(*, dedup: bool) -> None:
    # 只改当前完整约束中的版本集合，不复制其他阶段的约束分支。
    old = "'evidence-history-input-v1'" if dedup else "'evidence-history-input-v2'::text, "
    new = "'evidence-history-input-v2'::text, 'evidence-history-input-v1'" if dedup else ""
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT;
    BEGIN
      SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
      WHERE conrelid='investigation_call_reservations'::regclass
        AND conname='ck_call_reservations_loop_payload';
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
        <> length($old${old}$old$) THEN
        RAISE EXCEPTION '历史去重迁移找不到唯一版本位置';
      END IF;
      ALTER TABLE investigation_call_reservations DROP CONSTRAINT ck_call_reservations_loop_payload;
      EXECUTE 'ALTER TABLE investigation_call_reservations ADD CONSTRAINT '
        ||'ck_call_reservations_loop_payload '||replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def _history_constraint(*, dedup: bool) -> None:
    policies = "'evidence-history-preview-v1'"
    if dedup:
        policies += ", 'evidence-history-dedup-v2'"
    op.execute(f"""
    ALTER TABLE investigation_runs DROP CONSTRAINT ck_investigation_runs_evidence_history_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_evidence_history_policy
      CHECK (evidence_history_policy IS NULL OR
        (evidence_history_policy IN ({policies}) AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1'));
    """)


def _history_guard(*, dedup: bool) -> None:
    inputs = "'evidence-history-input-v1'"
    policies = "'evidence-history-preview-v1'"
    mapping = "WHEN 'evidence-history-preview-v1' THEN 'evidence-history-input-v1'"
    if dedup:
        inputs += ", 'evidence-history-input-v2'"
        policies += ", 'evidence-history-dedup-v2'"
        mapping += " WHEN 'evidence-history-dedup-v2' THEN 'evidence-history-input-v2'"
    op.execute(f"""
    CREATE OR REPLACE FUNCTION guard_evidence_history_input() RETURNS trigger AS $$
    DECLARE policy TEXT; expected_input TEXT;
    BEGIN
      IF NEW.kind='model' AND NEW.operation IN
        ('analyze_log','analyze_metric','analyze_change') THEN
        SELECT evidence_history_policy INTO STRICT policy FROM investigation_runs
          WHERE id=NEW.investigation_run_id;
        expected_input := CASE policy {mapping} ELSE NULL END;
        IF policy IS NULL THEN
          IF COALESCE(NEW.model_input->>'version','') IN ({inputs})
            OR COALESCE(NEW.context_manifest->>'version','') IN ({policies})
            OR COALESCE(NEW.context_manifest->>'prompt_version','') IN ({policies})
            OR COALESCE(NEW.model_allocation->>'prompt_version','') IN ({policies}) THEN
            RAISE EXCEPTION '专业输入与运行固定历史策略不一致' USING ERRCODE='23514';
          END IF;
        ELSIF expected_input IS NULL
          OR NEW.model_input->>'version' IS DISTINCT FROM expected_input
          OR NEW.context_manifest->>'version' IS DISTINCT FROM policy
          OR NEW.context_manifest->>'prompt_version' IS DISTINCT FROM policy
          OR NEW.model_allocation->>'prompt_version' IS DISTINCT FROM policy THEN
          RAISE EXCEPTION '专业输入与运行固定历史策略不一致' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    """)


def upgrade() -> None:
    _history_constraint(dedup=True)
    _history_guard(dedup=True)
    _payload_constraint(dedup=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations
      IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs
          WHERE evidence_history_policy='evidence-history-dedup-v2')
        OR EXISTS (SELECT 1 FROM investigation_call_reservations
          WHERE model_input->>'version'='evidence-history-input-v2'
            OR context_manifest->>'version'='evidence-history-dedup-v2'
            OR context_manifest->>'prompt_version'='evidence-history-dedup-v2'
            OR model_allocation->>'prompt_version'='evidence-history-dedup-v2') THEN
        RAISE EXCEPTION '不能删除已固定的专业历史去重策略或输入审计';
      END IF;
    END $$;
    """)
    _history_guard(dedup=False)
    _history_constraint(dedup=False)
    _payload_constraint(dedup=False)
