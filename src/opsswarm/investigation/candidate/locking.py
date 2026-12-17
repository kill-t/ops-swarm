"""候选进入处置后各阶段共用的父级行锁。"""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from opsswarm.incidents.persistence.tables import IncidentRow
from opsswarm.investigation.candidate.tables import CandidateJobRow
from opsswarm.investigation.human_wait.state import lock_wait_run
from opsswarm.investigation.persistence.tables import InvestigationRunRow


async def lock_candidate_parent(
    session: AsyncSession, run_id: UUID, candidate_job_id: UUID, *, read: bool = False
) -> InvestigationRunRow:
    """先锁父工作项，再锁候选任务和事故，供调用方继续锁阶段工件。"""
    run = await lock_wait_run(session, run_id, read=read)
    await session.scalar(
        select(CandidateJobRow)
        .where(
            CandidateJobRow.id == candidate_job_id, CandidateJobRow.investigation_run_id == run_id
        )
        .with_for_update(read=read)
    )
    await session.scalar(
        select(IncidentRow).where(IncidentRow.id == run.incident_id).with_for_update(read=read)
    )
    return run
