"""允许现场证据不足交接并冻结综合输出策略。"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0126_synthesis_abstention"
down_revision = "0125_recovery_probe_amount"
branch_labels = None
depends_on = None

_HANDOFF = "investigation_terminal_handoffs"
_RUNS = "investigation_runs"
_CALLS = "investigation_call_reservations"
_HANDOFF_CHECK = "ck_terminal_handoffs_version"
_CALL_CHECK = "ck_call_reservations_loop_payload"
_RUN_CHECK = "ck_investigation_runs_synthesis_outcome_policy"

_OLD_HANDOFF = (
    "(((version = 'terminal-handoff-v1' AND unreviewed_round_id IS NULL AND unreviewed_hypoth"
    "esis_id IS NULL) OR (version = 'terminal-handoff-budget-v2' AND destination = 'await_hum"
    "an' AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NOT NULL)) AND s"
    "ynthesis_input_rejection IS NULL) OR (version = 'terminal-handoff-synth-input-v3' AND de"
    "stination = 'await_human' AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothesis_"
    "id IS NULL AND synthesis_input_rejection IS NOT NULL AND jsonb_typeof(synthesis_input_re"
    "jection) = 'object')"
)
_NEW_HANDOFF = (
    "((source_review_route_id IS NOT NULL AND insufficient_evidence IS NULL) AND ((version = "
    "'terminal-handoff-v1' AND unreviewed_round_id IS NULL AND unreviewed_hypothesis_id IS NU"
    "LL AND synthesis_input_rejection IS NULL) OR (version = 'terminal-handoff-budget-v2' AND"
    " destination = 'await_human' AND unreviewed_round_id IS NOT NULL AND unreviewed_hypothes"
    "is_id IS NOT NULL AND synthesis_input_rejection IS NULL) OR (version = 'terminal-handoff"
    "-synth-input-v3' AND destination = 'await_human' AND unreviewed_round_id IS NOT NULL AND"
    " unreviewed_hypothesis_id IS NULL AND synthesis_input_rejection IS NOT NULL AND jsonb_ty"
    "peof(synthesis_input_rejection) = 'object'))) OR (version = 'terminal-handoff-insufficie"
    "nt-v4' AND destination = 'await_human' AND source_review_route_id IS NULL AND unreviewed"
    "_round_id IS NOT NULL AND unreviewed_hypothesis_id IS NULL AND synthesis_input_rejection"
    " IS NULL AND insufficient_evidence IS NOT NULL AND jsonb_typeof(insufficient_evidence) ="
    " 'object')"
)
_RUN_POLICY = (
    "synthesis_outcome_policy IS NULL OR (synthesis_outcome_policy = 'synthesis-outcome-v1' A"
    "ND workflow_version = 'v3' AND graph_version IS NOT DISTINCT FROM 'dynamic-investigation"
    "-graph-v16' AND data_source_mode = 'live')"
)
_OLD_CALL_FRAGMENT = "= 'open-hypothesis-synthesis-result-v1'::text"
_NEW_CALL_FRAGMENT = (
    "= ANY (ARRAY['open-hypothesis-synthesis-result-v1'::text, "
    "'synthesis-abstention-result-v1'::text])"
)
_ROUTE_START = """  SELECT * INTO route FROM investigation_hypothesis_review_routes
    WHERE id = NEW.source_review_route_id"""
_ROUND_END = """  SELECT * INTO source_round FROM investigation_rounds
    WHERE id = COALESCE(NEW.unreviewed_round_id, route.round_id)
      AND investigation_run_id = NEW.investigation_run_id;"""
_ABSTENTION_START = """  IF NEW.version = 'terminal-handoff-insufficient-v4' THEN
    PERFORM assert_insufficient_evidence_handoff(NEW);
    SELECT * INTO source_round FROM investigation_rounds
      WHERE id = NEW.unreviewed_round_id AND investigation_run_id = NEW.investigation_run_id;
  ELSE
"""
_SUMMARY = "expected_prompt := CASE"
_NEW_SUMMARY = """expected_prompt := CASE
            WHEN NEW.operation='synthesize' AND EXISTS (
              SELECT 1 FROM investigation_runs WHERE id=NEW.investigation_run_id
                AND synthesis_outcome_policy='synthesis-outcome-v1'
            ) THEN 'synthesis-outcome-prompt-v1'"""
_CANDIDATE = """'unreviewed_hypothesis_id','synthesis_input_rejection']"""
_CANDIDATE_NEW = (
    """'unreviewed_hypothesis_id','synthesis_input_rejection','insufficient_evidence']"""
)

_GUARDS = """
CREATE FUNCTION guard_synthesis_outcome_policy() RETURNS trigger AS $$
BEGIN
  IF NEW.synthesis_outcome_policy IS DISTINCT FROM OLD.synthesis_outcome_policy THEN
    RAISE EXCEPTION '运行创建后不能变更综合结果策略';
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER investigation_runs_synthesis_outcome_guard BEFORE UPDATE
  ON investigation_runs FOR EACH ROW EXECUTE FUNCTION guard_synthesis_outcome_policy();

CREATE FUNCTION guard_synthesis_outcome_input() RETURNS trigger AS $$
DECLARE enabled BOOLEAN;
BEGIN
  IF NEW.operation = 'synthesize' AND NEW.kind = 'model' THEN
    SELECT synthesis_outcome_policy IS NOT NULL INTO STRICT enabled
      FROM investigation_runs WHERE id = NEW.investigation_run_id;
    IF enabled IS DISTINCT FROM (NEW.context_manifest->>'prompt_version'
                                  IS NOT DISTINCT FROM 'synthesis-outcome-prompt-v1')
       OR enabled IS DISTINCT FROM (NEW.model_allocation->>'prompt_version'
                                  IS NOT DISTINCT FROM 'synthesis-outcome-prompt-v1')
       OR enabled IS DISTINCT FROM (NEW.model_input#>>'{output_schema,title}'
                                  IS NOT DISTINCT FROM 'SynthesisDecision')
       OR (COALESCE(NEW.call_result->>'version','') = 'synthesis-abstention-result-v1'
           AND (NOT enabled OR NEW.status <> 'succeeded')) THEN
      RAISE EXCEPTION '综合输入或结果与运行固定策略不一致';
    END IF;
  END IF;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER investigation_calls_synthesis_outcome_guard BEFORE INSERT OR UPDATE
  ON investigation_call_reservations FOR EACH ROW EXECUTE FUNCTION guard_synthesis_outcome_input();

CREATE FUNCTION assert_insufficient_evidence_handoff(item investigation_terminal_handoffs)
RETURNS VOID AS $$
DECLARE
  source_round investigation_rounds%ROWTYPE;
  body JSONB := item.insufficient_evidence;
  source_call investigation_call_reservations%ROWTYPE;
  has_evidence BOOLEAN;
BEGIN
  SELECT * INTO source_round FROM investigation_rounds
    WHERE id=item.unreviewed_round_id AND investigation_run_id=item.investigation_run_id;
  IF NOT FOUND OR source_round.completed_at IS NULL
    OR source_round.completed_at > item.created_at
    OR NOT EXISTS (SELECT 1 FROM investigation_runs
      WHERE id=item.investigation_run_id AND synthesis_outcome_policy='synthesis-outcome-v1')
    OR item.source_sha256 IS DISTINCT FROM reflow_hash(body)
    OR NOT (body ?& ARRAY['reason','source_call_id','abstention'])
    OR body - ARRAY['reason','source_call_id','abstention'] <> '{}'::jsonb
    OR octet_length(body::text) > 65536
    OR NOT EXISTS (SELECT 1 FROM agent_tasks WHERE round_id=source_round.id)
    OR EXISTS (SELECT 1 FROM agent_tasks t LEFT JOIN agent_task_evidence e ON e.task_id=t.id
      WHERE t.round_id=source_round.id
        AND (e.task_id IS NULL OR jsonb_typeof(e.snapshot->'evidence') IS DISTINCT FROM 'array'))
    OR EXISTS (SELECT 1 FROM investigation_open_hypotheses WHERE round_id=source_round.id)
    OR EXISTS (SELECT 1 FROM investigation_call_reservations
      WHERE investigation_run_id=item.investigation_run_id
        AND invocation_index=source_round.round_number-1 AND operation='review')
  THEN
    RAISE EXCEPTION '证据不足交接缺少已完成且未审查的同源轮次';
  END IF;
  SELECT EXISTS (SELECT 1 FROM agent_tasks t JOIN agent_task_evidence e ON e.task_id=t.id
    WHERE t.round_id=source_round.id AND jsonb_array_length(e.snapshot->'evidence')>0)
    INTO has_evidence;
  IF body->>'reason'='empty_snapshot' THEN
    IF has_evidence OR body->'source_call_id' IS DISTINCT FROM 'null'::jsonb
      OR body->'abstention' IS DISTINCT FROM 'null'::jsonb
      OR EXISTS (SELECT 1 FROM investigation_call_reservations
        WHERE investigation_run_id=item.investigation_run_id
          AND invocation_index=source_round.round_number-1 AND operation='synthesize')
    THEN
      RAISE EXCEPTION '空快照交接需要空证据且尚无综合调用';
    END IF;
  ELSIF body->>'reason'='model_abstained' THEN
    SELECT * INTO source_call FROM investigation_call_reservations
      WHERE id=(body->>'source_call_id')::uuid AND investigation_run_id=item.investigation_run_id;
    IF NOT FOUND OR NOT has_evidence OR (source_call.status='succeeded'
      AND source_call.operation='synthesize'
      AND source_call.invocation_index=source_round.round_number-1
      AND source_call.finished_at BETWEEN source_round.completed_at AND item.created_at
      AND source_call.call_result->>'version'='synthesis-abstention-result-v1'
      AND source_call.call_result->'abstention'=body->'abstention'
      AND jsonb_typeof(body->'abstention')='object'
      AND 1=(SELECT count(*) FROM investigation_call_reservations
        WHERE investigation_run_id=item.investigation_run_id AND operation='synthesize'
          AND invocation_index=source_round.round_number-1 AND status='succeeded')) IS NOT TRUE
    THEN
      RAISE EXCEPTION '模型弃权交接缺少原已结算综合调用';
    END IF;
    IF EXISTS (
      SELECT ref.id FROM (
        SELECT jsonb_array_elements_text(body#>'{abstention,known_evidence_ids}') AS id
        UNION ALL
        SELECT jsonb_array_elements_text(body#>'{abstention,counter_evidence_ids}') AS id
      ) ref
      WHERE NOT EXISTS (
        SELECT 1 FROM agent_tasks t JOIN agent_task_evidence e ON e.task_id=t.id,
          jsonb_array_elements(e.snapshot->'evidence') AS evidence
        WHERE t.round_id=source_round.id AND evidence->>'evidence_id'=ref.id
      )
    ) THEN
      RAISE EXCEPTION '模型弃权证据引用不属于本轮';
    END IF;
  ELSE
    RAISE EXCEPTION '证据不足交接原因无效';
  END IF;
END;
$$ LANGUAGE plpgsql;
"""


def _patch_guards(*, upgrade: bool) -> None:
    patches = {
        "validate_terminal_handoff_insert()": (
            (_ROUTE_START, _ABSTENTION_START + _ROUTE_START),
            (_ROUND_END, _ROUND_END + "\n  END IF;"),
        ),
        "guard_summary_projection_input()": ((_SUMMARY, _NEW_SUMMARY),),
        "assert_candidate_source(investigation_candidate_evaluation_jobs,boolean)": (
            (_CANDIDATE, _CANDIDATE_NEW),
        ),
    }
    for function, replacements in patches.items():
        statements = []
        for old, new in replacements:
            before, after = (old, new) if upgrade else (new, old)
            statements.append(f"""
              IF length(definition)-length(replace(definition,$old${before}$old$, ''))
                  <> length($old${before}$old$) THEN
                RAISE EXCEPTION '找不到唯一的综合弃权迁移约束';
              END IF;
              definition := replace(definition,$old${before}$old$,$new${after}$new$);
            """)
        op.execute(f"""
        DO $migration$
        DECLARE definition TEXT := pg_get_functiondef('{function}'::regprocedure);
        BEGIN
          {"".join(statements)}
          EXECUTE definition;
        END $migration$;
        """)


def _patch_call_check(*, upgrade: bool) -> None:
    old, new = _OLD_CALL_FRAGMENT, _NEW_CALL_FRAGMENT
    before, after = (old, new) if upgrade else (new, old)
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT;
    BEGIN
      SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
        WHERE conrelid='{_CALLS}'::regclass AND conname='{_CALL_CHECK}';
      IF length(definition)-length(replace(definition,$old${before}$old$, ''))
          <> length($old${before}$old$) THEN
        RAISE EXCEPTION '找不到唯一的原综合账本约束';
      END IF;
      ALTER TABLE {_CALLS} DROP CONSTRAINT {_CALL_CHECK};
      EXECUTE 'ALTER TABLE {_CALLS} ADD CONSTRAINT {_CALL_CHECK} '
        || replace(definition,$old${before}$old$,$new${after}$new$);
    END $migration$;
    """)


def upgrade() -> None:
    op.add_column(_RUNS, sa.Column("synthesis_outcome_policy", sa.String(32)))
    op.create_check_constraint(_RUN_CHECK, _RUNS, _RUN_POLICY)
    op.add_column(_HANDOFF, sa.Column("insufficient_evidence", JSONB(none_as_null=True)))
    op.alter_column(_HANDOFF, "source_review_route_id", nullable=True)
    op.drop_constraint(_HANDOFF_CHECK, _HANDOFF, type_="check")
    op.create_check_constraint(_HANDOFF_CHECK, _HANDOFF, _NEW_HANDOFF)
    _patch_call_check(upgrade=True)
    op.execute(_GUARDS)
    _patch_guards(upgrade=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations,
      investigation_terminal_handoffs IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE synthesis_outcome_policy IS NOT NULL)
        OR EXISTS (SELECT 1 FROM investigation_terminal_handoffs
          WHERE insufficient_evidence IS NOT NULL) THEN
        RAISE EXCEPTION '不能移除已固定的综合结果策略或证据不足交接';
      END IF;
    END $$;
    """)
    _patch_guards(upgrade=False)
    op.execute("""
    DROP FUNCTION assert_insufficient_evidence_handoff(investigation_terminal_handoffs);
    DROP TRIGGER investigation_calls_synthesis_outcome_guard ON investigation_call_reservations;
    DROP FUNCTION guard_synthesis_outcome_input();
    DROP TRIGGER investigation_runs_synthesis_outcome_guard ON investigation_runs;
    DROP FUNCTION guard_synthesis_outcome_policy();
    """)
    _patch_call_check(upgrade=False)
    op.drop_constraint(_HANDOFF_CHECK, _HANDOFF, type_="check")
    op.create_check_constraint(_HANDOFF_CHECK, _HANDOFF, _OLD_HANDOFF)
    op.alter_column(_HANDOFF, "source_review_route_id", nullable=False)
    op.drop_column(_HANDOFF, "insufficient_evidence")
    op.drop_constraint(_RUN_CHECK, _RUNS, type_="check")
    op.drop_column(_RUNS, "synthesis_outcome_policy")
