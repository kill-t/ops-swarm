"""原生回流核对部署镜像身份视图后使用完整候选证据。"""

from alembic import op

revision = "0109_review_artifact_refs"
down_revision = "0108_candidate_review_evidence"
branch_labels = None
depends_on = None

_CHECK = "  IF jsonb_typeof(prior) IS DISTINCT FROM 'object' OR NOT ("
_RESTORE = (
    """  IF prior ? 'evidence_view' THEN
    IF prior->'evidence_view' IS DISTINCT FROM '"deployment-artifact-refs-v1"'::jsonb THEN
      RETURN NULL;
    END IF;
    restored:=project_review_deployment_evidence(candidate->'evidence');
    IF restored IS NULL OR restored=candidate->'evidence'
      OR prior->'evidence' IS DISTINCT FROM restored THEN RETURN NULL; END IF;
    prior:=jsonb_set(prior-'evidence_view','{evidence}',candidate->'evidence');
  END IF;
"""
    + _CHECK
)


def _replace_restore(old: str, new: str) -> None:
    op.execute(f"""
    DO $migration$
    DECLARE definition TEXT := pg_get_functiondef('reflow_project_source(jsonb)'::regprocedure);
    BEGIN
      IF length(definition)-length(replace(definition,$old${old}$old$,''))
         <> length($old${old}$old$) THEN
        RAISE EXCEPTION '回流证据视图迁移找不到唯一还原位置';
      END IF;
      EXECUTE replace(definition,$old${old}$old$,$new${new}$new$);
    END $migration$;
    """)


def upgrade() -> None:
    op.execute("""
    CREATE FUNCTION project_review_deployment_evidence(evidence JSONB) RETURNS JSONB AS $$
    DECLARE observation JSONB; attrs JSONB; instance JSONB; instances JSONB;
      result JSONB := '[]'::jsonb; prefix TEXT;
    BEGIN
      IF jsonb_typeof(evidence) IS DISTINCT FROM 'array' THEN RETURN NULL; END IF;
      FOR observation IN SELECT value FROM jsonb_array_elements(evidence) LOOP
        attrs:=observation->'attributes';
        IF observation->>'kind'='change' AND observation->>'source'='change-simulator'
          AND attrs->>'change_type'='deployment' AND attrs->>'deployment_position'='current'
          AND jsonb_typeof(attrs->'runtime_instances')='array' THEN
          instances:='[]'::jsonb;
          FOR instance IN SELECT value FROM jsonb_array_elements(attrs->'runtime_instances') LOOP
            prefix:=CASE instance->>'classification' WHEN 'target' THEN ''
              WHEN 'previous' THEN 'runtime_previous_' END;
            IF prefix IS NOT NULL AND jsonb_typeof(instance->'image_repository')='string'
              AND jsonb_typeof(instance->'image_digest')='string'
              AND instance->'image_repository'=attrs->(prefix||'image_repository')
              AND instance->'image_digest'=attrs->(prefix||'image_digest') THEN
              instance:=instance-ARRAY['image_repository','image_digest'];
            END IF;
            instances:=instances||jsonb_build_array(instance);
          END LOOP;
          observation:=jsonb_set(observation,'{attributes,runtime_instances}',instances);
        END IF;
        result:=result||jsonb_build_array(observation);
      END LOOP;
      RETURN result;
    END;
    $$ LANGUAGE plpgsql IMMUTABLE STRICT;
    """)
    _replace_restore(_CHECK, _RESTORE)


def downgrade() -> None:
    op.execute("""
    LOCK TABLE investigation_call_reservations IN SHARE ROW EXCLUSIVE MODE;
    DO $$ BEGIN
      IF EXISTS (SELECT 1 FROM investigation_call_reservations
        WHERE operation='review' AND model_input#>>'{messages,1,content}'
          ~ '"evidence_view"[[:space:]]*:[[:space:]]*"deployment-artifact-refs-v1"') THEN
        RAISE EXCEPTION '不能删除已有审查镜像身份视图的回流读回支持';
      END IF;
    END $$;
    """)
    _replace_restore(_RESTORE, _CHECK)
    op.execute("DROP FUNCTION project_review_deployment_evidence(JSONB)")
