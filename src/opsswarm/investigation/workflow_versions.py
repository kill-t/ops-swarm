"""固定调查版本、历史阶段及现场证据来源契约。"""

from enum import Enum, StrEnum
from typing import Literal, get_args

from opsswarm.investigation.models import InvestigationDataSourceMode, InvestigationMode


class WorkflowVersion(StrEnum):
    V1 = "v1"
    V2 = "v2"
    V3 = "v3"


InvestigationGraphVersion = Literal[
    "dynamic-investigation-graph-v1",
    "dynamic-investigation-graph-v2",
    "dynamic-investigation-graph-v3",
    "dynamic-investigation-graph-v4",
    "dynamic-investigation-graph-v5",
    "dynamic-investigation-graph-v6",
    "dynamic-investigation-graph-v7",
    "dynamic-investigation-graph-v8",
    "dynamic-investigation-graph-v9",
    "dynamic-investigation-graph-v10",
    "dynamic-investigation-graph-v11",
    "dynamic-investigation-graph-v12",
    "dynamic-investigation-graph-v13",
    "dynamic-investigation-graph-v14",
    "dynamic-investigation-graph-v15",
    "dynamic-investigation-graph-v16",
]
FROZEN_DYNAMIC_INVESTIGATION_GRAPH_VERSION: InvestigationGraphVersion = (
    "dynamic-investigation-graph-v15"
)
LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION: InvestigationGraphVersion = (
    "dynamic-investigation-graph-v16"
)
_GRAPH_VERSION_NUMBERS: dict[str, int] = {
    version: int(version.rsplit("-v", 1)[1]) for version in get_args(InvestigationGraphVersion)
}


class DynamicStage(Enum):
    """枚举值是该阶段首次支持的图版本号。"""

    SYNTHESIS = 3
    REVIEW = 4
    ROUTING = 5
    FOLLOW_UP_PLANNING = 6
    SECOND_ROUND_SYNTHESIS = 8
    SECOND_ROUND_REVIEW = 9
    SECOND_ROUND_ROUTING = 10
    THIRD_ROUND_PLANNING = 11
    THIRD_ROUND_SYNTHESIS = 13
    THIRD_ROUND_REVIEW = 14
    THIRD_ROUND_ROUTING = 15


def supports_stage(graph_version: str | None, stage: DynamicStage) -> bool:
    return _GRAPH_VERSION_NUMBERS.get(graph_version or "", 0) >= stage.value


def validate_workflow_route(
    version: WorkflowVersion,
    mode: InvestigationMode,
    data_source_mode: InvestigationDataSourceMode,
) -> None:
    if version is WorkflowVersion.V2 and mode is not InvestigationMode.MULTI_AGENT:
        raise ValueError("v2 当前只支持多 Agent 调查")
    if version is WorkflowVersion.V3 and mode is not InvestigationMode.MULTI_AGENT:
        raise ValueError("v3 当前只支持多 Agent 调查")


def is_live_dynamic_source(
    graph_version: str | None, data_source_mode: str, evidence_policy_version: str | None
) -> bool:
    """校验现场 v16 固定的图、数据源和证据策略。"""

    return (
        graph_version == LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
        and data_source_mode == "live"
        and evidence_policy_version == "task-evidence-live-dynamic-mcp-v1"
    )


def is_supported_dynamic_source(
    graph_version: str | None, data_source_mode: str, evidence_policy_version: str | None
) -> bool:
    """按持久图版本核对现场运行或冻结历史的证据来源。"""

    if data_source_mode == "frozen":
        return (
            graph_version in _GRAPH_VERSION_NUMBERS
            and graph_version != LIVE_DYNAMIC_INVESTIGATION_GRAPH_VERSION
            and evidence_policy_version == "task-evidence-v1"
        )
    return is_live_dynamic_source(graph_version, data_source_mode, evidence_policy_version)
