"""当前部署证据中重复镜像身份的无损根阶段视图。"""

from typing import Any, Final, Literal

from opsswarm.agents.memory.summary_projection import choose_root_view
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

EVIDENCE_VIEW_FIELD = "evidence_view"
DeploymentViewPolicy = Literal[
    "deployment-artifact-refs-v1", "deployment-root-refs-v1", "deployment-root-refs-v2"
]
DEPLOYMENT_ARTIFACT_REFS: Final[DeploymentViewPolicy] = "deployment-artifact-refs-v1"
DEPLOYMENT_ROOT_REFS: Final[DeploymentViewPolicy] = "deployment-root-refs-v1"
DEPLOYMENT_ROOT_REFS_V2: Final[DeploymentViewPolicy] = "deployment-root-refs-v2"
ROOT_DEPLOYMENT_VIEW_POLICIES = (DEPLOYMENT_ROOT_REFS, DEPLOYMENT_ROOT_REFS_V2)
DEPLOYMENT_VIEW_POLICIES = (DEPLOYMENT_ARTIFACT_REFS, *ROOT_DEPLOYMENT_VIEW_POLICIES)
ReviewEvidencePromptVersion = Literal[
    "hypothesis-review-artifact-refs-v1",
    "hypothesis-review-artifact-refs-v2",
    "open-hypothesis-synthesis-artifact-refs-v1",
]
REVIEW_EVIDENCE_PROMPT: Final[ReviewEvidencePromptVersion] = "hypothesis-review-artifact-refs-v1"
REVIEW_EVIDENCE_READ_SCOPE_PROMPT: Final[ReviewEvidencePromptVersion] = (
    "hypothesis-review-artifact-refs-v2"
)
SYNTHESIS_EVIDENCE_PROMPT: Final[ReviewEvidencePromptVersion] = (
    "open-hypothesis-synthesis-artifact-refs-v1"
)
DEPLOYMENT_ARTIFACT_HINT = (
    " 镜像身份视图中，实例缺少仓库和摘要时，target 引用该证据的 image_repository 与 "
    "image_digest，previous 引用对应 runtime_previous_ 字段。其余身份直接读取实例明细。"
)
_IDENTITY_FIELDS = ("image_repository", "image_digest")


def project_deployment_evidence(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    projected = []
    for observation in evidence:
        attributes = observation.get("attributes")
        if (
            observation.get("kind") != "change"
            or observation.get("source") != "change-simulator"
            or not isinstance(attributes, dict)
            or attributes.get("change_type") != "deployment"
            or attributes.get("deployment_position") != "current"
            or not isinstance(instances := attributes.get("runtime_instances"), list)
        ):
            projected.append(observation)
            continue
        projected.append(
            observation
            | {
                "attributes": attributes
                | {
                    "runtime_instances": [
                        _project_instance(instance, attributes) for instance in instances
                    ]
                }
            }
        )
    return projected


def _project_instance(instance: Any, attributes: dict[str, Any]) -> Any:
    if not isinstance(instance, dict):
        return instance
    classification = instance.get("classification")
    if classification == "target":
        prefix = ""
    elif classification == "previous":
        prefix = "runtime_previous_"
    else:
        return instance
    if all(
        isinstance(instance.get(field), str) and instance[field] == attributes.get(prefix + field)
        for field in _IDENTITY_FIELDS
    ):
        return {key: value for key, value in instance.items() if key not in _IDENTITY_FIELDS}
    return instance


def restore_deployment_evidence(payload: dict[str, Any], evidence: list[dict[str, Any]]) -> None:
    """从已核验快照重算唯一合法视图，再以原证据供业务消费。"""
    if EVIDENCE_VIEW_FIELD not in payload:
        return
    if payload[EVIDENCE_VIEW_FIELD] != DEPLOYMENT_ARTIFACT_REFS:
        raise ValueError("审查证据视图版本不支持")
    projected = project_deployment_evidence(evidence)
    if projected == evidence or canonical_json_bytes(
        payload.get("evidence")
    ) != canonical_json_bytes(projected):
        raise ValueError("审查证据视图与原快照不匹配")
    del payload[EVIDENCE_VIEW_FIELD]
    payload["evidence"] = evidence


def deployment_evidence_payload(prompt: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    evidence = payload["evidence"]
    projected = project_deployment_evidence(evidence)
    if projected == evidence:
        return prompt, payload
    return choose_root_view(
        prompt,
        payload,
        payload | {EVIDENCE_VIEW_FIELD: DEPLOYMENT_ARTIFACT_REFS, "evidence": projected},
        hint=DEPLOYMENT_ARTIFACT_HINT,
    )
