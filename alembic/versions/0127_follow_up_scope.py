"""固定新现场运行的结构化补查范围并保留候选阻断依据。"""

import sqlalchemy as sa

from alembic import op

revision = "0127_follow_up_scope"
down_revision = "0126_synthesis_abstention"
branch_labels = None
depends_on = None

_RUNS = "investigation_runs"
_CHECK = "ck_investigation_runs_follow_up_scope_policy"

_GUARDS = """
CREATE FUNCTION guard_follow_up_scope_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.follow_up_scope_policy IS DISTINCT FROM OLD.follow_up_scope_policy THEN
    RAISE EXCEPTION '现场补查范围策略不可修改';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER investigation_runs_follow_up_scope_guard BEFORE UPDATE
  ON investigation_runs FOR EACH ROW EXECUTE FUNCTION guard_follow_up_scope_policy();

CREATE FUNCTION guard_follow_up_scope_call() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE enabled BOOLEAN;
BEGIN
  IF NEW.operation = 'review' THEN
    SELECT follow_up_scope_policy IS NOT NULL INTO STRICT enabled
      FROM investigation_runs WHERE id=NEW.investigation_run_id;
    IF enabled IS DISTINCT FROM
        COALESCE(NEW.model_input #>> '{output_schema,title}' = 'ScopedReviewProposal', false)
      OR (NEW.status='succeeded' AND enabled IS DISTINCT FROM
          COALESCE(jsonb_typeof(NEW.call_result->'follow_up_intents')='array', false)) THEN
      RAISE EXCEPTION '独立审查调用须与固定现场补查范围策略一致';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER investigation_calls_follow_up_scope_guard BEFORE INSERT OR UPDATE
  ON investigation_call_reservations FOR EACH ROW EXECUTE FUNCTION guard_follow_up_scope_call();

CREATE FUNCTION follow_up_scope_has_gap(scope JSONB) RETURNS BOOLEAN
  LANGUAGE sql IMMUTABLE AS $$
  SELECT COALESCE((scope->>'prior_uncovered')::boolean, false)
      OR EXISTS (SELECT 1 FROM jsonb_array_elements(scope->'items') item
                 WHERE item->>'coverage' IS DISTINCT FROM 'full')
$$;

CREATE FUNCTION guard_follow_up_scope_route() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  scope JSONB := NEW.decision->'follow_up_scope';
  pinned TEXT;
  cutoff TIMESTAMPTZ;
  current_round INTEGER;
  previous JSONB;
  intents JSONB;
  suggestions JSONB;
BEGIN
  SELECT r.follow_up_scope_policy, r.observation_cutoff_at, rounds.round_number
    INTO STRICT pinned, cutoff, current_round
    FROM investigation_runs r JOIN investigation_rounds rounds
      ON rounds.investigation_run_id=r.id AND rounds.id=NEW.round_id
    WHERE r.id=NEW.investigation_run_id;
  IF pinned IS NULL THEN
    IF scope IS NOT NULL THEN RAISE EXCEPTION '旧运行不能写入新版补查路由'; END IF;
    RETURN NEW;
  END IF;

  SELECT c.call_result->'follow_up_intents', r.review->'follow_up_suggestions'
    INTO STRICT intents, suggestions
    FROM investigation_hypothesis_reviews r JOIN investigation_call_reservations c
      ON c.id=r.source_call_id AND c.investigation_run_id=r.investigation_run_id
    WHERE r.id=NEW.hypothesis_review_id AND r.investigation_run_id=NEW.investigation_run_id
      AND c.status='succeeded' AND c.operation='review';
  IF current_round > 1 THEN
    SELECT r.decision->'follow_up_scope' INTO STRICT previous
      FROM investigation_hypothesis_review_routes r JOIN investigation_rounds rounds
        ON rounds.id=r.round_id AND rounds.investigation_run_id=r.investigation_run_id
      WHERE r.investigation_run_id=NEW.investigation_run_id
        AND rounds.round_number=current_round-1 AND r.decision->>'route'='follow_up';
  END IF;

  IF (jsonb_typeof(scope)='object' AND jsonb_typeof(scope->'items')='array'
      AND (scope->>'window_end')::timestamptz=cutoff
      AND (scope->>'prior_uncovered')::boolean=follow_up_scope_has_gap(previous)
      AND jsonb_typeof(intents)='array'
      AND jsonb_array_length(scope->'items')=jsonb_array_length(suggestions)
      AND (NEW.decision->'reason_codes' ? 'follow_up_scope_uncovered')
          = follow_up_scope_has_gap(scope)
      AND (NEW.decision->>'route'<>'candidate_evaluation' OR NOT follow_up_scope_has_gap(scope)))
      IS NOT TRUE THEN
    RAISE EXCEPTION '补查路由须保留原意图、固定窗口和未覆盖目标';
  END IF;

  IF EXISTS (
    SELECT 1 FROM jsonb_array_elements(scope->'items') WITH ORDINALITY AS a(item, ordinal)
      WHERE item->'suggestion' IS DISTINCT FROM suggestions->(ordinal::integer-1)
        OR (SELECT jsonb_agg(target->'target' ORDER BY i)
            FROM jsonb_array_elements(item->'targets') WITH ORDINALITY AS t(target, i))
              IS DISTINCT FROM intents->(ordinal::integer-1)->'targets'
  ) THEN RAISE EXCEPTION '补查路由不能替换结构化目标'; END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER investigation_routes_follow_up_scope_guard BEFORE INSERT
  ON investigation_hypothesis_review_routes
  FOR EACH ROW EXECUTE FUNCTION guard_follow_up_scope_route();

CREATE FUNCTION guard_follow_up_scope_preparation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM investigation_terminal_handoffs h JOIN investigation_hypothesis_review_routes r
      ON r.id=h.source_review_route_id AND r.investigation_run_id=h.investigation_run_id
    WHERE h.id=NEW.handoff_id AND h.investigation_run_id=NEW.investigation_run_id
      AND follow_up_scope_has_gap(r.decision->'follow_up_scope')
  ) THEN
    RAISE EXCEPTION '关键补查范围未覆盖时不能准备重评';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER investigation_preparation_follow_up_scope_guard BEFORE INSERT
  ON investigation_human_preparation_jobs
  FOR EACH ROW EXECUTE FUNCTION guard_follow_up_scope_preparation();
"""


def upgrade() -> None:
    op.add_column(_RUNS, sa.Column("follow_up_scope_policy", sa.String(32)))
    op.create_check_constraint(
        _CHECK,
        _RUNS,
        "follow_up_scope_policy IS NULL OR "
        "(follow_up_scope_policy = 'follow-up-scope-v1' AND workflow_version = 'v3' "
        "AND graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' "
        "AND data_source_mode = 'live')",
    )
    op.execute(_GUARDS)


def downgrade() -> None:
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE follow_up_scope_policy IS NOT NULL)
      THEN RAISE EXCEPTION '不能删除已生效的现场补查范围策略'; END IF;
    END $$;

    DROP TRIGGER investigation_preparation_follow_up_scope_guard
      ON investigation_human_preparation_jobs;
    DROP FUNCTION guard_follow_up_scope_preparation();
    DROP TRIGGER investigation_routes_follow_up_scope_guard
      ON investigation_hypothesis_review_routes;
    DROP FUNCTION guard_follow_up_scope_route();
    DROP FUNCTION follow_up_scope_has_gap(JSONB);
    DROP TRIGGER investigation_calls_follow_up_scope_guard ON investigation_call_reservations;
    DROP FUNCTION guard_follow_up_scope_call();
    DROP TRIGGER investigation_runs_follow_up_scope_guard ON investigation_runs;
    DROP FUNCTION guard_follow_up_scope_policy();
    """)
    op.drop_constraint(_CHECK, _RUNS, type_="check")
    op.drop_column(_RUNS, "follow_up_scope_policy")
