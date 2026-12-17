"""允许第二轮材料齐备且无二审额度时持久交接。"""

import sqlalchemy as sa

from alembic import op

revision = "0119_unreviewed_budget_handoff"
down_revision = "0118_review_summary_facts"
branch_labels = None
depends_on = None

_TABLE = "investigation_terminal_handoffs"
_VERSION = "ck_terminal_handoffs_version"
_FOREIGN_KEY = "fk_terminal_handoffs_unreviewed_hypothesis"
_OLD_CHECK = "version = 'terminal-handoff-v1'"
_NEW_CHECK = (
    f"({_OLD_CHECK} AND unreviewed_round_id IS NULL AND unreviewed_hypothesis_id IS NULL) OR "
    "(version = 'terminal-handoff-budget-v2' AND destination = 'await_human' "
    "AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NOT NULL)"
)
_ROUTE = "OR (route.decision ->> 'route') IS DISTINCT FROM NEW.destination"
_BUDGET_ROUTE = (
    "OR (NEW.version='terminal-handoff-v1' "
    "AND (route.decision ->> 'route') IS DISTINCT FROM NEW.destination)"
)
_ROUND = """  SELECT * INTO source_round FROM investigation_rounds
    WHERE id = route.round_id AND investigation_run_id = NEW.investigation_run_id;"""
_BUDGET_ROUND = """  IF NEW.version='terminal-handoff-budget-v2' THEN
    IF (run.graph_version='dynamic-investigation-graph-v16'
        AND route.decision->>'route'='follow_up'
        AND route.decision->>'round_number'='1'
        AND (SELECT count(*) FROM investigation_call_reservations
             WHERE investigation_run_id=run.id AND kind='model')
            >= (run.call_budget->>'max_model_calls')::integer
        AND NOT EXISTS (
          SELECT 1 FROM investigation_call_reservations WHERE investigation_run_id=run.id
            AND operation='review' AND invocation_index=1
        )
        AND EXISTS (
          SELECT 1 FROM investigation_rounds r
          JOIN investigation_coordination_plans p ON p.round_id=r.id
          JOIN investigation_open_hypotheses h ON h.round_id=r.id
          WHERE r.id=NEW.unreviewed_round_id AND r.investigation_run_id=run.id
            AND r.round_number=2 AND r.status='completed'
            AND p.investigation_run_id=run.id AND p.source_review_route_id=route.id
            AND h.id=NEW.unreviewed_hypothesis_id AND h.investigation_run_id=run.id
            AND h.created_at BETWEEN r.completed_at AND NEW.created_at
        )) IS NOT TRUE THEN
      RAISE EXCEPTION '预算交接需要已完成的第二轮综合及确实用尽的二审额度';
    END IF;
  END IF;
  SELECT * INTO source_round FROM investigation_rounds
    WHERE id = COALESCE(NEW.unreviewed_round_id, route.round_id)
      AND investigation_run_id = NEW.investigation_run_id;"""
_SOURCE_TIME = "OR source_round.completed_at > route.created_at"
_BUDGET_SOURCE_TIME = (
    "OR (NEW.version='terminal-handoff-v1' AND source_round.completed_at > route.created_at)"
)
_PREPARE = "OR handoff.id IS NULL OR handoff.destination<>'await_human'"
_PREPARE_V1 = _PREPARE + " OR handoff.version<>'terminal-handoff-v1'"
_CANDIDATE = "(job.source->'handoff')-'created_at'=to_jsonb(handoff)-'created_at'"
_CANDIDATE_V1 = (
    "handoff.version='terminal-handoff-v1' AND (job.source->'handoff')-'created_at'="
    "to_jsonb(handoff)-ARRAY['created_at','unreviewed_round_id','unreviewed_hypothesis_id']"
)


def _configure(*, expanded: bool) -> None:
    for function, old, new in (
        ("validate_terminal_handoff_insert()", _ROUTE, _BUDGET_ROUTE),
        ("validate_terminal_handoff_insert()", _ROUND, _BUDGET_ROUND),
        ("validate_terminal_handoff_insert()", _SOURCE_TIME, _BUDGET_SOURCE_TIME),
        ("guard_human_preparation_job()", _PREPARE, _PREPARE_V1),
        (
            "assert_candidate_source(investigation_candidate_evaluation_jobs,boolean)",
            _CANDIDATE,
            _CANDIDATE_V1,
        ),
    ):
        before, after = (old, new) if expanded else (new, old)
        op.execute(f"""
        DO $migration$
        DECLARE definition TEXT := pg_get_functiondef('{function}'::regprocedure);
        BEGIN
          IF length(definition)-length(replace(definition,$old${before}$old$,''))
             <> length($old${before}$old$) THEN
            RAISE EXCEPTION '找不到唯一的终端预算交接约束';
          END IF;
          EXECUTE replace(definition,$old${before}$old$,$new${after}$new$);
        END $migration$;
        """)
    op.drop_constraint(_VERSION, _TABLE, type_="check")
    op.create_check_constraint(_VERSION, _TABLE, _NEW_CHECK if expanded else _OLD_CHECK)


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("unreviewed_round_id", sa.Uuid()))
    op.add_column(_TABLE, sa.Column("unreviewed_hypothesis_id", sa.Uuid()))
    op.create_foreign_key(
        _FOREIGN_KEY,
        _TABLE,
        "investigation_open_hypotheses",
        ["unreviewed_hypothesis_id", "unreviewed_round_id", "investigation_run_id"],
        ["id", "round_id", "investigation_run_id"],
        ondelete="RESTRICT",
    )
    _configure(expanded=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_terminal_handoffs IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_terminal_handoffs
                 WHERE version='terminal-handoff-budget-v2') THEN
        RAISE EXCEPTION '不能移除已保存的待审补查交接';
      END IF;
    END $$;
    """)
    _configure(expanded=False)
    op.drop_constraint(_FOREIGN_KEY, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "unreviewed_hypothesis_id")
    op.drop_column(_TABLE, "unreviewed_round_id")
