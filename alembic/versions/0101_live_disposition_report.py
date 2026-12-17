"""允许冻结现场候选处置复盘，保留旧版不可变报告。"""

from alembic import op

revision = "0101_live_disposition_report"
down_revision = "0100_reflow_input_projection"
branch_labels = None
depends_on = None

_CONSTRAINT = "ck_incident_reports_schema_version"


def upgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "incident_reports", type_="check")
    op.create_check_constraint(
        _CONSTRAINT,
        "incident_reports",
        "schema_version IN ('incident-report.v1', 'incident-report.v2')",
    )


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "incident_reports", type_="check")
    # 已存在新版事实时，由数据库拒绝降级并回滚事务。
    op.create_check_constraint(
        _CONSTRAINT, "incident_reports", "schema_version = 'incident-report.v1'"
    )
