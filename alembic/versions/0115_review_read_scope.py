"""固定镜像引用首轮审查的阅读归属提示。"""

from alembic import op

revision = "0115_review_read_scope"
down_revision = "0114_root_deployment_refs"
branch_labels = None
depends_on = None

_ROOT_V1 = "'deployment-root-refs-v1'"
_ROOT_V2 = "'deployment-root-refs-v2'"
_POLICIES = f"('deployment-artifact-refs-v1', {_ROOT_V1})"
_EXTENDED_POLICIES = f"('deployment-artifact-refs-v1', {_ROOT_V1}, {_ROOT_V2})"
_PROMPT_V1 = "'hypothesis-review-artifact-refs-v1'"
_PROMPT_V2 = "'hypothesis-review-artifact-refs-v2'"
_BASE_REVIEW = "'hypothesis-review-projection-v1'"
_REVIEW_POLICY_CASE = f"CASE WHEN policy={_ROOT_V2} THEN {_PROMPT_V2} ELSE {_PROMPT_V1} END"
_OLD_REVIEW_SELECTION = f"""WHEN NEW.invocation_index=0 AND (SELECT review_evidence_policy
                  FROM investigation_runs
                  WHERE id=NEW.investigation_run_id) IN {_POLICIES}
                THEN {_PROMPT_V1}
                ELSE {_BASE_REVIEW} END"""
_NEW_REVIEW_SELECTION = f"""WHEN NEW.invocation_index=0 THEN (SELECT CASE
                  WHEN review_evidence_policy={_ROOT_V2} THEN {_PROMPT_V2}
                  WHEN review_evidence_policy IN {_POLICIES} THEN {_PROMPT_V1}
                  ELSE {_BASE_REVIEW} END FROM investigation_runs
                  WHERE id=NEW.investigation_run_id)
                ELSE {_BASE_REVIEW} END"""
_OLD_REVIEW_GUARD = f"""AND policy IN {_POLICIES}
              AND NEW.context_manifest->>'role_version'='independent-review-v1'
              AND NEW.context_manifest->>'prompt_version'={_PROMPT_V1}
              AND NEW.model_allocation->>'prompt_version'={_PROMPT_V1}"""
_NEW_REVIEW_GUARD = f"""AND policy IN {_EXTENDED_POLICIES}
              AND NEW.context_manifest->>'role_version'='independent-review-v1'
              AND NEW.context_manifest->>'prompt_version'=({_REVIEW_POLICY_CASE})
              AND NEW.model_allocation->>'prompt_version'=({_REVIEW_POLICY_CASE})"""
_OLD_SYNTHESIS_CHECK = (
    "OR NEW.model_allocation->>'prompt_version'='open-hypothesis-synthesis-artifact-refs-v1' THEN"
)
_NEW_PROMPT_CHECK = f"""OR NEW.context_manifest->>'prompt_version'={_PROMPT_V2}
          OR NEW.model_allocation->>'prompt_version'={_PROMPT_V2}
          {_OLD_SYNTHESIS_CHECK}"""


def _replace_guard(function: str, old: str, new: str) -> None:
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT := pg_get_functiondef('{function}()'::regprocedure);
    BEGIN
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
         <> length($old${old}$old$) THEN
        RAISE EXCEPTION '找不到唯一的阅读归属提示检查';
      END IF;
      EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def _configure(*, enabled: bool) -> None:
    policies = _EXTENDED_POLICIES if enabled else _POLICIES
    op.execute(f"""
    ALTER TABLE investigation_runs DROP CONSTRAINT ck_investigation_runs_review_evidence_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_review_evidence_policy
      CHECK (review_evidence_policy IS NULL OR
        (review_evidence_policy IN {policies}
         AND summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1'));
    """)
    for function, old, new in (
        (
            "guard_summary_projection_input",
            f"WHERE id=NEW.investigation_run_id)={_ROOT_V1}",
            f"WHERE id=NEW.investigation_run_id) IN ({_ROOT_V1}, {_ROOT_V2})",
        ),
        ("guard_summary_projection_input", _OLD_REVIEW_SELECTION, _NEW_REVIEW_SELECTION),
        (
            "guard_review_evidence_input",
            f"AND policy={_ROOT_V1}\n",
            f"AND policy IN ({_ROOT_V1}, {_ROOT_V2})\n",
        ),
        ("guard_review_evidence_input", _OLD_REVIEW_GUARD, _NEW_REVIEW_GUARD),
        ("guard_review_evidence_input", _OLD_SYNTHESIS_CHECK, _NEW_PROMPT_CHECK),
    ):
        _replace_guard(function, old if enabled else new, new if enabled else old)


def upgrade() -> None:
    _configure(enabled=True)


def downgrade() -> None:
    op.execute(f"""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE review_evidence_policy={_ROOT_V2}) THEN
        RAISE EXCEPTION '不能删除已固定的审查阅读归属策略';
      END IF;
    END $$;
    """)
    _configure(enabled=False)
