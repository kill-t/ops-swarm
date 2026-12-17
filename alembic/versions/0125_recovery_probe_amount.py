"""接收区分业务金额错误的新版恢复观测，保留历史样本。"""

from alembic import op

revision = "0125_recovery_probe_amount"
down_revision = "0124_synth_input_handoff"
branch_labels = None
depends_on = None

_OLD = """   AND body->>'source'='local-order-probe-v1'"""
_NEW = """   AND body->>'source' IN ('local-order-probe-v1','local-order-probe-v2')"""
_OLD_VALUE = (
    "     AND body->'value'='0'::jsonb AND body->>'order_id'='opsswarm-verification-probe') OR"
)
_NEW_VALUE = """     AND (body->'value'='0'::jsonb OR
       (body->>'source'='local-order-probe-v2' AND body->'value'='1'::jsonb))
     AND body->>'order_id'='opsswarm-verification-probe') OR"""


def _replace_guards(*, upgrade: bool) -> None:
    for function, old, new in (
        ("assert_recovery_sample(candidate_recovery_samples)", _OLD, _NEW),
        ("assert_recovery_sample(candidate_recovery_samples)", _OLD_VALUE, _NEW_VALUE),
        (
            "assert_recovery_result(candidate_recovery_results)",
            "coalesce(bool_or((observation->>'http_status')::integer>=500),FALSE)",
            "coalesce(bool_or(observation->'value'='1'::jsonb),FALSE)",
        ),
    ):
        before, after = (old, new) if upgrade else (new, old)
        op.execute(f"""
        DO $migration$
        DECLARE definition TEXT := pg_get_functiondef('{function}'::regprocedure);
        BEGIN
          IF length(definition)-length(replace(definition,$old${before}$old$, ''))
              <> length($old${before}$old$) THEN
            RAISE EXCEPTION '找不到唯一的恢复验证约束';
          END IF;
          EXECUTE replace(definition,$old${before}$old$,$new${after}$new$);
        END $migration$;
        """)


def upgrade() -> None:
    _replace_guards(upgrade=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE candidate_recovery_samples IN ACCESS EXCLUSIVE MODE;
    DO $migration$ BEGIN
      IF EXISTS (SELECT 1 FROM candidate_recovery_samples
                 WHERE observation->>'source'='local-order-probe-v2') THEN
        RAISE EXCEPTION '已有新版恢复样本，不能降级到旧校验规则';
      END IF;
    END $migration$;
    """)
    _replace_guards(upgrade=False)
