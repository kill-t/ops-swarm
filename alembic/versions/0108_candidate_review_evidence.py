"""候选证据从原审查材料清单重建，保留审查请求供审计。"""

from alembic import op

revision = "0108_candidate_review_evidence"
down_revision = "0107_summary_projection"
branch_labels = None
depends_on = None

_INPUT_EVIDENCE = "job.source->'evidence'=material->'evidence'"
_SNAPSHOT_EVIDENCE = """job.source->'evidence'=CASE
        WHEN run.graph_version='dynamic-investigation-graph-v16' THEN
          resolve_candidate_review_evidence(run.id,route.round_id,original_call.context_manifest)
        ELSE material->'evidence' END"""


def _replace_candidate_check(old: str, new: str) -> None:
    # 原函数被多个审批与恢复守卫调用，只替换其中一处证据来源判断。
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT := pg_get_functiondef(
      'assert_candidate_source(investigation_candidate_evaluation_jobs,boolean)'::regprocedure);
    BEGIN
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
         <> length($old${old}$old$) THEN
        RAISE EXCEPTION '候选证据迁移找不到唯一来源判断';
      END IF;
      EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def upgrade() -> None:
    op.execute("""
    CREATE FUNCTION resolve_candidate_review_evidence(
      run_id UUID, target_round UUID, manifest JSONB
    ) RETURNS JSONB AS $$
    DECLARE
      expected_policy CONSTANT TEXT := 'task-evidence-live-dynamic-mcp-v1';
      ref JSONB;
      saved agent_task_evidence%ROWTYPE;
      found_tasks UUID[] := ARRAY[]::uuid[];
      observations JSONB := '[]'::jsonb;
    BEGIN
      IF (manifest->>'role'='reviewer' AND manifest->>'workflow_version'='v3'
          AND manifest->'task_id'='null'::jsonb
          AND manifest->>'investigation_run_id'=run_id::text
          AND manifest->>'evidence_policy_version'=expected_policy
          AND jsonb_typeof(manifest->'materials')='array') IS NOT TRUE THEN
        RETURN NULL;
      END IF;
      FOR ref IN SELECT value FROM jsonb_array_elements(manifest->'materials')
        WHERE value->>'kind'='task_evidence'
      LOOP
        SELECT e.* INTO saved FROM agent_task_evidence e JOIN agent_tasks t ON t.id=e.task_id
        WHERE t.id::text=ref->>'material_id' AND t.investigation_run_id=run_id
          AND t.round_id=target_round AND t.status='succeeded'
          AND e.investigation_run_id=run_id;
        IF NOT FOUND OR saved.task_id=ANY(found_tasks) THEN RETURN NULL; END IF;
        IF (saved.content_sha256=ref->>'content_sha256'
            AND ref->>'version'=expected_policy AND saved.snapshot->>'version'=expected_policy
            AND saved.snapshot->>'data_source_mode'='live'
            AND saved.content_sha256=encode(sha256(convert_to(
                candidate_canonical_json(saved.snapshot),'UTF8')),'hex')
            AND ref->'evidence_ids'=(
                SELECT COALESCE(jsonb_agg(item->'evidence_id' ORDER BY position),'[]'::jsonb)
                FROM jsonb_array_elements(saved.snapshot->'evidence')
                     WITH ORDINALITY AS evidence(item,position)
            )) IS NOT TRUE THEN RETURN NULL; END IF;
        found_tasks:=array_append(found_tasks,saved.task_id);
        observations:=observations||(saved.snapshot->'evidence');
      END LOOP;
      IF cardinality(found_tasks) NOT BETWEEN 1 AND 3
        OR cardinality(found_tasks)<>(SELECT count(*) FROM agent_tasks t
          WHERE t.investigation_run_id=run_id AND t.round_id=target_round)
        OR jsonb_array_length(observations)<>(SELECT count(DISTINCT value->>'evidence_id')
          FROM jsonb_array_elements(observations))
      THEN RETURN NULL; END IF;
      RETURN (SELECT COALESCE(jsonb_agg(value ORDER BY (value->>'evidence_id') COLLATE "C"),
                                         '[]'::jsonb)
              FROM jsonb_array_elements(observations));
    END;
    $$ LANGUAGE plpgsql STABLE STRICT;
    """)
    _replace_candidate_check(_INPUT_EVIDENCE, _SNAPSHOT_EVIDENCE)


def downgrade() -> None:
    _replace_candidate_check(_SNAPSHOT_EVIDENCE, _INPUT_EVIDENCE)
    op.execute("DROP FUNCTION resolve_candidate_review_evidence(UUID,UUID,JSONB)")
