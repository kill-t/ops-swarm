"""固定新现场协调的任务键提示并保留旧调用重建。"""

from alembic import op

revision = "0111_coordination_role_keys"
down_revision = "0110_first_review_artifact_refs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN coordination_input_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_coordination_input_policy
      CHECK (coordination_input_policy IS NULL OR
        (coordination_input_policy IS NOT DISTINCT FROM 'coordination-role-keys-v1' AND
         workflow_version IS NOT DISTINCT FROM 'v3' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         data_source_mode IS NOT DISTINCT FROM 'live' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND
         evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1'));
    CREATE FUNCTION guard_coordination_input_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.coordination_input_policy IS DISTINCT FROM OLD.coordination_input_policy THEN
        RAISE EXCEPTION '运行创建后不能变更协调输入策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_coordination_input_policy_guard
      BEFORE UPDATE ON investigation_runs FOR EACH ROW
      EXECUTE FUNCTION guard_coordination_input_policy();

    CREATE FUNCTION guard_coordination_prompt_version() RETURNS trigger AS $$
    DECLARE policy TEXT; experience TEXT; expected_prompt TEXT;
      manifest_prompt TEXT := NEW.context_manifest->>'prompt_version';
      allocation_prompt TEXT := NEW.model_allocation->>'prompt_version';
    BEGIN
      IF NEW.operation <> 'coordinate' THEN RETURN NEW; END IF;
      SELECT coordination_input_policy, coordination_experience_policy_version
        INTO STRICT policy, experience FROM investigation_runs WHERE id=NEW.investigation_run_id;
      IF policy IS NOT NULL THEN
        expected_prompt := CASE WHEN experience IS NULL THEN 'coordination-role-key-plan-v1'
          ELSE 'coordination-experience-role-key-v1' END;
        IF manifest_prompt IS DISTINCT FROM expected_prompt
          OR allocation_prompt IS DISTINCT FROM expected_prompt THEN
          RAISE EXCEPTION '协调提示版本与运行固定策略不一致' USING ERRCODE='23514';
        END IF;
      ELSIF manifest_prompt IN (
          'coordination-role-key-plan-v1', 'coordination-experience-role-key-v1')
        OR allocation_prompt IN (
          'coordination-role-key-plan-v1', 'coordination-experience-role-key-v1')
      THEN
        RAISE EXCEPTION '协调提示版本与运行固定策略不一致' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_coordination_prompt_version_guard BEFORE INSERT OR UPDATE
      ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_coordination_prompt_version();
    """)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE coordination_input_policy IS NOT NULL) THEN
        RAISE EXCEPTION '不能删除已固定的协调输入策略';
      END IF;
    END $$;
    DROP TRIGGER investigation_calls_coordination_prompt_version_guard
      ON investigation_call_reservations;
    DROP FUNCTION guard_coordination_prompt_version();
    DROP TRIGGER investigation_runs_coordination_input_policy_guard ON investigation_runs;
    DROP FUNCTION guard_coordination_input_policy();
    ALTER TABLE investigation_runs DROP COLUMN coordination_input_policy;
    """)
