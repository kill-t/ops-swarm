"""固定有界证据分页、部分读取摘要和按页重复准入，不回填旧运行。"""

from alembic import op

revision = "0106_evidence_paging"
down_revision = "0105_evidence_history_dedup"
branch_labels = None
depends_on = None

# 冻结 0105 的完整约束，只替换本次涉及的 live 摘要版本。
_SUMMARY_CONSTRAINTS = {
    "ck_investigation_runs_working_summary_policy": (
        "(working_summary_policy_version IS NULL AND context_policy_version IS DISTINCT "
        "FROM 'summary-context-v1') OR (COALESCE(working_summary_policy_version, '') = "
        "'task-working-summary-v1' AND COALESCE(context_policy_version, '') IN "
        "('evidence-read-v1', 'summary-context-v1'))"
    ),
    "ck_investigation_runs_dynamic_policy": (
        "((workflow_version <> 'v3' AND graph_version IS NULL AND "
        "coordination_policy_version IS NULL) OR (workflow_version = 'v3' AND "
        "data_source_mode = 'frozen' AND COALESCE(graph_version, '') IN "
        "('dynamic-investigation-graph-v1', 'dynamic-investigation-graph-v2', "
        "'dynamic-investigation-graph-v3', 'dynamic-investigation-graph-v4', "
        "'dynamic-investigation-graph-v5', 'dynamic-investigation-graph-v6', "
        "'dynamic-investigation-graph-v7', 'dynamic-investigation-graph-v8', "
        "'dynamic-investigation-graph-v9', 'dynamic-investigation-graph-v10', "
        "'dynamic-investigation-graph-v11', 'dynamic-investigation-graph-v12', "
        "'dynamic-investigation-graph-v13', 'dynamic-investigation-graph-v14', "
        "'dynamic-investigation-graph-v15') AND COALESCE(coordination_policy_version, '') = "
        "'dynamic-coordination-v1' AND call_budget IS NOT NULL AND model_budget IS NOT NULL "
        "AND COALESCE(context_policy_version, '') = 'summary-context-v1' AND "
        "COALESCE(working_summary_policy_version, '') = 'task-working-summary-v1' AND "
        "COALESCE(evidence_policy_version, '') = 'task-evidence-v1' AND prompt_version = "
        "'summary-context-v1' AND COALESCE(model_budget #>> "
        "'{profile,structured_output_method}', '') = 'function_calling')) OR "
        "(workflow_version = 'v3' AND COALESCE(graph_version, '') = "
        "'dynamic-investigation-graph-v16' AND data_source_mode = 'live' AND "
        "COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1' AND "
        "status IN ('queued', 'running', 'failed', 'await_human', 'await_candidate', "
        "'cancelled', 'settled') AND COALESCE(coordination_policy_version, '') = "
        "'dynamic-coordination-v1' AND call_budget IS NOT NULL AND model_budget IS NOT NULL "
        "AND COALESCE(context_policy_version, '') = 'summary-context-v1' AND "
        "COALESCE(working_summary_policy_version, '') = 'task-working-summary-v1' AND "
        "prompt_version = 'summary-context-v1' AND COALESCE(model_budget #>> "
        "'{profile,structured_output_method}', '') = 'function_calling')"
    ),
    "ck_investigation_runs_coordination_experience_policy": (
        "(coordination_experience_policy_version IS NULL OR "
        "(coordination_experience_policy_version = 'coordination-experience-v1' AND "
        "workflow_version = 'v3' AND graph_version = 'dynamic-investigation-graph-v15' AND "
        "data_source_mode = 'frozen' AND context_policy_version = 'summary-context-v1' AND "
        "working_summary_policy_version = 'task-working-summary-v1' AND "
        "evidence_policy_version = 'task-evidence-v1' AND prompt_version = "
        "'summary-context-v1' AND model_budget IS NOT NULL AND COALESCE(model_budget #>> "
        "'{profile,structured_output_method}', '') = 'function_calling')) OR "
        "(coordination_experience_policy_version = 'coordination-experience-v1' AND "
        "workflow_version = 'v3' AND COALESCE(graph_version, '') = "
        "'dynamic-investigation-graph-v16' AND data_source_mode = 'live' AND "
        "COALESCE(evidence_policy_version, '') = 'task-evidence-live-dynamic-mcp-v1' AND "
        "status IN ('queued', 'running', 'failed', 'await_human', 'await_candidate', "
        "'cancelled', 'settled') AND COALESCE(coordination_policy_version, '') = "
        "'dynamic-coordination-v1' AND call_budget IS NOT NULL AND model_budget IS NOT NULL "
        "AND COALESCE(context_policy_version, '') = 'summary-context-v1' AND "
        "COALESCE(working_summary_policy_version, '') = 'task-working-summary-v1' AND "
        "prompt_version = 'summary-context-v1' AND COALESCE(model_budget #>> "
        "'{profile,structured_output_method}', '') = 'function_calling')"
    ),
}


def _summary_constraints(*, paging: bool) -> None:
    old = "COALESCE(working_summary_policy_version, '') = 'task-working-summary-v1'"
    new = (
        "COALESCE(working_summary_policy_version, '') IN "
        "('task-working-summary-v1', 'task-working-summary-page-v2')"
    )
    for name, original in _SUMMARY_CONSTRAINTS.items():
        definition = original
        if paging:
            before, found, after = definition.rpartition(old)
            if not found:
                raise ValueError("分页迁移缺少 live 摘要版本位置")
            definition = before + new + after
        op.execute(f"ALTER TABLE investigation_runs DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE investigation_runs ADD CONSTRAINT {name} CHECK ({definition})")
    versions = "'task-working-summary-v1'"
    if paging:
        versions += ", 'task-working-summary-page-v2'"
    op.execute("""
    ALTER TABLE agent_task_working_summaries DROP CONSTRAINT ck_task_working_summaries_version;
    """)
    op.execute(f"""
    ALTER TABLE agent_task_working_summaries ADD CONSTRAINT ck_task_working_summaries_version
      CHECK (version IN ({versions}));
    """)


def _repeat_constraint(*, paging: bool) -> None:
    policies = "'evidence-repeat-v1'"
    if paging:
        policies += ", 'evidence-repeat-page-v2'"
    op.execute(f"""
    ALTER TABLE investigation_runs DROP CONSTRAINT ck_investigation_runs_evidence_repeat_policy;
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_evidence_repeat_policy
      CHECK (evidence_repeat_policy IS NULL OR
        (evidence_repeat_policy IN ({policies}) AND
         graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
         context_policy_version IS NOT DISTINCT FROM 'summary-context-v1'));
    """)


def _payload_constraint(*, paging: bool) -> None:
    old = "'evidence-history-input-v1'" if paging else "'evidence-page-input-v1'::text, "
    new = "'evidence-page-input-v1'::text, 'evidence-history-input-v1'" if paging else ""
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT;
    BEGIN
      SELECT pg_get_constraintdef(oid) INTO STRICT definition FROM pg_constraint
      WHERE conrelid='investigation_call_reservations'::regclass
        AND conname='ck_call_reservations_loop_payload';
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
        <> length($old${old}$old$) THEN
        RAISE EXCEPTION '证据分页迁移找不到唯一输入版本位置';
      END IF;
      ALTER TABLE investigation_call_reservations DROP CONSTRAINT ck_call_reservations_loop_payload;
      EXECUTE 'ALTER TABLE investigation_call_reservations ADD CONSTRAINT '
        ||'ck_call_reservations_loop_payload '||replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def _history_guard(*, paging: bool) -> None:
    declaration = "read_policy TEXT;" if paging else ""
    selection = ", evidence_read_policy" if paging else ""
    selected = ", read_policy" if paging else ""
    page_guard = ""
    if paging:
        page_guard = """
        IF read_policy IS NOT NULL THEN
          IF read_policy IS DISTINCT FROM 'evidence-page-v1'
            OR NEW.model_input->>'version' IS DISTINCT FROM 'evidence-page-input-v1'
            OR NEW.context_manifest->>'version' IS DISTINCT FROM 'evidence-page-context-v1'
            OR NEW.context_manifest->>'prompt_version' IS DISTINCT FROM 'evidence-page-v1'
            OR NEW.model_allocation->>'prompt_version' IS DISTINCT FROM 'evidence-page-v1' THEN
            RAISE EXCEPTION '专业输入与运行固定分页策略不一致' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        ELSIF NEW.model_input->>'version'='evidence-page-input-v1'
          OR NEW.context_manifest->>'version'='evidence-page-context-v1'
          OR NEW.context_manifest->>'prompt_version'='evidence-page-v1'
          OR NEW.model_allocation->>'prompt_version'='evidence-page-v1' THEN
          RAISE EXCEPTION '专业输入与运行固定分页策略不一致' USING ERRCODE='23514';
        END IF;
        """
    op.execute(f"""
    CREATE OR REPLACE FUNCTION guard_evidence_history_input() RETURNS trigger AS $$
    DECLARE policy TEXT; expected_input TEXT; {declaration}
    BEGIN
      IF NEW.kind='model' AND NEW.operation IN
        ('analyze_log','analyze_metric','analyze_change') THEN
        SELECT evidence_history_policy{selection} INTO STRICT policy{selected}
          FROM investigation_runs WHERE id=NEW.investigation_run_id;
        {page_guard}
        expected_input := CASE policy
          WHEN 'evidence-history-preview-v1' THEN 'evidence-history-input-v1'
          WHEN 'evidence-history-dedup-v2' THEN 'evidence-history-input-v2'
          ELSE NULL END;
        IF policy IS NULL THEN
          IF COALESCE(NEW.model_input->>'version','') IN
              ('evidence-history-input-v1','evidence-history-input-v2')
            OR COALESCE(NEW.context_manifest->>'version','') IN
              ('evidence-history-preview-v1','evidence-history-dedup-v2')
            OR COALESCE(NEW.context_manifest->>'prompt_version','') IN
              ('evidence-history-preview-v1','evidence-history-dedup-v2')
            OR COALESCE(NEW.model_allocation->>'prompt_version','') IN
              ('evidence-history-preview-v1','evidence-history-dedup-v2') THEN
            RAISE EXCEPTION '专业输入与运行固定历史策略不一致' USING ERRCODE='23514';
          END IF;
        ELSIF expected_input IS NULL
          OR NEW.model_input->>'version' IS DISTINCT FROM expected_input
          OR NEW.context_manifest->>'version' IS DISTINCT FROM policy
          OR NEW.context_manifest->>'prompt_version' IS DISTINCT FROM policy
          OR NEW.model_allocation->>'prompt_version' IS DISTINCT FROM policy THEN
          RAISE EXCEPTION '专业输入与运行固定历史策略不一致' USING ERRCODE='23514';
        END IF;
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    """)


def _repeat_guard(*, paging: bool) -> None:
    offset_guard = ""
    offset_match = ""
    if paging:
        offset_guard = """
      IF policy='evidence-repeat-page-v2' AND NEW.tool_request->'arguments' ? 'offset' THEN
        IF jsonb_typeof(NEW.tool_request->'arguments'->'offset') IS DISTINCT FROM 'number'
          OR COALESCE(NEW.tool_request->'arguments'->>'offset','') !~ '^(0|[1-9][0-9]{0,4})$'
          THEN
          RAISE EXCEPTION '分页偏移必须为有界整数' USING ERRCODE='23514';
        END IF;
        IF (NEW.tool_request->'arguments'->>'offset')::numeric > 16384 THEN
          RAISE EXCEPTION '分页偏移必须为有界整数' USING ERRCODE='23514';
        END IF;
      END IF;
        """
        offset_match = """
          AND (policy<>'evidence-repeat-page-v2' OR
            COALESCE(c.tool_request->'arguments'->>'offset','0')=
              COALESCE(NEW.tool_request->'arguments'->>'offset','0'))
        """
    op.execute(f"""
    CREATE OR REPLACE FUNCTION guard_evidence_repeat_admission() RETURNS trigger AS $$
    DECLARE policy TEXT; previous_policy TEXT;
    BEGIN
      SELECT evidence_repeat_policy INTO STRICT policy FROM investigation_runs
        WHERE id=NEW.investigation_run_id;
      IF TG_OP='UPDATE' THEN
        SELECT evidence_repeat_policy INTO STRICT previous_policy FROM investigation_runs
          WHERE id=OLD.investigation_run_id;
        IF (policy IS NOT NULL OR previous_policy IS NOT NULL) AND
          ROW(NEW.investigation_run_id,NEW.task_id,NEW.task_attempt_id,
              NEW.kind,NEW.operation,NEW.tool_request) IS DISTINCT FROM
          ROW(OLD.investigation_run_id,OLD.task_id,OLD.task_attempt_id,
              OLD.kind,OLD.operation,OLD.tool_request) THEN
          RAISE EXCEPTION '固定重复策略的调用准入身份不能修改' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
      END IF;
      IF policy IS NULL OR NEW.kind<>'tool' OR NEW.operation NOT IN
        ('read_log_evidence','read_metric_evidence','read_change_evidence') THEN
        RETURN NEW;
      END IF;
      {offset_guard}
      PERFORM 1 FROM work_items WHERE investigation_run_id=NEW.investigation_run_id
        FOR UPDATE;
      IF (SELECT count(*) FROM investigation_call_reservations c
        WHERE c.investigation_run_id=NEW.investigation_run_id
          AND c.task_id=NEW.task_id AND c.task_attempt_id=NEW.task_attempt_id
          AND c.kind='tool' AND c.operation IN
            ('read_log_evidence','read_metric_evidence','read_change_evidence')
          AND c.tool_request->'arguments'->>'evidence_id'=
              NEW.tool_request->'arguments'->>'evidence_id'
          AND c.tool_request->'arguments'->>'snapshot_sha256'=
              NEW.tool_request->'arguments'->>'snapshot_sha256'
          {offset_match}) >= 3 THEN
        RAISE EXCEPTION '同一尝试的相同证据读取已达三次上限'
          USING ERRCODE='23514', CONSTRAINT='ck_evidence_read_repeat_limit';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    """)


def upgrade() -> None:
    op.execute("""
    ALTER TABLE investigation_runs ADD COLUMN evidence_read_policy VARCHAR(32);
    ALTER TABLE investigation_runs ADD CONSTRAINT ck_investigation_runs_evidence_read_policy CHECK (
      (evidence_read_policy IS NULL AND
       working_summary_policy_version IS DISTINCT FROM 'task-working-summary-page-v2' AND
       evidence_repeat_policy IS DISTINCT FROM 'evidence-repeat-page-v2') OR
      (evidence_read_policy IS NOT DISTINCT FROM 'evidence-page-v1' AND
       workflow_version IS NOT DISTINCT FROM 'v3' AND
       graph_version IS NOT DISTINCT FROM 'dynamic-investigation-graph-v16' AND
       data_source_mode IS NOT DISTINCT FROM 'live' AND
       context_policy_version IS NOT DISTINCT FROM 'summary-context-v1' AND
       evidence_history_policy IS NOT DISTINCT FROM 'evidence-history-dedup-v2' AND
       evidence_repeat_policy IS NOT DISTINCT FROM 'evidence-repeat-page-v2' AND
       working_summary_policy_version IS NOT DISTINCT FROM 'task-working-summary-page-v2'));
    CREATE FUNCTION guard_evidence_read_policy() RETURNS trigger AS $$
    BEGIN
      IF NEW.evidence_read_policy IS DISTINCT FROM OLD.evidence_read_policy THEN
        RAISE EXCEPTION '运行创建后不能变更证据读取策略' USING ERRCODE='23514';
      END IF;
      RETURN NEW;
    END $$ LANGUAGE plpgsql;
    CREATE TRIGGER investigation_runs_evidence_read_policy_guard BEFORE UPDATE
      ON investigation_runs FOR EACH ROW EXECUTE FUNCTION guard_evidence_read_policy();
    """)
    _repeat_constraint(paging=True)
    _summary_constraints(paging=True)
    _history_guard(paging=True)
    _repeat_guard(paging=True)
    _payload_constraint(paging=True)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_runs, investigation_call_reservations, agent_task_working_summaries
      IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_runs WHERE evidence_read_policy IS NOT NULL
          OR evidence_repeat_policy='evidence-repeat-page-v2'
          OR working_summary_policy_version='task-working-summary-page-v2')
        OR EXISTS (SELECT 1 FROM investigation_call_reservations
          WHERE model_input->>'version'='evidence-page-input-v1'
            OR context_manifest->>'version'='evidence-page-context-v1'
            OR context_manifest->>'prompt_version'='evidence-page-v1'
            OR model_allocation->>'prompt_version'='evidence-page-v1')
        OR EXISTS (SELECT 1 FROM agent_task_working_summaries
          WHERE version='task-working-summary-page-v2'
            OR summary->>'version'='task-working-summary-page-v2') THEN
        RAISE EXCEPTION '不能删除已固定的证据分页策略或部分读取审计';
      END IF;
    END $$;
    """)
    _history_guard(paging=False)
    _repeat_guard(paging=False)
    _payload_constraint(paging=False)
    _summary_constraints(paging=False)
    _repeat_constraint(paging=False)
    op.execute("""
    DROP TRIGGER investigation_runs_evidence_read_policy_guard ON investigation_runs;
    DROP FUNCTION guard_evidence_read_policy();
    ALTER TABLE investigation_runs DROP COLUMN evidence_read_policy;
    """)
