"""冻结新现场调查的告警标题投影。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0122_alert_title_view"
down_revision = "0121_model_assembly"
branch_labels = None
depends_on = None

_TABLE = "investigation_runs"
_CHECK = "ck_investigation_runs_alert_title_view"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("alert_title_view", JSONB(none_as_null=True)))
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        "alert_title_view IS NULL OR ("
        "graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND "
        "jsonb_typeof(alert_title_view) = 'object' AND "
        "octet_length(alert_title_view::text) <= 2048 AND "
        "(alert_title_view ->> 'version') IS NOT DISTINCT FROM 'alert-title-view-v1')",
    )
    op.execute("""
    CREATE FUNCTION guard_alert_title_view() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.alert_title_view IS DISTINCT FROM OLD.alert_title_view THEN
        RAISE EXCEPTION '调查告警标题投影不可改写';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER investigation_runs_alert_title_view_guard
    BEFORE UPDATE OF alert_title_view ON investigation_runs
    FOR EACH ROW EXECUTE FUNCTION guard_alert_title_view();
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE investigation_runs IN ACCESS EXCLUSIVE MODE")
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE alert_title_view IS NOT NULL) THEN
        RAISE EXCEPTION '已有告警标题投影，降级会丢失记录';
      END IF;
    END $$;
    """)
    op.execute("DROP TRIGGER investigation_runs_alert_title_view_guard ON investigation_runs")
    op.execute("DROP FUNCTION guard_alert_title_view()")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "alert_title_view")
