"""固定首轮综合及审查共享的部署证据视图。"""

from alembic import op

revision = "0114_root_deployment_refs"
down_revision = "0113_repeat_read_hint"
branch_labels = None
depends_on = None

_OLD_POLICY = "'deployment-artifact-refs-v1'"
_NEW_POLICY = "'deployment-root-refs-v1'"
_POLICIES = f"({_OLD_POLICY}, {_NEW_POLICY})"
_SYNTHESIS_PROMPT = "'open-hypothesis-synthesis-artifact-refs-v1'"
_REVIEW_PROMPT = "'hypothesis-review-artifact-refs-v1'"
_SYNTHESIS_CASE = "WHEN 'dynamic-synthesis-v1' THEN 'open-hypothesis-synthesis-projection-v1'"
_VERSIONED_SYNTHESIS = f"""WHEN 'dynamic-synthesis-v1' THEN CASE
                WHEN NEW.invocation_index=0 AND (SELECT review_evidence_policy
                  FROM investigation_runs
                  WHERE id=NEW.investigation_run_id)={_NEW_POLICY}
                THEN {_SYNTHESIS_PROMPT}
                ELSE 'open-hypothesis-synthesis-projection-v1' END"""
_REVIEW_CASE = f"WHERE id=NEW.investigation_run_id)={_OLD_POLICY}"
_VERSIONED_REVIEW = f"WHERE id=NEW.investigation_run_id) IN {_POLICIES}"
_REVIEW_GUARD = f"""NEW.operation='review' AND NEW.invocation_index=0
              AND policy={_OLD_POLICY}
              AND NEW.context_manifest->>'role_version'='independent-review-v1'
              AND NEW.context_manifest->>'prompt_version'={_REVIEW_PROMPT}
              AND NEW.model_allocation->>'prompt_version'={_REVIEW_PROMPT}"""
_SYNTHESIS_GUARD = f"""NEW.operation='synthesize' AND NEW.invocation_index=0
              AND policy={_NEW_POLICY}
              AND NEW.context_manifest->>'role_version'='dynamic-synthesis-v1'
              AND NEW.context_manifest->>'prompt_version'={_SYNTHESIS_PROMPT}
              AND NEW.model_allocation->>'prompt_version'={_SYNTHESIS_PROMPT}"""
_ROOT_GUARD = (
    "(("
    + _REVIEW_GUARD.replace(f"policy={_OLD_POLICY}", f"policy IN {_POLICIES}")
    + ") OR ("
    + _SYNTHESIS_GUARD
    + "))"
)
_OLD_ALLOCATION_CHECK = f"OR NEW.model_allocation->>'prompt_version'={_REVIEW_PROMPT} THEN"
_ROOT_ALLOCATION_CHECK = f"""OR NEW.model_allocation->>'prompt_version'={_REVIEW_PROMPT}
          OR NEW.context_manifest->>'prompt_version'={_SYNTHESIS_PROMPT}
          OR NEW.model_allocation->>'prompt_version'={_SYNTHESIS_PROMPT} THEN"""


def _replace_guard(function: str, old: str, new: str) -> None:
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT := pg_get_functiondef('{function}()'::regprocedure);
    BEGIN
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
         <> length($old${old}$old$) THEN
        RAISE EXCEPTION '找不到唯一的根阶段视图检查';
      END IF;
      EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def _configure_view(*, extended: bool) -> None:
    policy = (
        f"review_evidence_policy IN {_POLICIES}"
        if extended
        else f"review_evidence_policy IS NOT DISTINCT FROM {_OLD_POLICY}"
    )
    op.execute(f"""
    ALTER TABLE investigation_runs DROP CONSTRAINT ck_investigation_runs_review_evidence_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_review_evidence_policy
      CHECK (review_evidence_policy IS NULL OR
        ({policy} AND summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1'));
    """)
    for function, base, root in (
        ("guard_summary_projection_input", _SYNTHESIS_CASE, _VERSIONED_SYNTHESIS),
        ("guard_summary_projection_input", _REVIEW_CASE, _VERSIONED_REVIEW),
        ("guard_review_evidence_input", _REVIEW_GUARD, _ROOT_GUARD),
        ("guard_review_evidence_input", _OLD_ALLOCATION_CHECK, _ROOT_ALLOCATION_CHECK),
    ):
        _replace_guard(function, base if extended else root, root if extended else base)


def upgrade() -> None:
    _configure_view(extended=True)


def downgrade() -> None:
    op.execute(f"""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE review_evidence_policy={_NEW_POLICY}) THEN
        RAISE EXCEPTION '不能删除已固定的综合证据视图策略';
      END IF;
    END $$;
    """)
    _configure_view(extended=False)
