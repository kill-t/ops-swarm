"""固定审查句子出处提示，保留以原策略写入的输入。"""

from alembic import op

revision = "0123_review_claim_citations"
down_revision = "0122_alert_title_view"
branch_labels = None
depends_on = None

_POLICY = "'review-claim-citations-v1'"
_CHECK = "ck_investigation_runs_review_evidence_policy"
_POLICIES = (
    "'deployment-artifact-refs-v1', 'deployment-root-refs-v1', "
    "'deployment-root-refs-v2', 'review-summary-facts-v1'"
)
_REVIEW_CASE = "ELSE CASE NEW.context_manifest->>'role_version'"
_CITATION_CASE = f"""WHEN (SELECT review_evidence_policy FROM investigation_runs
              WHERE id=NEW.investigation_run_id)={_POLICY} THEN {_POLICY}
            {_REVIEW_CASE}"""
_LEGACY_GUARD = "IF NEW.context_manifest->>'version'='summary-projection-v1'"
_CITATION_GUARD = f"""{_LEGACY_GUARD}
            OR NEW.context_manifest->>'prompt_version'={_POLICY}
            OR NEW.model_allocation->>'prompt_version'={_POLICY}"""


def _configure(*, enabled: bool) -> None:
    policies = f"{_POLICIES}, {_POLICY}" if enabled else _POLICIES
    op.drop_constraint(_CHECK, "investigation_runs", type_="check")
    op.create_check_constraint(
        _CHECK,
        "investigation_runs",
        "review_evidence_policy IS NULL OR "
        f"(review_evidence_policy IN ({policies}) "
        "AND summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1')",
    )
    for previous, current in ((_REVIEW_CASE, _CITATION_CASE), (_LEGACY_GUARD, _CITATION_GUARD)):
        old, new = (previous, current) if enabled else (current, previous)
        op.execute(f"""
        DO $migration$
        DECLARE definition TEXT :=
          pg_get_functiondef('guard_summary_projection_input()'::regprocedure);
        BEGIN
          IF length(definition)-length(replace(definition,$old${old}$old$,''))
             <> length($old${old}$old$) THEN
            RAISE EXCEPTION '找不到唯一的审查出处迁移位置';
          END IF;
          EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
        END $migration$;
        """)


def upgrade() -> None:
    _configure(enabled=True)


def downgrade() -> None:
    op.execute("LOCK TABLE investigation_runs IN ACCESS EXCLUSIVE MODE")
    op.execute(f"""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE review_evidence_policy={_POLICY}) THEN
        RAISE EXCEPTION '不能删除已固定的审查出处策略';
      END IF;
    END $$;
    """)
    _configure(enabled=False)
