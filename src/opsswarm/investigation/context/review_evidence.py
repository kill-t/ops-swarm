"""从成功审查的材料引用读回完整的同轮现场证据。"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.investigation.context.contracts import ContextManifest
from opsswarm.investigation.models import EvidenceObservation
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.tasks.contracts import TaskAssignment
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.evidence_store import validated_record
from opsswarm.investigation.tasks.evidence_tables import AgentTaskEvidenceRow
from opsswarm.investigation.tasks.tables import AgentTaskRow


async def resolve_review_evidence(
    session: AsyncSession, run: InvestigationRunRow, round_id: UUID, manifest: ContextManifest
) -> tuple[EvidenceObservation, ...]:
    """调用方先验证原审查的归属及成功状态，再复用其证据闭包。"""

    refs = [item for item in manifest.materials if item.kind == "task_evidence"]
    by_task = {item.material_id: item for item in refs}
    if (
        manifest.role != "reviewer"
        or manifest.workflow_version != "v3"
        or manifest.task_id is not None
        or manifest.investigation_run_id != run.id
        or manifest.evidence_policy_version != run.evidence_policy_version
        or not 1 <= len(refs) == len(by_task) <= 3
    ):
        raise TaskFactConflict("review_evidence_scope_mismatch", "审查证据清单范围不一致")
    rows = (
        await session.execute(
            select(AgentTaskRow, AgentTaskEvidenceRow)
            .outerjoin(AgentTaskEvidenceRow, AgentTaskEvidenceRow.task_id == AgentTaskRow.id)
            .where(AgentTaskRow.investigation_run_id == run.id, AgentTaskRow.round_id == round_id)
        )
    ).all()
    if set(by_task) != {task.id for task, _ in rows}:
        raise TaskFactConflict("review_evidence_scope_mismatch", "审查证据清单缺少同轮任务")
    evidence: list[EvidenceObservation] = []
    for task, row in rows:
        ref = by_task[task.id]
        if (
            task.status != "succeeded"
            or row is None
            or row.investigation_run_id != run.id
            or row.content_sha256 != ref.content_sha256
        ):
            raise TaskFactConflict("review_evidence_source_mismatch", "审查引用的证据快照不一致")
        snapshot = validated_record(
            row, TaskAssignment.model_validate(task.assignment), run
        ).snapshot
        if (
            snapshot.version != ref.version
            or tuple(item.evidence_id for item in snapshot.evidence) != ref.evidence_ids
        ):
            raise TaskFactConflict("review_evidence_source_mismatch", "审查引用的证据内容不一致")
        evidence.extend(snapshot.evidence)
    if len({item.evidence_id for item in evidence}) != len(evidence):
        raise TaskFactConflict("review_evidence_scope_mismatch", "审查证据编号重复")
    return tuple(sorted(evidence, key=lambda item: item.evidence_id))
