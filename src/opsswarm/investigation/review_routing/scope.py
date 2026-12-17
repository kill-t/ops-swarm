"""按现场固定来源核对逐个补查目标。"""

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, Field

from opsswarm.investigation.coordination.policy import ROLE_MAX_LOOKBACK_SECONDS
from opsswarm.investigation.models import EvidenceKind
from opsswarm.investigation.prometheus import PROMETHEUS_METRIC_NAMES, SUPPORTED_SERVICE
from opsswarm.investigation.review.contracts import (
    FollowUpSuggestion,
    FollowUpTarget,
    ReviewModelResult,
)
from opsswarm.investigation.tasks.contracts import TaskModel

Coverage = Literal["full", "partial", "unavailable"]
ScopeGap = Literal[
    "service_outside_run",
    "role_mismatch",
    "signal_unavailable",
    "window_end_outside_cutoff",
    "window_not_whole_minutes",
    "window_exceeds_limit",
]

_SIGNALS = {
    EvidenceKind.LOG: frozenset({"fault_lab_events"}),
    EvidenceKind.METRIC: frozenset(PROMETHEUS_METRIC_NAMES),
    EvidenceKind.CHANGE: frozenset({"deployment_changes"}),
}


class FollowUpTargetCheck(TaskModel):
    target: FollowUpTarget
    authorized_lookback_seconds: int | None
    gaps: tuple[ScopeGap, ...]


class FollowUpScopeItem(TaskModel):
    suggestion: FollowUpSuggestion
    coverage: Coverage
    targets: tuple[FollowUpTargetCheck, ...] = Field(min_length=1, max_length=3)

    @property
    def authorized_lookback_seconds(self) -> int:
        return max((item.authorized_lookback_seconds or 0 for item in self.targets), default=0)


class FollowUpScope(TaskModel):
    """所有原始目标、授权查询范围及该运行此前无法覆盖的缺口。"""

    window_end: AwareDatetime
    prior_uncovered: bool
    items: tuple[FollowUpScopeItem, ...] = Field(max_length=3)

    @property
    def has_uncovered_targets(self) -> bool:
        return self.prior_uncovered or any(item.coverage != "full" for item in self.items)

    def executable_suggestions(self) -> tuple[FollowUpSuggestion, ...]:
        return tuple(
            FollowUpSuggestion(
                role=item.suggestion.role,
                question="；".join(
                    f"{check.target.signal}（授权回看 {check.authorized_lookback_seconds} 秒）"
                    for check in item.targets
                    if check.authorized_lookback_seconds is not None
                ),
                rationale=item.suggestion.rationale,
            )
            for item in self.items
            if item.authorized_lookback_seconds
        )


def compile_follow_up_scope(
    result: ReviewModelResult, *, service_name: str, cutoff: datetime, prior_uncovered: bool
) -> FollowUpScope:
    intents = result.follow_up_intents
    if intents is None:
        raise ValueError("现场补查缺少结构化意图")
    items = []
    for suggestion, intent in zip(result.proposal.follow_up_suggestions, intents, strict=True):
        checks = tuple(
            _check_target(target, role=intent.role, service_name=service_name)
            for target in intent.targets
        )
        if not any(item.authorized_lookback_seconds for item in checks):
            coverage: Coverage = "unavailable"
        elif any(item.gaps for item in checks):
            coverage = "partial"
        else:
            coverage = "full"
        items.append(FollowUpScopeItem(suggestion=suggestion, coverage=coverage, targets=checks))
    return FollowUpScope(window_end=cutoff, prior_uncovered=prior_uncovered, items=tuple(items))


def _check_target(
    target: FollowUpTarget, *, role: EvidenceKind, service_name: str
) -> FollowUpTargetCheck:
    gaps: list[ScopeGap] = []
    if target.service_name != service_name or service_name != SUPPORTED_SERVICE:
        gaps.append("service_outside_run")
    if target.kind != role:
        gaps.append("role_mismatch")
    if target.signal not in _SIGNALS[target.kind]:
        gaps.append("signal_unavailable")
    if target.end_offset_seconds:
        gaps.append("window_end_outside_cutoff")
    if target.lookback_seconds % 60:
        gaps.append("window_not_whole_minutes")
    limit = ROLE_MAX_LOOKBACK_SECONDS[target.kind]
    authorized = None if gaps else min(target.lookback_seconds, limit)
    if target.lookback_seconds > limit:
        gaps.append("window_exceeds_limit")
    return FollowUpTargetCheck(
        target=target, authorized_lookback_seconds=authorized, gaps=tuple(gaps)
    )
