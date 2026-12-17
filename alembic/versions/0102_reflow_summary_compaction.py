"""为新现场运行固定可逆工作摘要投影，保留旧输入逐字重建。"""

from alembic import op

revision = "0102_reflow_summary_compaction"
down_revision = "0101_live_disposition_report"
branch_labels = None
depends_on = None

_COMPACTION = """
CREATE FUNCTION reflow_compact_summaries(items JSONB, expected_run TEXT) RETURNS JSONB AS $$
DECLARE item JSONB; summary JSONB; entry JSONB; rows JSONB; result JSONB := '[]'::jsonb;
  identities TEXT[] := ARRAY[]::text[];
  fields TEXT[] := ARRAY['call_id','attempt_id','sequence','invocation_index',
    'kind','operation','status','error_code'];
BEGIN
  IF jsonb_typeof(items) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
  IF jsonb_array_length(items) NOT BETWEEN 1 AND 3 THEN RETURN NULL; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(items) LOOP
    IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR NOT (item ?& ARRAY[
      'task_id','investigation_run_id','attempt_id','version','summary','content_sha256','created_at'])
      OR item-ARRAY['task_id','investigation_run_id','attempt_id','version','summary',
        'content_sha256','created_at'] <> '{}'::jsonb THEN RETURN NULL; END IF;
    summary:=item->'summary';
    IF jsonb_typeof(summary) IS DISTINCT FROM 'object' OR NOT (summary ?& ARRAY[
      'version','investigation_run_id','task_id','attempt_id','assignment','report','result_sha256',
      'source_call_id','source_result_sha256','evidence_catalog','read_evidence_ids','calls'])
      OR summary-ARRAY['version','investigation_run_id','task_id','attempt_id','assignment',
        'report','result_sha256','source_call_id','source_result_sha256','evidence_catalog',
        'read_evidence_ids','calls'] <> '{}'::jsonb THEN RETURN NULL; END IF;
    IF item->>'version' IS DISTINCT FROM 'task-working-summary-v1'
      OR item->'version' IS DISTINCT FROM summary->'version'
      OR item->'task_id' IS DISTINCT FROM summary->'task_id'
      OR item->'attempt_id' IS DISTINCT FROM summary->'attempt_id'
      OR item->'investigation_run_id' IS DISTINCT FROM summary->'investigation_run_id'
      OR item->>'investigation_run_id' IS DISTINCT FROM expected_run
      OR item->>'content_sha256' IS DISTINCT FROM encode(sha256(convert_to(
        candidate_canonical_json(summary),'UTF8')),'hex')
      OR item->>'task_id'=ANY(identities) THEN RETURN NULL; END IF;
    identities:=array_append(identities,item->>'task_id');
    IF jsonb_typeof(summary->'calls') IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
    IF jsonb_array_length(summary->'calls') NOT BETWEEN 1 AND 160 THEN RETURN NULL; END IF;
    rows:='[]'::jsonb;
    FOR entry IN SELECT value FROM jsonb_array_elements(summary->'calls') LOOP
      IF jsonb_typeof(entry) IS DISTINCT FROM 'object' OR NOT (entry ?& fields)
        OR entry-fields <> '{}'::jsonb THEN RETURN NULL; END IF;
      rows:=rows||jsonb_build_array(jsonb_build_array(entry->'call_id',entry->'attempt_id',
        entry->'sequence',entry->'invocation_index',entry->'kind',entry->'operation',
        entry->'status',entry->'error_code'));
    END LOOP;
    result:=result||jsonb_build_array(jsonb_build_object(
      'view_version','working-summary-compact-v1','content_sha256',item->'content_sha256',
      'created_at',item->'created_at','summary',(summary-'calls')||jsonb_build_object(
        'call_fields',to_jsonb(fields),'calls',rows)));
  END LOOP;
  RETURN result;
END;
$$ LANGUAGE plpgsql IMMUTABLE STRICT;
"""

_EDITS = (
    (
        "IF original->>'input_policy' IS DISTINCT FROM 'reflow-projection-v1' THEN",
        "IF original->>'input_policy' IS NULL OR original->>'input_policy' "
        "NOT IN ('reflow-projection-v1','reflow-projection-v2') THEN",
    ),
    (
        "'working_summaries',prior->'working_summaries'",
        "'working_summaries',CASE WHEN original->>'input_policy'='reflow-projection-v2' "
        "THEN reflow_compact_summaries(prior->'working_summaries',"
        "source->>'investigation_run_id') ELSE prior->'working_summaries' END",
    ),
    (
        "  IF prior->'evidence' IS DISTINCT FROM candidate->'evidence' THEN",
        "  IF original->>'input_policy'='reflow-projection-v2' AND "
        "(history->'working_summaries' IS NULL OR "
        "history->'working_summaries'='null'::jsonb) THEN RETURN NULL; END IF;\n"
        "  IF prior->'evidence' IS DISTINCT FROM candidate->'evidence' THEN",
    ),
)


def _edit_projection(*, reverse: bool = False) -> None:
    edits = tuple((new, old) for old, new in reversed(_EDITS)) if reverse else _EDITS
    for old, new in edits:
        op.execute(f"""
        DO $migration$
        DECLARE definition TEXT := pg_get_functiondef('reflow_project_source(jsonb)'::regprocedure);
        BEGIN
          IF length(definition)-length(replace(definition, $old${old}$old$, ''))
            <> length($old${old}$old$) THEN
            RAISE EXCEPTION '工作摘要压缩迁移找不到唯一投影位置';
          END IF;
          EXECUTE replace(definition, $old${old}$old$, $new${new}$new$);
        END $migration$;
        """)


def _replace_constraint(*, compact: bool) -> None:
    policies = (
        "'reflow-projection-v1','reflow-projection-v2'" if compact else "'reflow-projection-v1'"
    )
    op.execute(f"""
    ALTER TABLE investigation_runs DROP CONSTRAINT ck_investigation_runs_reflow_input_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_reflow_input_policy CHECK (
      reflow_input_policy IS NULL OR (reflow_input_policy IN ({policies})
        AND graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16')
    );
    """)


def upgrade() -> None:
    op.execute(_COMPACTION)
    _edit_projection()
    _replace_constraint(compact=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE reflow_input_policy='reflow-projection-v2')
        THEN RAISE EXCEPTION '不能降级已有运行固定的摘要压缩策略'; END IF;
    END $$;
    """)
    _edit_projection(reverse=True)
    op.execute("DROP FUNCTION reflow_compact_summaries(JSONB,TEXT)")
    _replace_constraint(compact=False)
