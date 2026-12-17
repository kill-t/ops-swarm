"""保存二轮综合预留前输入超限的人工交接。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0124_synth_input_handoff"
down_revision = "0123_review_claim_citations"
branch_labels = None
depends_on = None

_TABLE = "investigation_terminal_handoffs"
_CHECK = "ck_terminal_handoffs_version"
_FK = "fk_terminal_handoffs_unreviewed_round"
_OLD_CHECK = (
    "(version = 'terminal-handoff-v1' AND unreviewed_round_id IS NULL "
    "AND unreviewed_hypothesis_id IS NULL) OR "
    "(version = 'terminal-handoff-budget-v2' AND destination = 'await_human' "
    "AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NOT NULL)"
)
_NEW_CHECK = (
    f"(({_OLD_CHECK}) AND synthesis_input_rejection IS NULL) OR "
    "(version = 'terminal-handoff-synth-input-v3' AND destination = 'await_human' "
    "AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NULL "
    "AND synthesis_input_rejection IS NOT NULL "
    "AND jsonb_typeof(synthesis_input_rejection) = 'object')"
)
_ROUND = """  SELECT * INTO source_round FROM investigation_rounds
    WHERE id = COALESCE(NEW.unreviewed_round_id, route.round_id)
      AND investigation_run_id = NEW.investigation_run_id;"""
_SYNTHESIS_OVERRUN = """  IF NEW.version='terminal-handoff-synth-input-v3' THEN
    IF (run.graph_version='dynamic-investigation-graph-v16' AND run.data_source_mode='live'
        AND route.decision->>'route'='follow_up' AND route.decision->>'round_number'='1'
        AND NEW.synthesis_input_rejection - ARRAY['input_bytes','estimated_input_tokens',
          'input_token_capacity','largest_layer','largest_layer_bytes'] = '{}'::jsonb
        AND jsonb_typeof(NEW.synthesis_input_rejection->'input_bytes')='number'
        AND jsonb_typeof(NEW.synthesis_input_rejection->'estimated_input_tokens')='number'
        AND jsonb_typeof(NEW.synthesis_input_rejection->'input_token_capacity')='number'
        AND jsonb_typeof(NEW.synthesis_input_rejection->'largest_layer_bytes')='number'
        AND (NEW.synthesis_input_rejection->>'input_token_capacity')::integer
            = (run.model_budget->>'max_input_tokens_per_call')::integer
        AND (NEW.synthesis_input_rejection->>'input_bytes')::integer BETWEEN 1 AND 262144
        AND (NEW.synthesis_input_rejection->>'estimated_input_tokens')::integer
            = (NEW.synthesis_input_rejection->>'input_bytes')::integer + 256
        AND (NEW.synthesis_input_rejection->>'estimated_input_tokens')::integer
            > (run.model_budget->>'max_input_tokens_per_call')::integer
        AND (NEW.synthesis_input_rejection->>'estimated_input_tokens')::integer <=
            (run.model_budget#>>'{profile,context_window_tokens}')::integer
            - (run.model_budget->>'max_output_tokens_per_call')::integer
            - (run.model_budget->>'safety_margin_tokens')::integer
        AND (NEW.synthesis_input_rejection->>'largest_layer_bytes')::integer
            BETWEEN 1 AND (NEW.synthesis_input_rejection->>'input_bytes')::integer
        AND NEW.synthesis_input_rejection->>'largest_layer' IN ('system_messages',
            'current_messages','assistant_history','tool_history','output_schema','tool_schema','envelope')
        AND NOT EXISTS (
          SELECT 1 FROM investigation_call_reservations WHERE investigation_run_id=run.id
            AND operation IN ('synthesize','review') AND invocation_index=1
        ) AND NOT EXISTS (
          SELECT 1 FROM investigation_open_hypotheses WHERE round_id=NEW.unreviewed_round_id
        ) AND EXISTS (
          SELECT 1 FROM investigation_rounds r
          JOIN investigation_coordination_plans p ON p.round_id=r.id
          WHERE r.id=NEW.unreviewed_round_id AND r.investigation_run_id=run.id
            AND r.round_number=2 AND r.status='completed' AND r.completed_at<=NEW.created_at
            AND p.investigation_run_id=run.id AND p.source_review_route_id=route.id
        )) IS NOT TRUE THEN
      RAISE EXCEPTION '综合超限交接需要已完成的第二轮补查及尚未发出的综合';
    END IF;
  END IF;
"""
_CANDIDATE = (
    "to_jsonb(handoff)-ARRAY['created_at','unreviewed_round_id','unreviewed_hypothesis_id']"
)
_CANDIDATE_OLD_SHAPE = (
    "to_jsonb(handoff)-ARRAY['created_at','unreviewed_round_id',"
    "'unreviewed_hypothesis_id','synthesis_input_rejection']"
)


def _replace_guards(*, expanded: bool) -> None:
    for function, old, new in (
        ("validate_terminal_handoff_insert()", _ROUND, _SYNTHESIS_OVERRUN + _ROUND),
        (
            "assert_candidate_source(investigation_candidate_evaluation_jobs,boolean)",
            _CANDIDATE,
            _CANDIDATE_OLD_SHAPE,
        ),
    ):
        before, after = (old, new) if expanded else (new, old)
        op.execute(f"""
        DO $migration$
        DECLARE definition TEXT := pg_get_functiondef('{function}'::regprocedure);
        BEGIN
          IF length(definition)-length(replace(definition,$old${before}$old$, ''))
              <> length($old${before}$old$) THEN
            RAISE EXCEPTION '找不到唯一的综合超限交接约束';
          END IF;
          EXECUTE replace(definition,$old${before}$old$,$new${after}$new$);
        END $migration$;
        """)
    op.drop_constraint(_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_CHECK, _TABLE, _NEW_CHECK if expanded else _OLD_CHECK)


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("synthesis_input_rejection", JSONB(none_as_null=True)))
    op.create_foreign_key(
        _FK,
        _TABLE,
        "investigation_rounds",
        ["unreviewed_round_id", "investigation_run_id"],
        ["id", "investigation_run_id"],
        ondelete="RESTRICT",
    )
    _replace_guards(expanded=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_terminal_handoffs IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_terminal_handoffs
          WHERE version='terminal-handoff-synth-input-v3') THEN
        RAISE EXCEPTION '不能移除已保存的综合输入超限交接';
      END IF;
    END $$;
    """)
    _replace_guards(expanded=False)
    op.drop_constraint(_FK, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, "synthesis_input_rejection")
