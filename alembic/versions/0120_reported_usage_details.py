"""保存模型供应商细分并保持已有预算三字段契约。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID

from alembic import op

revision = "0120_reported_usage_details"
down_revision = "0119_unreviewed_budget_handoff"
branch_labels = None
depends_on = None

_TABLE = "investigation_reported_usage_details"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("call_id", UUID(as_uuid=True), primary_key=True),
        sa.Column("cache_read_input_tokens", sa.Integer()),
        sa.Column("cache_miss_input_tokens", sa.Integer()),
        sa.Column("cache_write_input_tokens", sa.Integer()),
        sa.Column("reasoning_output_tokens", sa.Integer()),
        sa.ForeignKeyConstraint(
            ["call_id"], ["investigation_call_reservations.id"], ondelete="RESTRICT"
        ),
        sa.CheckConstraint(
            "num_nonnulls(cache_read_input_tokens, cache_miss_input_tokens, "
            "cache_write_input_tokens, reasoning_output_tokens) >= 1 AND "
            "(cache_read_input_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE AND "
            "(cache_miss_input_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE AND "
            "(cache_write_input_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE AND "
            "(reasoning_output_tokens BETWEEN 0 AND 1000000000) IS NOT FALSE",
            name="ck_reported_usage_details_counts",
        ),
    )
    op.execute("""
    CREATE FUNCTION guard_reported_usage_details() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE
      inputs bigint;
      outputs bigint;
    BEGIN
      IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION '供应商用量细分只能追加';
      END IF;
      SELECT (model_usage->>'input_tokens')::bigint,
             (model_usage->>'output_tokens')::bigint INTO inputs, outputs
      FROM investigation_call_reservations
      WHERE id=NEW.call_id AND kind='model' AND status<>'reserved';
      IF inputs IS NULL OR outputs IS NULL
         OR NEW.cache_read_input_tokens > inputs
         OR NEW.cache_miss_input_tokens > inputs
         OR NEW.cache_write_input_tokens > inputs
         OR NEW.reasoning_output_tokens > outputs
         OR NEW.cache_read_input_tokens + NEW.cache_miss_input_tokens <> inputs
      THEN
        RAISE EXCEPTION '供应商用量细分与已结算用量不一致';
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER reported_usage_details_guard
    BEFORE INSERT OR UPDATE OR DELETE ON investigation_reported_usage_details
    FOR EACH ROW EXECUTE FUNCTION guard_reported_usage_details();
    """)


def downgrade() -> None:
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_reported_usage_details) THEN
        RAISE EXCEPTION '已有供应商用量细分，降级会丢失记录';
      END IF;
    END $$;
    """)
    op.drop_table(_TABLE)
    op.execute("DROP FUNCTION guard_reported_usage_details()")
