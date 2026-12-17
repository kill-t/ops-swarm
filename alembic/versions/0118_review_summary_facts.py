"""固定可选审查事实视图及后续任务的完整摘要来源。"""

from alembic import op

revision = "0118_review_summary_facts"
down_revision = "0117_follow_up_budget_handoff"
branch_labels = None
depends_on = None

_POLICY = "'review-summary-facts-v1'"
_REVIEW_CASE = "ELSE CASE NEW.context_manifest->>'role_version'"
_TRIAL_REVIEW_CASE = f"""WHEN (SELECT review_evidence_policy FROM investigation_runs
              WHERE id=NEW.investigation_run_id)={_POLICY} THEN {_POLICY}
            {_REVIEW_CASE}"""
_CANDIDATE_MATCH = "AND supplied->'original_investigation'=material"
_CANDIDATE_RESTORE = (
    "AND supplied->'original_investigation'=restore_review_facts_material"
    "(material, job.source->'review_working_summaries', true)"
)
_SOURCE_BUDGET = "AND job.source->'call_budget'=run.call_budget"
_SOURCE_CHECK = f"""AND (job.source->'review_working_summaries') IS NOT DISTINCT FROM
      CASE WHEN (original_call.model_input#>>'{{messages,1,content}}')::jsonb
                  ->>'summary_facts_view'={_POLICY}
        THEN resolve_review_facts_summaries(run.id, route.round_id, original_call.context_manifest)
        ELSE NULL END
    {_SOURCE_BUDGET}"""
_REFLOW_CHECK = "  IF prior ? 'input_view' THEN"
_REFLOW_RESTORE = (
    "  prior:=restore_review_facts_material(prior, candidate->'review_working_summaries');\n"
    + _REFLOW_CHECK
)


def _replace(function: str, old: str, new: str) -> None:
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT := pg_get_functiondef('{function}'::regprocedure);
    BEGIN
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
         <> length($old${old}$old$) THEN
        RAISE EXCEPTION '找不到唯一的审查摘要试点迁移位置';
      END IF;
      EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def _configure(*, enabled: bool) -> None:
    policies = "'deployment-artifact-refs-v1', 'deployment-root-refs-v1', 'deployment-root-refs-v2'"
    if enabled:
        policies += f", {_POLICY}"
    op.execute(f"""
    ALTER TABLE investigation_runs DROP CONSTRAINT ck_investigation_runs_review_evidence_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_review_evidence_policy
      CHECK (review_evidence_policy IS NULL OR
        (review_evidence_policy IN ({policies})
         AND summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1'));
    """)
    for function, previous, current in (
        ("guard_summary_projection_input()", _REVIEW_CASE, _TRIAL_REVIEW_CASE),
        (
            "assert_candidate_source(investigation_candidate_evaluation_jobs,boolean)",
            _SOURCE_BUDGET,
            _SOURCE_CHECK,
        ),
        (
            "assert_candidate_source(investigation_candidate_evaluation_jobs,boolean)",
            _CANDIDATE_MATCH,
            _CANDIDATE_RESTORE,
        ),
        ("reflow_project_source(jsonb)", _REFLOW_CHECK, _REFLOW_RESTORE),
    ):
        _replace(function, previous if enabled else current, current if enabled else previous)


def upgrade() -> None:
    op.execute(f"""
    CREATE FUNCTION guard_review_facts_input() RETURNS trigger AS $$
    DECLARE policy TEXT; body JSONB; role_version TEXT;
    BEGIN
      IF NEW.kind='model' AND NEW.operation IN ('review','synthesize') THEN
        body:=(NEW.model_input#>>'{{messages,1,content}}')::jsonb;
        IF body ? 'summary_facts_view' OR body ? 'metric_sample_states'
          OR NEW.context_manifest->>'prompt_version'={_POLICY}
          OR NEW.model_allocation->>'prompt_version'={_POLICY} THEN
          SELECT review_evidence_policy INTO STRICT policy FROM investigation_runs
            WHERE id=NEW.investigation_run_id;
          role_version:=CASE NEW.invocation_index
            WHEN 0 THEN 'independent-review-v1'
            WHEN 1 THEN 'independent-follow-up-review-v1'
            WHEN 2 THEN 'independent-third-round-review-v1' END;
          IF (policy={_POLICY} AND NEW.operation='review' AND role_version IS NOT NULL
            AND NEW.context_manifest->>'role_version'=role_version
            AND NEW.context_manifest->>'prompt_version'={_POLICY}
            AND NEW.model_allocation->>'prompt_version'={_POLICY}
            AND NOT (body ? 'evidence_view')
            AND (
              (NOT (body ? 'summary_facts_view') AND NOT (body ? 'metric_sample_states'))
              OR (
                body->>'summary_facts_view'={_POLICY} AND NOT (body ? 'input_view')
                AND jsonb_typeof(body->'metric_sample_states')='array'
                AND jsonb_typeof(body->'working_summaries')='array'
              )
            )) IS NOT TRUE THEN
            RAISE EXCEPTION '审查摘要试点与运行或轮次不一致' USING ERRCODE='23514';
          END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_review_facts_guard
      BEFORE INSERT OR UPDATE ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_review_facts_input();

    CREATE FUNCTION resolve_review_facts_summaries(
      run_id UUID, target_round UUID, manifest JSONB
    ) RETURNS JSONB AS $$
    DECLARE resolved JSONB; task_count BIGINT; ref_count BIGINT; unique_count BIGINT;
    BEGIN
      IF (manifest->>'investigation_run_id'=run_id::text
        AND manifest->>'prompt_version'={_POLICY}
        AND manifest->>'role'='reviewer'
        AND jsonb_typeof(manifest->'materials')='array') IS NOT TRUE THEN RETURN NULL; END IF;
      SELECT count(*) INTO task_count FROM agent_tasks
        WHERE investigation_run_id=run_id AND round_id=target_round;
      SELECT count(*) INTO ref_count FROM jsonb_array_elements(manifest->'materials') ref
        WHERE ref->>'kind'='task_working_summary';
      SELECT count(DISTINCT s.task_id), jsonb_agg(
        to_jsonb(s)||jsonb_build_object('created_at',
          to_char(s.created_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS')||
          CASE WHEN extract(microseconds FROM s.created_at)::int % 1000000=0
            THEN '' ELSE to_char(s.created_at AT TIME ZONE 'UTC','.US') END||'Z'
        ) ORDER BY refs.position
      ) INTO unique_count, resolved
      FROM jsonb_array_elements(manifest->'materials') WITH ORDINALITY refs(ref,position)
      JOIN agent_tasks t ON t.id::text=refs.ref->>'material_id'
      JOIN agent_task_working_summaries s ON s.task_id=t.id
      WHERE refs.ref->>'kind'='task_working_summary' AND t.round_id=target_round
        AND t.investigation_run_id=run_id AND t.status='succeeded'
        AND s.investigation_run_id=run_id
        AND s.version=refs.ref->>'version' AND s.content_sha256=refs.ref->>'content_sha256'
        AND s.summary->'read_evidence_ids'=refs.ref->'evidence_ids';
      IF task_count NOT BETWEEN 1 AND 3 OR task_count<>ref_count OR task_count<>unique_count
        OR jsonb_array_length(resolved) IS DISTINCT FROM task_count THEN RETURN NULL; END IF;
      RETURN resolved;
    END $$ LANGUAGE plpgsql STABLE STRICT;

    CREATE FUNCTION restore_review_facts_material(
      body JSONB, summaries JSONB, compact BOOLEAN DEFAULT false
    )
    RETURNS JSONB AS $$
    DECLARE original JSONB; encoded JSONB; compacted JSONB;
    BEGIN
      IF NOT (body ? 'summary_facts_view') AND summaries IS NULL THEN RETURN body; END IF;
      IF (body->>'summary_facts_view'={_POLICY} AND NOT (body ? 'input_view')
        AND jsonb_typeof(summaries)='array') IS NOT TRUE THEN RETURN NULL; END IF;
      original:=(body-'summary_facts_view'-'metric_sample_states')
        || jsonb_build_object('working_summaries',summaries);
      IF NOT compact THEN RETURN original; END IF;
      compacted:=reflow_compact_summaries(
        summaries, body#>>'{{task_context,investigation_run_id}}'
      );
      IF compacted IS NULL THEN RETURN NULL; END IF;
      encoded:=original||jsonb_build_object(
        'working_summaries',compacted,'input_view','summary-projection-v1'
      );
      -- 两侧共同的提示、消息包装和工具契约在字节差值中抵消。
      IF octet_length(to_jsonb(candidate_canonical_json(original))::text)
        - octet_length(to_jsonb(candidate_canonical_json(encoded))::text)
        - octet_length(' 摘要 calls 按 call_fields 列序读取，所有字段均保留。') >= 256
      THEN RETURN encoded; END IF;
      RETURN original;
    END $$ LANGUAGE plpgsql IMMUTABLE;
    """)
    _configure(enabled=True)


def downgrade() -> None:
    op.execute(f"""
    LOCK TABLE investigation_runs, investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE review_evidence_policy={_POLICY}) THEN
        RAISE EXCEPTION '不能删除已固定的审查摘要事实策略';
      END IF;
    END $$;
    """)
    _configure(enabled=False)
    op.execute("""
    DROP TRIGGER investigation_calls_review_facts_guard ON investigation_call_reservations;
    DROP FUNCTION guard_review_facts_input();
    DROP FUNCTION resolve_review_facts_summaries(UUID,UUID,JSONB);
    DROP FUNCTION restore_review_facts_material(JSONB,JSONB,BOOLEAN);
    """)
