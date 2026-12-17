"""调查运行、Evidence Board、Worker 历史与终端交接的只读查询。"""

from collections import defaultdict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.investigation.coordination.contracts import CoordinationPolicy
from opsswarm.investigation.coordination.persistence import validated_policy
from opsswarm.investigation.coordination.tables import InvestigationCoordinationPolicyRow
from opsswarm.investigation.errors import (
    InvestigationRunNotFound,
    WorkItemNotFound,
)
from opsswarm.investigation.handoff.contracts import TerminalHandoffRecord
from opsswarm.investigation.models import (
    InvestigationRunResult,
    InvestigationRunStatus,
)
from opsswarm.investigation.persistence.record_mapping import (
    stored_attempt,
    stored_evidence_item,
    stored_hypothesis,
    stored_hypothesis_evidence,
    stored_run,
    stored_specialist_report,
    stored_work_item,
)
from opsswarm.investigation.persistence.records import (
    StoredEvidenceBoard,
    StoredHypothesisEvidence,
    StoredInvestigationAttempt,
    StoredInvestigationRun,
    StoredWorkItem,
)
from opsswarm.investigation.persistence.tables import (
    EvidenceItemRow,
    HypothesisEvidenceRow,
    HypothesisRow,
    InvestigationAttemptRow,
    InvestigationRunRow,
    SpecialistReportEvidenceRow,
    SpecialistReportRow,
    WorkItemRow,
)


class InvestigationQueries:
    """只从持久业务事实重建读取模型，沿用各查询的会话范围。"""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_terminal_handoff(self, run_id: UUID) -> TerminalHandoffRecord | None:
        """交接查询独立重建来源，不读取工作流 checkpoint。"""

        from opsswarm.investigation.handoff.persistence import TerminalHandoffStore

        return await TerminalHandoffStore(self._session_factory).get(run_id)

    async def get_run(self, run_id: UUID) -> StoredInvestigationRun:
        """读取一个调查运行。"""

        async with self._session_factory() as session:
            row = await session.get(InvestigationRunRow, run_id)
            if row is None:
                raise InvestigationRunNotFound(run_id)
            return stored_run(
                row,
                coordination_policy=await load_start_coordination_policy(session, row),
            )

    async def get_evidence_board(self, run_id: UUID) -> StoredEvidenceBoard:
        """读取按稳定顺序组装的证据、专业报告及其引用。"""

        async with self._session_factory() as session:
            run_row = await session.get(InvestigationRunRow, run_id)
            if run_row is None:
                raise InvestigationRunNotFound(run_id)

            evidence_rows = list(
                await session.scalars(
                    select(EvidenceItemRow)
                    .where(EvidenceItemRow.investigation_run_id == run_id)
                    .order_by(EvidenceItemRow.evidence_key)
                )
            )
            report_rows = list(
                await session.scalars(
                    select(SpecialistReportRow)
                    .where(SpecialistReportRow.investigation_run_id == run_id)
                    .order_by(SpecialistReportRow.specialist)
                )
            )
            link_rows = list(
                await session.scalars(
                    select(SpecialistReportEvidenceRow).where(
                        SpecialistReportEvidenceRow.investigation_run_id == run_id
                    )
                )
            )
            hypothesis_rows = list(
                await session.scalars(
                    select(HypothesisRow)
                    .where(HypothesisRow.investigation_run_id == run_id)
                    .order_by(HypothesisRow.created_at, HypothesisRow.id)
                )
            )
            hypothesis_evidence_rows = list(
                await session.scalars(
                    select(HypothesisEvidenceRow).where(
                        HypothesisEvidenceRow.investigation_run_id == run_id
                    )
                )
            )
            evidence_key_by_id = {row.id: row.evidence_key for row in evidence_rows}
            evidence_ids_by_report: defaultdict[UUID, list[str]] = defaultdict(list)
            for link in link_rows:
                evidence_ids_by_report[link.specialist_report_id].append(
                    evidence_key_by_id[link.evidence_item_id]
                )
            assessments_by_hypothesis: defaultdict[UUID, list[StoredHypothesisEvidence]] = (
                defaultdict(list)
            )
            for relation in hypothesis_evidence_rows:
                assessments_by_hypothesis[relation.hypothesis_id].append(
                    stored_hypothesis_evidence(
                        relation,
                        evidence_id=evidence_key_by_id[relation.evidence_item_id],
                    )
                )

            return StoredEvidenceBoard(
                investigation_run_id=run_id,
                status=InvestigationRunStatus(run_row.status),
                conclusion=(
                    InvestigationRunResult.model_validate(run_row.result).conclusion
                    if run_row.result is not None
                    else None
                ),
                evidence_items=tuple(stored_evidence_item(row) for row in evidence_rows),
                specialist_reports=tuple(
                    stored_specialist_report(
                        row,
                        evidence_ids=tuple(sorted(evidence_ids_by_report[row.id])),
                    )
                    for row in report_rows
                ),
                hypotheses=tuple(
                    stored_hypothesis(
                        row,
                        evidence_assessments=tuple(
                            sorted(
                                assessments_by_hypothesis[row.id],
                                key=lambda item: item.evidence_id,
                            )
                        ),
                    )
                    for row in hypothesis_rows
                ),
            )

    async def get_work_item(self, work_item_id: UUID) -> StoredWorkItem:
        """读取一个持久任务。"""

        async with self._session_factory() as session:
            row = await session.get(WorkItemRow, work_item_id)
            if row is None:
                raise WorkItemNotFound(work_item_id)
            return stored_work_item(row)

    async def list_attempts(self, run_id: UUID) -> tuple[StoredInvestigationAttempt, ...]:
        """按尝试序号读取一次调查的完整 Worker 历史。"""

        async with self._session_factory() as session:
            if await session.get(InvestigationRunRow, run_id) is None:
                raise InvestigationRunNotFound(run_id)
            rows = await session.scalars(
                select(InvestigationAttemptRow)
                .where(InvestigationAttemptRow.investigation_run_id == run_id)
                .order_by(InvestigationAttemptRow.attempt_number)
            )
            return tuple(stored_attempt(row) for row in rows)


async def load_start_coordination_policy(
    session: AsyncSession,
    row: InvestigationRunRow,
) -> CoordinationPolicy | None:
    if row.coordination_policy_version is None:
        return None
    policy_row = await session.get(InvestigationCoordinationPolicyRow, row.id)
    if policy_row is None:
        raise ValueError("v3 调查缺少启动时固定的协调策略")
    record = validated_policy(policy_row)
    if record.version != row.coordination_policy_version:
        raise ValueError("v3 调查的协调策略版本与运行快照不一致")
    return record.policy
