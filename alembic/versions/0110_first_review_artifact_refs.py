"""固定首轮审查证据视图策略并保护新旧调用审计。"""

from alembic import op

revision = "0110_first_review_artifact_refs"
down_revision = "0109_review_artifact_refs"
branch_labels = None
depends_on = None

_FIRST = "WHEN 'independent-review-v1' THEN 'hypothesis-review-projection-v1'"
_VERSIONED_FIRST = """WHEN 'independent-review-v1' THEN CASE
                WHEN NEW.invocation_index=0 AND (SELECT review_evidence_policy
                  FROM investigation_runs
                  WHERE id=NEW.investigation_run_id)='deployment-artifact-refs-v1'
                THEN 'hypothesis-review-artifact-refs-v1'
                ELSE 'hypothesis-review-projection-v1' END"""


def _replace_review_prompt(old: str, new: str) -> None:
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT := pg_get_functiondef('guard_summary_projection_input()'::regprocedure);
    BEGIN
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
         <> length($old${old}$old$) THEN
        RAISE EXCEPTION '找不到唯一首轮审查提示检查';
      END IF;
      EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN review_evidence_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_review_evidence_policy
      CHECK (review_evidence_policy IS NULL OR
        (review_evidence_policy IS NOT DISTINCT FROM 'deployment-artifact-refs-v1' AND
        summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1'));
    CREATE FUNCTION guard_review_evidence_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.review_evidence_policy IS DISTINCT FROM OLD.review_evidence_policy THEN
        RAISE EXCEPTION '运行创建后不能变更审查证据视图策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_review_evidence_policy_guard
      BEFORE UPDATE ON investigation_runs FOR EACH ROW
      EXECUTE FUNCTION guard_review_evidence_policy();

    CREATE FUNCTION guard_review_evidence_input() RETURNS trigger AS $$
    DECLARE policy TEXT; body JSONB;
    BEGIN
      IF NEW.kind='model' AND NEW.operation IN ('review','synthesize') THEN
        body:=(NEW.model_input#>>'{messages,1,content}')::jsonb;
        IF body ? 'evidence_view'
          OR NEW.context_manifest->>'prompt_version'='hypothesis-review-artifact-refs-v1'
          OR NEW.model_allocation->>'prompt_version'='hypothesis-review-artifact-refs-v1' THEN
          SELECT review_evidence_policy INTO STRICT policy FROM investigation_runs
            WHERE id=NEW.investigation_run_id;
          IF (NEW.operation='review' AND NEW.invocation_index=0
              AND policy='deployment-artifact-refs-v1'
              AND NEW.context_manifest->>'role_version'='independent-review-v1'
              AND NEW.context_manifest->>'prompt_version'='hypothesis-review-artifact-refs-v1'
              AND NEW.model_allocation->>'prompt_version'='hypothesis-review-artifact-refs-v1'
              AND (NOT (body ? 'evidence_view')
                OR body->'evidence_view'='"deployment-artifact-refs-v1"'::jsonb)) IS NOT TRUE THEN
            RAISE EXCEPTION '首轮审查输入与运行固定证据视图策略不一致' USING ERRCODE='23514';
          END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_review_evidence_input_guard BEFORE INSERT OR UPDATE
      ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_review_evidence_input();
    """)
    _replace_review_prompt(_FIRST, _VERSIONED_FIRST)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE review_evidence_policy IS NOT NULL) THEN
        RAISE EXCEPTION '不能删除已固定的审查证据视图策略';
      END IF;
    END $$;
    """)
    _replace_review_prompt(_VERSIONED_FIRST, _FIRST)
    op.execute("""
    DROP TRIGGER investigation_calls_review_evidence_input_guard ON investigation_call_reservations;
    DROP FUNCTION guard_review_evidence_input();
    DROP TRIGGER investigation_runs_review_evidence_policy_guard ON investigation_runs;
    DROP FUNCTION guard_review_evidence_policy();
    ALTER TABLE investigation_runs DROP COLUMN review_evidence_policy;
    """)
