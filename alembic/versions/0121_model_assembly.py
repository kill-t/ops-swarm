"""为现场模型调用原预留记录不可改写的装配诊断。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0121_model_assembly"
down_revision = "0120_reported_usage_details"
branch_labels = None
depends_on = None

_TABLE = "investigation_call_reservations"
_CHECK = "ck_call_reservations_model_assembly"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("model_assembly", JSONB(none_as_null=True)))
    op.create_check_constraint(
        _CHECK,
        _TABLE,
        "model_assembly IS NULL OR (kind = 'model' AND model_input IS NOT NULL AND "
        "jsonb_typeof(model_assembly) = 'object' AND octet_length(model_assembly::text) <= 4096 "
        "AND (model_assembly ->> 'version') IS NOT DISTINCT FROM 'model-assembly-v1')",
    )
    op.execute("""
    CREATE FUNCTION guard_call_model_assembly() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.model_assembly IS DISTINCT FROM OLD.model_assembly THEN
        RAISE EXCEPTION '模型装配只能随原调用预留追加';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER call_model_assembly_guard
    BEFORE UPDATE OF model_assembly ON investigation_call_reservations
    FOR EACH ROW EXECUTE FUNCTION guard_call_model_assembly();
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE investigation_call_reservations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (
        SELECT 1 FROM investigation_call_reservations WHERE model_assembly IS NOT NULL
      ) THEN
        RAISE EXCEPTION '已有模型装配记录，降级会丢失记录';
      END IF;
    END $$;
    """)
    op.execute("DROP TRIGGER call_model_assembly_guard ON investigation_call_reservations")
    op.execute("DROP FUNCTION guard_call_model_assembly()")
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.drop_column(_TABLE, "model_assembly")
