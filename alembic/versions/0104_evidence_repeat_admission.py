"""固定不可变证据重复准入策略，并在原父锁内复核新读取。"""

from alembic import op

revision = "0104_evidence_repeat_admission"
down_revision = "0103_evidence_history_preview"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN evidence_repeat_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_evidence_repeat_policy
      CHECK (evidence_repeat_policy IS NULL OR
        (evidence_repeat_policy='evidence-repeat-v1' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1'));
    CREATE FUNCTION guard_evidence_repeat_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.evidence_repeat_policy IS DISTINCT FROM OLD.evidence_repeat_policy THEN
        RAISE EXCEPTION '运行创建后不能变更证据重复策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_evidence_repeat_policy_guard BEFORE UPDATE
      ON investigation_runs FOR EACH ROW EXECUTE FUNCTION guard_evidence_repeat_policy();

    CREATE FUNCTION guard_evidence_repeat_admission() RETURNS trigger AS $$
    DECLARE policy TEXT; previous_policy TEXT;
    BEGIN
      SELECT evidence_repeat_policy INTO STRICT policy FROM investigation_runs
        WHERE id=NEW.investigation_run_id;
      IF TG_OP='UPDATE' THEN
        SELECT evidence_repeat_policy INTO STRICT previous_policy FROM investigation_runs
          WHERE id=OLD.investigation_run_id;
        IF (policy IS NOT NULL OR previous_policy IS NOT NULL) AND
          ROW(NEW.investigation_run_id,NEW.task_id,NEW.task_attempt_id,
              NEW.kind,NEW.operation,NEW.tool_request) IS DISTINCT FROM
          ROW(OLD.investigation_run_id,OLD.task_id,OLD.task_attempt_id,
              OLD.kind,OLD.operation,OLD.tool_request) THEN
          RAISE EXCEPTION '固定重复策略的调用准入身份不能修改' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
      END IF;
      IF policy IS NULL OR NEW.kind<>'tool' OR NEW.operation NOT IN
        ('read_log_evidence','read_metric_evidence','read_change_evidence') THEN
        RETURN NEW;
      END IF;
      -- 与应用预留使用同一父锁；不同连接的并发插入不能各自看到旧计数。
      PERFORM 1 FROM work_items WHERE investigation_run_id=NEW.investigation_run_id
        FOR UPDATE;
      IF (SELECT count(*) FROM investigation_call_reservations c
        WHERE c.investigation_run_id=NEW.investigation_run_id
          AND c.task_id=NEW.task_id AND c.task_attempt_id=NEW.task_attempt_id
          AND c.kind='tool' AND c.operation IN
            ('read_log_evidence','read_metric_evidence','read_change_evidence')
          AND c.tool_request->'arguments'->>'evidence_id'=
              NEW.tool_request->'arguments'->>'evidence_id'
          AND c.tool_request->'arguments'->>'snapshot_sha256'=
              NEW.tool_request->'arguments'->>'snapshot_sha256') >= 3 THEN
        RAISE EXCEPTION '同一尝试的相同证据读取已达三次上限'
          USING ERRCODE='23514', CONSTRAINT='ck_evidence_read_repeat_limit';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_evidence_repeat_admission_guard BEFORE INSERT OR UPDATE
      ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_evidence_repeat_admission();
    """)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations
      IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE evidence_repeat_policy IS NOT NULL) THEN
        RAISE EXCEPTION '不能删除已固定的证据重复策略';
      END IF;
    END $$;
    DROP TRIGGER investigation_calls_evidence_repeat_admission_guard
      ON investigation_call_reservations;
    DROP FUNCTION guard_evidence_repeat_admission();
    DROP TRIGGER investigation_runs_evidence_repeat_policy_guard ON investigation_runs;
    DROP FUNCTION guard_evidence_repeat_policy();
    ALTER TABLE investigation_runs DROP COLUMN evidence_repeat_policy;
    """)
