"""为首轮协调调用组装并复核可追溯的最小上下文。"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, cast
from uuid import UUID

from langchain_core.utils.function_calling import convert_to_openai_tool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from opsswarm.agents.memory.coordination_experience import (
    COORDINATION_EXPERIENCE_NOTICE,
    project_coordination_experience,
    read_coordination_experience,
)
from opsswarm.incidents.persistence.tables import IncidentRow
from opsswarm.investigation.budget.model_contracts import (
    ModelBudgetPolicy,
    TextModelMessage,
)
from opsswarm.investigation.budget.model_policy import allocate_input
from opsswarm.investigation.context.alert_title import request_for_model
from opsswarm.investigation.context.contracts import (
    ContextManifest,
    ContextMaterial,
    ContextPacket,
)
from opsswarm.investigation.coordination.contracts import (
    COORDINATION_ROLE_KEYS,
    CoordinationModelInput,
    CoordinationPolicyRecord,
    CoordinationProposal,
    coordination_prompt_version,
)
from opsswarm.investigation.coordination.hashing import coordination_hash
from opsswarm.investigation.coordination.tables import InvestigationCoordinationPolicyRow
from opsswarm.investigation.errors import InvestigationRunNotFound
from opsswarm.investigation.models import InvestigationRequest
from opsswarm.investigation.persistence.tables import InvestigationRunRow
from opsswarm.investigation.tasks.errors import TaskFactConflict
from opsswarm.investigation.tasks.evidence import EvidencePolicyVersion, live_snapshot_id
from opsswarm.investigation.tasks.tables import AgentTaskRow, InvestigationRoundRow
from opsswarm.investigation.workflow_versions import is_supported_dynamic_source

if TYPE_CHECKING:
    from opsswarm.experience.context_contracts import ExperienceContextSelection


def _utc_now() -> datetime:
    return datetime.now(UTC)


_SYSTEM_PROMPT = (
    "你是事故调查协调 Agent。仅返回结构化调查提案；只能选择给定角色、目标和回看秒数。"
    "服务、时间边界、快照、重试、预算和工具权限由系统决定。"
)
_ROLE_WINDOWS = {"log": 900, "metric": 900, "change": 21600}
_ROLE_KEY_RULE = (
    "每个任务的 task_key 必须与 role 逐字相同，只能是 log、metric 或 change。"
    "例如 role 为 change 时，task_key 必须是 change。每种角色最多一个任务。"
)


def build_coordination_context(
    request: InvestigationRequest,
    policy_record: CoordinationPolicyRecord,
    *,
    round_number: int,
    existing_task_count: int,
    observation_cutoff_at: datetime,
    evidence_snapshot_id: str,
    model_policy: ModelBudgetPolicy,
    workflow_version: Literal["v2", "v3"] = "v2",
    experience_selection: ExperienceContextSelection | None = None,
    evidence_policy_version: EvidencePolicyVersion = "task-evidence-v1",
    input_policy: str | None = None,
) -> ContextPacket:
    if observation_cutoff_at.tzinfo is None or observation_cutoff_at.utcoffset() is None:
        raise TaskFactConflict("coordination_window_invalid", "协调观察截止时间必须带时区")
    observation_cutoff_at = observation_cutoff_at.astimezone(UTC)
    live = evidence_policy_version == "task-evidence-live-dynamic-mcp-v1"
    earliest_cutoff = (
        request.started_at.replace(microsecond=0)
        if live and workflow_version == "v3"
        else request.started_at
    )
    if observation_cutoff_at < earliest_cutoff:
        raise TaskFactConflict("coordination_window_invalid", "协调观察截止时间早于事故开始时间")
    if (
        evidence_snapshot_id != evidence_snapshot_id.strip()
        or not 1 <= len(evidence_snapshot_id) <= 100
    ):
        raise TaskFactConflict("coordination_snapshot_invalid", "协调证据快照标识不合法")
    if evidence_policy_version != "task-evidence-v1" and not (live and workflow_version == "v3"):
        raise TaskFactConflict("coordination_context_not_supported", "协调取证策略不受支持")
    if input_policy is not None and not (
        input_policy == COORDINATION_ROLE_KEYS and live and workflow_version == "v3"
    ):
        raise TaskFactConflict("coordination_context_not_supported", "协调任务键提示仅用于现场运行")
    user_payload = {
        "incident": request.model_dump(mode="json"),
        "round_number": round_number,
        "existing_task_count": existing_task_count,
        "policy": policy_record.policy.model_dump(mode="json"),
        "role_max_lookback_seconds": _ROLE_WINDOWS,
    }
    if live:
        user_payload["lookback_seconds_multiple_of"] = 60
    experience = None
    if experience_selection is not None:
        if workflow_version != "v3" or round_number != 1 or existing_task_count != 0:
            raise TaskFactConflict("coordination_experience_scope_conflict", "协调经验范围不一致")
        experience = project_coordination_experience(
            experience_selection,
            request=request,
            run_id=policy_record.investigation_run_id,
            data_source_mode="live" if live else "frozen",
        )
        user_payload.update(experience.user_payload)
    prompt_version = coordination_prompt_version(
        experience=experience is not None, policy=input_policy
    )
    model_input = CoordinationModelInput(
        version="coordination-experience-input-v1"
        if experience is not None
        else "coordination-model-input-v1",
        round_number=round_number,
        existing_task_count=existing_task_count,
        observation_cutoff_at=observation_cutoff_at,
        evidence_snapshot_id=evidence_snapshot_id,
        messages=(
            TextModelMessage(
                role="system",
                content=_SYSTEM_PROMPT
                + (
                    "现场 lookback_seconds 必须为正的60倍数；"
                    "log/metric不超过900，change不超过21600。"
                    if live
                    else ""
                )
                + (_ROLE_KEY_RULE if input_policy is not None else "")
                + (COORDINATION_EXPERIENCE_NOTICE if experience is not None else ""),
            ),
            TextModelMessage(
                role="user",
                content=json.dumps(
                    user_payload,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            ),
        ),
        output_schema=CoordinationProposal.model_json_schema(),
        tool_schema=convert_to_openai_tool(CoordinationProposal),
        structured_output_method="function_calling",
    )
    allocation = allocate_input(model_policy, model_input, prompt_version=prompt_version)
    return ContextPacket(
        model_input=model_input,
        manifest=ContextManifest(
            version="coordination-experience-v1"
            if experience is not None
            else "coordination-context-v1",
            investigation_run_id=policy_record.investigation_run_id,
            task_id=None,
            role="coordinator",
            role_version="dynamic-coordinator-experience-v1"
            if experience is not None
            else "dynamic-coordinator-v1",
            workflow_version=workflow_version,
            prompt_version=prompt_version,
            evidence_policy_version=evidence_policy_version,
            materials=(
                ContextMaterial(
                    kind="incident_input",
                    material_id=request.incident_id,
                    version="investigation-request-v1",
                    content_sha256=coordination_hash(request),
                ),
                ContextMaterial(
                    kind="coordination_policy",
                    material_id=policy_record.investigation_run_id,
                    version=policy_record.version,
                    content_sha256=policy_record.content_sha256,
                ),
            )
            + (experience.materials if experience is not None else ()),
            tool_names=(),
            trimming=(),
            allocation=allocation,
        ),
    )


async def _sources(
    session: AsyncSession, run: InvestigationRunRow
) -> tuple[
    InvestigationRequest,
    CoordinationPolicyRecord,
    ModelBudgetPolicy,
    Literal["v2", "v3"],
]:
    if (
        run.workflow_version not in ("v2", "v3")
        or (
            run.workflow_version == "v2"
            and (
                run.data_source_mode != "frozen"
                or run.evidence_policy_version != "task-evidence-v1"
            )
        )
        or (
            run.workflow_version == "v3"
            and (
                not is_supported_dynamic_source(
                    run.graph_version, run.data_source_mode, run.evidence_policy_version
                )
                or run.coordination_policy_version != "dynamic-coordination-v1"
                or run.context_policy_version != "summary-context-v1"
            )
        )
    ):
        raise TaskFactConflict(
            "coordination_context_not_supported",
            "协调模型上下文只支持契约完整的冻结历史或现场动态运行",
        )
    incident = await session.get(IncidentRow, run.incident_id)
    policy_row = await session.get(InvestigationCoordinationPolicyRow, run.id)
    if incident is None or policy_row is None or run.model_budget is None:
        raise TaskFactConflict(
            "coordination_context_missing", "协调调用缺少事故、固定策略或模型预算"
        )
    try:
        policy_record = CoordinationPolicyRecord.model_validate(policy_row, from_attributes=True)
        model_policy = ModelBudgetPolicy.model_validate(run.model_budget)
    except ValueError as error:
        raise TaskFactConflict(
            "coordination_context_integrity_violation", "协调上下文来源无法通过校验"
        ) from error
    if model_policy.profile.structured_output_method != "function_calling":
        raise TaskFactConflict(
            "coordination_model_profile_invalid", "协调模型必须使用 function_calling"
        )
    return (
        request_for_model(incident, run.alert_title_view),
        policy_record,
        model_policy,
        cast(Literal["v2", "v3"], run.workflow_version),
    )


def _require_live_scope(run: InvestigationRunRow, cutoff: datetime, snapshot_id: str) -> None:
    if run.data_source_mode == "live" and (
        cutoff != run.observation_cutoff_at or snapshot_id != live_snapshot_id(run.id, cutoff)
    ):
        raise TaskFactConflict("coordination_window_invalid", "现场协调必须使用运行固定观察范围")


async def validate_coordination_context(
    session: AsyncSession,
    run: InvestigationRunRow,
    model_input: CoordinationModelInput,
    manifest: ContextManifest,
    *,
    reservation_id: UUID | None = None,
    reserved_at: datetime | None = None,
) -> None:
    request, policy_record, model_policy, workflow_version = await _sources(session, run)
    _require_live_scope(run, model_input.observation_cutoff_at, model_input.evidence_snapshot_id)
    prior_task_count = int(
        await session.scalar(
            select(func.count())
            .select_from(AgentTaskRow)
            .join(InvestigationRoundRow, InvestigationRoundRow.id == AgentTaskRow.round_id)
            .where(
                InvestigationRoundRow.investigation_run_id == run.id,
                InvestigationRoundRow.round_number < model_input.round_number,
            )
        )
        or 0
    )
    selection = None
    if run.coordination_experience_policy_version is not None:
        from opsswarm.experience.context_store import validate_experience_selection

        if model_input.version != "coordination-experience-input-v1":
            raise TaskFactConflict("coordination_experience_context_required", "缺少新版本协调输入")
        selection = read_coordination_experience(model_input.messages[1].content)
        await validate_experience_selection(
            session,
            run,
            selection,
            first_call_id=reservation_id,
            reserved_at=reserved_at,
        )
    elif model_input.version != "coordination-model-input-v1":
        raise TaskFactConflict("coordination_experience_context_not_enabled", "运行未启用经验策略")
    expected = build_coordination_context(
        request,
        policy_record,
        round_number=model_input.round_number,
        existing_task_count=prior_task_count,
        observation_cutoff_at=model_input.observation_cutoff_at,
        evidence_snapshot_id=model_input.evidence_snapshot_id,
        model_policy=model_policy,
        workflow_version=workflow_version,
        experience_selection=selection,
        evidence_policy_version=cast(EvidencePolicyVersion, run.evidence_policy_version),
        input_policy=run.coordination_input_policy,
    )
    if expected.model_input != model_input or expected.manifest != manifest:
        raise TaskFactConflict(
            "coordination_context_integrity_violation", "协调输入、材料清单与业务来源不一致"
        )


class CoordinationContextService:
    def __init__(
        self,
        factory: async_sessionmaker[AsyncSession],
        run_id: UUID,
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._factory = factory
        self._run_id = run_id
        self._clock = clock

    async def prepare(
        self,
        *,
        observation_cutoff_at: datetime,
        evidence_snapshot_id: str,
    ) -> ContextPacket:
        async with self._factory() as session:
            run = await session.get(InvestigationRunRow, self._run_id)
            if run is None:
                raise InvestigationRunNotFound(self._run_id)
            rounds = list(
                await session.scalars(
                    select(InvestigationRoundRow).where(
                        InvestigationRoundRow.investigation_run_id == self._run_id
                    )
                )
            )
            if rounds:
                raise TaskFactConflict(
                    "coordination_context_not_supported",
                    "首版协调模型上下文只支持创建第一轮计划",
                )
            request, policy_record, model_policy, workflow_version = await _sources(session, run)
            _require_live_scope(run, observation_cutoff_at, evidence_snapshot_id)
            selection = None
            if run.coordination_experience_policy_version is not None:
                from opsswarm.experience.context_store import prepare_experience_selection

                selection = await prepare_experience_selection(session, run, clock=self._clock)
            return build_coordination_context(
                request,
                policy_record,
                round_number=1,
                existing_task_count=0,
                observation_cutoff_at=observation_cutoff_at,
                evidence_snapshot_id=evidence_snapshot_id,
                model_policy=model_policy,
                workflow_version=workflow_version,
                experience_selection=selection,
                evidence_policy_version=cast(EvidencePolicyVersion, run.evidence_policy_version),
                input_policy=run.coordination_input_policy,
            )
