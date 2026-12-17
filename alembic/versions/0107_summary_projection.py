"""固定根阶段无损摘要投影版本，保留旧输入及其审计身份。"""

from alembic import op

revision = "0107_summary_projection"
down_revision = "0106_evidence_paging"
branch_labels = None
depends_on = None

_PROMPTS = (
    "'open-hypothesis-synthesis-projection-v1', "
    "'follow-up-synthesis-projection-v1', 'third-round-synthesis-projection-v1', "
    "'hypothesis-review-projection-v1', 'follow-up-review-projection-v1', "
    "'third-round-review-projection-v1'"
)


# 冻结0102定义用于原样降级；不在运行时检索或替换数据库函数正文。

_LEGACY_COMPACTION = """
CREATE OR REPLACE FUNCTION reflow_compact_summaries(items JSONB, expected_run TEXT) RETURN\
S JSONB AS $$
DECLARE item JSONB; summary JSONB; entry JSONB; rows JSONB; result JSONB := '[]'::jsonb;
  identities TEXT[] := ARRAY[]::text[];
  fields TEXT[] := ARRAY['call_id','attempt_id','sequence','invocation_index',
    'kind','operation','status','error_code'];
BEGIN
  IF jsonb_typeof(items) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
  IF jsonb_array_length(items) NOT BETWEEN 1 AND 3 THEN RETURN NULL; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(items) LOOP
    IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR NOT (item ?& ARRAY[
      'task_id','investigation_run_id','attempt_id','version','summary','content_sha256','\
created_at'])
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

_LEGACY_PROJECTION = """
CREATE OR REPLACE FUNCTION reflow_project_source(source JSONB) RETURNS JSONB AS $$
DECLARE original JSONB; candidate JSONB; prior JSONB; history JSONB;
  messages JSONB; materials JSONB; projected JSONB;
BEGIN
  SELECT value->'content' INTO original FROM jsonb_array_elements(source->'materials')
    WHERE value->>'kind'='original_investigation';
  IF NOT (original ? 'input_policy') THEN RETURN source; END IF;
  IF original->>'input_policy' IS NULL OR original->>'input_policy' NOT IN ('reflow-projec\
tion-v1','reflow-projection-v2') THEN RETURN NULL; END IF;
  candidate:=original->'candidate_source';
  SELECT jsonb_agg(value->'content') INTO messages
    FROM jsonb_array_elements(candidate#>'{prior_input,messages}') WHERE value->>'role'='user';
  IF jsonb_array_length(messages) IS DISTINCT FROM 1 THEN RETURN NULL; END IF;
  BEGIN
    prior:=(messages->>0)::jsonb;
  EXCEPTION WHEN invalid_text_representation THEN
    RETURN NULL;
  END;
  IF jsonb_typeof(prior) IS DISTINCT FROM 'object' OR NOT (
    prior ?& ARRAY['incident','task_context','working_summaries','evidence','open_hypothesis']
    AND prior-ARRAY['incident','task_context','working_summaries','evidence','open_hypothesis',
      'output_json_schema']
      ='{}'::jsonb
  ) THEN RETURN NULL; END IF;
  history:=jsonb_build_object(
    'incident',prior->'incident','task_context',prior->'task_context',
    'working_summaries',CASE WHEN original->>'input_policy'='reflow-projection-v2' THEN re\
flow_compact_summaries(prior->'working_summaries',source->>'investigation_run_id') ELSE pr\
ior->'working_summaries' END,'evidence',candidate->'evidence',
    'hypothesis',candidate->'hypothesis','failed_calls',original->'failed_calls',
    'input_policy',original->'input_policy');
  IF original->>'input_policy'='reflow-projection-v2' AND (history->'working_summaries' IS\
 NULL OR history->'working_summaries'='null'::jsonb) THEN RETURN NULL; END IF;
  IF prior->'evidence' IS DISTINCT FROM candidate->'evidence' THEN
    history:=history||jsonb_build_object('prior_evidence',prior->'evidence');
  END IF;
  IF prior->'open_hypothesis' IS DISTINCT FROM candidate->'hypothesis' THEN
    history:=history||jsonb_build_object('prior_open_hypothesis',prior->'open_hypothesis');
  END IF;
  IF candidate->'human_route' <> 'null'::jsonb THEN
    history:=history||jsonb_build_object(
      'unresolved_constraints',candidate#>'{human_route,decision,unresolved_constraints}');
  END IF;
  SELECT jsonb_agg(CASE value->>'kind'
    WHEN 'original_investigation' THEN jsonb_set(value,'{content}',history)
    WHEN 'execution' THEN jsonb_set(value,'{content}',
      jsonb_build_object('result',value#>'{content,result}'))
    WHEN 'admission' THEN value-'content'
    ELSE value END ORDER BY ordinal) INTO materials
    FROM jsonb_array_elements(source->'materials') WITH ORDINALITY AS item(value,ordinal);

  projected:=jsonb_build_object(
    'version',source->'version','investigation_run_id',source->'investigation_run_id',
    'next_round_number',source->'next_round_number','existing_task_count',source->'existin\
g_task_count',
    'maximum_tasks',source->'maximum_tasks','coordination_policy',source->'coordination_policy',
    'materials',materials);
  IF source ? 'professionals' THEN
    projected:=projected||jsonb_build_object('professionals',(
      SELECT jsonb_agg(jsonb_build_object('task_id',value->'task_id',
        'assignment',value->'assignment','effective_window',value->'effective_window',
        'evidence',value->'evidence','report',value#>'{result,report}') ORDER BY ordinal)
      FROM jsonb_array_elements(source->'professionals') WITH ORDINALITY AS item(value,ordinal)
    ));
  END IF;
  IF source ? 'synthesis_result' THEN
    projected:=projected||jsonb_build_object('synthesis_result',source->'synthesis_result');
  END IF;
  RETURN projected;
END;
$$ LANGUAGE plpgsql IMMUTABLE STRICT;
"""

_COMPACTION = """
CREATE OR REPLACE FUNCTION reflow_compact_summaries(items JSONB, expected_run TEXT)
  RETURNS JSONB AS $$
DECLARE item JSONB; summary JSONB; entry JSONB; rows JSONB; result JSONB := '[]'::jsonb;
  summary_fields TEXT[];
  identities TEXT[] := ARRAY[]::text[];
  fields TEXT[] := ARRAY['call_id','attempt_id','sequence','invocation_index',
    'kind','operation','status','error_code'];
BEGIN
  IF jsonb_typeof(items) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
  IF jsonb_array_length(items) NOT BETWEEN 1 AND 3 THEN RETURN NULL; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(items) LOOP
    IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR NOT (item ?& ARRAY[
      'task_id','investigation_run_id','attempt_id','version','summary','content_sha256',
  'created_at'])
      OR item-ARRAY['task_id','investigation_run_id','attempt_id','version','summary',
        'content_sha256','created_at'] <> '{}'::jsonb THEN RETURN NULL; END IF;
    summary:=item->'summary';
    summary_fields:=ARRAY[
      'version','investigation_run_id','task_id','attempt_id','assignment','report','result_sha256',
      'source_call_id','source_result_sha256','evidence_catalog','read_evidence_ids','calls'];
    IF item->>'version'='task-working-summary-page-v2' THEN
      summary_fields:=array_append(summary_fields,'read_coverage');
    END IF;
    IF jsonb_typeof(summary) IS DISTINCT FROM 'object' OR NOT (summary ?& summary_fields)
      OR summary-summary_fields <> '{}'::jsonb THEN RETURN NULL; END IF;
    IF COALESCE(item->>'version','') NOT IN ('task-working-summary-v1',
  'task-working-summary-page-v2')
      OR item->'version' IS DISTINCT FROM summary->'version'
      OR item->'task_id' IS DISTINCT FROM summary->'task_id'
      OR item->'attempt_id' IS DISTINCT FROM summary->'attempt_id'
      OR item->'investigation_run_id' IS DISTINCT FROM summary->'investigation_run_id'
      OR item->'investigation_run_id' IS DISTINCT FROM to_jsonb(expected_run)
      OR item->'content_sha256' IS DISTINCT FROM to_jsonb(encode(sha256(convert_to(
        candidate_canonical_json(summary),'UTF8')),'hex'))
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

_RESTORE = """
CREATE FUNCTION summary_projection_restore(items JSONB, expected_run TEXT) RETURNS JSONB AS $$
DECLARE item JSONB; summary JSONB; call_row JSONB; calls JSONB; full_item JSONB;
  result JSONB := '[]'::jsonb;
  fields TEXT[] := ARRAY['call_id','attempt_id','sequence','invocation_index',
    'kind','operation','status','error_code'];
BEGIN
  IF jsonb_typeof(items) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
  IF jsonb_array_length(items) NOT BETWEEN 1 AND 3 THEN RETURN NULL; END IF;
  FOR item IN SELECT value FROM jsonb_array_elements(items) LOOP
    IF jsonb_typeof(item) IS DISTINCT FROM 'object' THEN RETURN NULL; END IF;
    IF NOT (item ?& ARRAY['view_version','content_sha256','created_at','summary'])
      OR item-ARRAY['view_version','content_sha256','created_at','summary'] <> '{}'::jsonb
      OR item->'view_version' IS DISTINCT FROM '"working-summary-compact-v1"'::jsonb
      THEN RETURN NULL; END IF;
    summary:=item->'summary';
    IF jsonb_typeof(summary) IS DISTINCT FROM 'object' THEN RETURN NULL; END IF;
    IF summary->'call_fields' IS DISTINCT FROM to_jsonb(fields)
      OR jsonb_typeof(summary->'calls') IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
    IF jsonb_array_length(summary->'calls') NOT BETWEEN 1 AND 160 THEN RETURN NULL; END IF;
    calls:='[]'::jsonb;
    FOR call_row IN SELECT value FROM jsonb_array_elements(summary->'calls') LOOP
      IF jsonb_typeof(call_row) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
      IF jsonb_array_length(call_row) <> 8 THEN RETURN NULL; END IF;
      calls:=calls||jsonb_build_array(jsonb_build_object(
        'call_id',call_row->0,'attempt_id',call_row->1,'sequence',call_row->2,'invocation_\
index',call_row->3,
        'kind',call_row->4,'operation',call_row->5,'status',call_row->6,'error_code',call_row->7));
    END LOOP;
    summary:=(summary-'call_fields')||jsonb_build_object('calls',calls);
    full_item:=jsonb_build_object(
      'task_id',summary->'task_id','investigation_run_id',summary->'investigation_run_id',
      'attempt_id',summary->'attempt_id','version',summary->'version','summary',summary,
      'content_sha256',item->'content_sha256','created_at',item->'created_at');
    result:=result||jsonb_build_array(full_item);
  END LOOP;
  -- 复用完整摘要检查：精确字段、原散列、运行归属、重复身份与调用形状均须保持。
  IF reflow_compact_summaries(result,expected_run) IS NULL THEN RETURN NULL; END IF;
  RETURN result;
END;
$$ LANGUAGE plpgsql IMMUTABLE STRICT;
"""

_PROJECTION = """
CREATE OR REPLACE FUNCTION reflow_project_source(source JSONB) RETURNS JSONB AS $$
DECLARE original JSONB; candidate JSONB; prior JSONB; history JSONB;
  messages JSONB; materials JSONB; projected JSONB; restored JSONB;
BEGIN
  SELECT value->'content' INTO original FROM jsonb_array_elements(source->'materials')
    WHERE value->>'kind'='original_investigation';
  IF NOT (original ? 'input_policy') THEN RETURN source; END IF;
  IF original->>'input_policy' IS NULL OR original->>'input_policy' NOT IN
  ('reflow-projection-v1','reflow-projection-v2') THEN RETURN NULL; END IF;
  candidate:=original->'candidate_source';
  SELECT jsonb_agg(value->'content') INTO messages
    FROM jsonb_array_elements(candidate#>'{prior_input,messages}') WHERE value->>'role'='user';
  IF jsonb_array_length(messages) IS DISTINCT FROM 1 THEN RETURN NULL; END IF;
  BEGIN
    prior:=(messages->>0)::jsonb;
  EXCEPTION WHEN invalid_text_representation THEN
    RETURN NULL;
  END;
  IF prior ? 'input_view' THEN
    IF prior->'input_view' IS DISTINCT FROM '"summary-projection-v1"'::jsonb THEN
      RETURN NULL;
    END IF;
    restored:=summary_projection_restore(prior->'working_summaries',
      source->>'investigation_run_id');
    IF restored IS NULL THEN RETURN NULL; END IF;
    prior:=(prior-'input_view')||jsonb_build_object('working_summaries',restored);
  ELSIF jsonb_typeof(prior->'working_summaries')='array' THEN
    IF EXISTS (SELECT 1 FROM jsonb_array_elements(prior->'working_summaries') AS item(value)
      WHERE jsonb_typeof(value)='object' AND (value ? 'view_version'
        OR (jsonb_typeof(value->'summary')='object' AND value->'summary' ? 'call_fields')))
      THEN RETURN NULL; END IF;
  END IF;
  IF jsonb_typeof(prior) IS DISTINCT FROM 'object' OR NOT (
    prior ?& ARRAY['incident','task_context','working_summaries','evidence','open_hypothesis']
    AND prior-ARRAY['incident','task_context','working_summaries','evidence','open_hypothesis',
      'output_json_schema']
      ='{}'::jsonb
  ) THEN RETURN NULL; END IF;
  history:=jsonb_build_object(
    'incident',prior->'incident','task_context',prior->'task_context',
    'working_summaries',CASE WHEN original->>'input_policy'='reflow-projection-v2' THEN
  reflow_compact_summaries(prior->'working_summaries',source->>'investigation_run_id')
  ELSE prior->'working_summaries' END,'evidence',candidate->'evidence',
    'hypothesis',candidate->'hypothesis','failed_calls',original->'failed_calls',
    'input_policy',original->'input_policy');
  IF original->>'input_policy'='reflow-projection-v2' AND (history->'working_summaries' IS
  NULL OR history->'working_summaries'='null'::jsonb) THEN RETURN NULL; END IF;
  IF prior->'evidence' IS DISTINCT FROM candidate->'evidence' THEN
    history:=history||jsonb_build_object('prior_evidence',prior->'evidence');
  END IF;
  IF prior->'open_hypothesis' IS DISTINCT FROM candidate->'hypothesis' THEN
    history:=history||jsonb_build_object('prior_open_hypothesis',prior->'open_hypothesis');
  END IF;
  IF candidate->'human_route' <> 'null'::jsonb THEN
    history:=history||jsonb_build_object(
      'unresolved_constraints',candidate#>'{human_route,decision,unresolved_constraints}');
  END IF;
  SELECT jsonb_agg(CASE value->>'kind'
    WHEN 'original_investigation' THEN jsonb_set(value,'{content}',history)
    WHEN 'execution' THEN jsonb_set(value,'{content}',
      jsonb_build_object('result',value#>'{content,result}'))
    WHEN 'admission' THEN value-'content'
    ELSE value END ORDER BY ordinal) INTO materials
    FROM jsonb_array_elements(source->'materials') WITH ORDINALITY AS item(value,ordinal);

  projected:=jsonb_build_object(
    'version',source->'version','investigation_run_id',source->'investigation_run_id',
    'next_round_number',source->'next_round_number','existing_task_count',
  source->'existing_task_count',
    'maximum_tasks',source->'maximum_tasks','coordination_policy',source->'coordination_policy',
    'materials',materials);
  IF source ? 'professionals' THEN
    projected:=projected||jsonb_build_object('professionals',(
      SELECT jsonb_agg(jsonb_build_object('task_id',value->'task_id',
        'assignment',value->'assignment','effective_window',value->'effective_window',
        'evidence',value->'evidence','report',value#>'{result,report}') ORDER BY ordinal)
      FROM jsonb_array_elements(source->'professionals') WITH ORDINALITY AS item(value,ordinal)
    ));
  END IF;
  IF source ? 'synthesis_result' THEN
    projected:=projected||jsonb_build_object('synthesis_result',source->'synthesis_result');
  END IF;
  RETURN projected;
END;
$$ LANGUAGE plpgsql IMMUTABLE STRICT;
"""


def upgrade() -> None:
    op.execute(_COMPACTION)
    op.execute(_RESTORE)
    op.execute(_PROJECTION)
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN summary_input_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_summary_input_policy
      CHECK (summary_input_policy IS NULL OR
        (summary_input_policy IS NOT DISTINCT FROM 'summary-projection-v1' AND
         workflow_version IS NOT DISTINCT FROM 'v3' AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         data_source_mode IS NOT DISTINCT FROM 'live' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND
         evidence_policy_version IS NOT DISTINCT FROM 'task-evidence-live-dynamic-mcp-v1' AND
         COALESCE(working_summary_policy_version, '') IN
           ('task-working-summary-v1', 'task-working-summary-page-v2')));
    CREATE FUNCTION guard_summary_input_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.summary_input_policy IS DISTINCT FROM OLD.summary_input_policy THEN
        RAISE EXCEPTION '运行创建后不能变更根阶段摘要策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_summary_input_policy_guard BEFORE UPDATE
      ON investigation_runs FOR EACH ROW EXECUTE FUNCTION guard_summary_input_policy();
    """)
    op.execute(f"""
    CREATE FUNCTION guard_summary_projection_input() RETURNS trigger AS $$
    DECLARE policy TEXT; expected_prompt TEXT; expected_role TEXT;
    BEGIN
      IF NEW.kind='model' AND NEW.operation IN ('synthesize','review') THEN
        SELECT summary_input_policy INTO STRICT policy FROM investigation_runs
          WHERE id=NEW.investigation_run_id;
        IF policy IS NULL THEN
          IF NEW.context_manifest->>'version'='summary-projection-v1'
            OR COALESCE(NEW.context_manifest->>'prompt_version','') IN ({_PROMPTS})
            OR COALESCE(NEW.model_allocation->>'prompt_version','') IN ({_PROMPTS}) THEN
            RAISE EXCEPTION '根阶段输入与运行固定摘要策略不一致' USING ERRCODE='23514';
          END IF;
        ELSE
          expected_role := CASE NEW.operation
            WHEN 'synthesize' THEN 'synthesis' ELSE 'reviewer' END;
          expected_prompt := CASE
            WHEN NEW.operation='synthesize' THEN CASE NEW.context_manifest->>'role_version'
              WHEN 'dynamic-synthesis-v1' THEN 'open-hypothesis-synthesis-projection-v1'
              WHEN 'dynamic-follow-up-synthesis-v1' THEN 'follow-up-synthesis-projection-v1'
              WHEN 'dynamic-third-round-synthesis-v1' THEN 'third-round-synthesis-projection-v1'
              ELSE NULL END
            ELSE CASE NEW.context_manifest->>'role_version'
              WHEN 'independent-review-v1' THEN 'hypothesis-review-projection-v1'
              WHEN 'independent-follow-up-review-v1' THEN 'follow-up-review-projection-v1'
              WHEN 'independent-third-round-review-v1' THEN 'third-round-review-projection-v1'
              ELSE NULL END END;
          IF policy IS DISTINCT FROM 'summary-projection-v1' OR expected_prompt IS NULL
            OR NEW.context_manifest->>'version' IS DISTINCT FROM policy
            OR NEW.context_manifest->>'role' IS DISTINCT FROM expected_role
            OR NEW.context_manifest->>'prompt_version' IS DISTINCT FROM expected_prompt
            OR NEW.model_allocation->>'prompt_version' IS DISTINCT FROM expected_prompt THEN
            RAISE EXCEPTION '根阶段输入与运行固定摘要策略不一致' USING ERRCODE='23514';
          END IF;
        END IF;
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_calls_summary_projection_input_guard BEFORE INSERT OR UPDATE
      ON investigation_call_reservations FOR EACH ROW
      EXECUTE FUNCTION guard_summary_projection_input();
    """)


def downgrade() -> None:
    op.execute(f"""
    LOCK TABLE investigation_runs, investigation_call_reservations, investigation_reflow_jobs
      IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE summary_input_policy IS NOT NULL)
        OR EXISTS (SELECT 1 FROM investigation_reflow_jobs j
          JOIN investigation_runs r ON r.id=j.investigation_run_id
          WHERE j.packet IS NOT NULL AND r.evidence_read_policy='evidence-page-v1'
            AND r.reflow_input_policy='reflow-projection-v2')
        OR EXISTS (SELECT 1 FROM investigation_call_reservations
          WHERE context_manifest->>'version'='summary-projection-v1'
            OR COALESCE(context_manifest->>'prompt_version','') IN ({_PROMPTS})
            OR COALESCE(model_allocation->>'prompt_version','') IN ({_PROMPTS})) THEN
        RAISE EXCEPTION '不能删除已固定的根阶段摘要策略或输入审计';
      END IF;
    END $$;
    DROP TRIGGER investigation_calls_summary_projection_input_guard
      ON investigation_call_reservations;
    DROP FUNCTION guard_summary_projection_input();
    DROP TRIGGER investigation_runs_summary_input_policy_guard ON investigation_runs;
    DROP FUNCTION guard_summary_input_policy();
    ALTER TABLE investigation_runs DROP COLUMN summary_input_policy;
    """)

    op.execute(_LEGACY_PROJECTION)
    op.execute(_LEGACY_COMPACTION)
    op.execute("DROP FUNCTION summary_projection_restore(JSONB,TEXT)")
