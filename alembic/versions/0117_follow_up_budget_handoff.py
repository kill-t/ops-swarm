"""允许保存带预算原因的确定性补查交接。"""

from alembic import op

revision = "0117_follow_up_budget_handoff"
down_revision = "0116_report_tool_correction"
branch_labels = None
depends_on = None

_TABLE = "investigation_hypothesis_review_routes"
_CONSTRAINT = "ck_hypothesis_review_routes_contract"
_V1 = "deterministic-review-routing-v1"
_V2 = "deterministic-review-routing-budget-v2"


def _configure(*, budget_handoff: bool) -> None:
    rule = f"COALESCE(decision ->> 'rule_version', '') = '{_V1}'"
    if budget_handoff:
        rule = (
            f"COALESCE(decision ->> 'rule_version', '') IN ('{_V1}', '{_V2}') AND "
            f"(COALESCE(decision ->> 'rule_version', '') <> '{_V2}' OR "
            "(COALESCE(decision ->> 'route', '') = 'await_human' AND "
            "COALESCE(decision -> 'reason_codes' ? 'follow_up_budget_insufficient', false)))"
        )
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        _TABLE,
        "version = 'review-routing-v1' AND status = 'recorded' AND "
        "COALESCE(decision ->> 'version', '') = version AND "
        "COALESCE(decision ->> 'status', '') = status AND "
        f"{rule} AND COALESCE(decision ->> 'route', '') IN "
        "('follow_up', 'await_human', 'candidate_evaluation')",
    )


def upgrade() -> None:
    _configure(budget_handoff=True)


def downgrade() -> None:
    # 有新路由时旧约束会拒绝降级，事务保留原约束和审计记录。
    _configure(budget_handoff=False)
