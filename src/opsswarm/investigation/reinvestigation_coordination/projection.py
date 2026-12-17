"""为现场回流构造有界模型视图，完整冻结来源仍用于核验。"""

import json
from typing import Any

from opsswarm.agents.memory.review_summary_facts import SUMMARY_FACTS_FIELD, restore_review_facts
from opsswarm.agents.memory.summary_compaction import compact_summary
from opsswarm.agents.memory.summary_projection import INPUT_VIEW_FIELD, restore_root_payload
from opsswarm.investigation.context.deployment_evidence_view import restore_deployment_evidence
from opsswarm.investigation.context.review_policy import REVIEW_SUMMARY_FACTS
from opsswarm.investigation.context.summary_policy import SUMMARY_INPUT_POLICY
from opsswarm.investigation.reinvestigation_coordination.contracts import ReflowError

PROJECTION_POLICY = "reflow-projection-v1"
COMPACT_PROJECTION_POLICY = "reflow-projection-v2"


def _restore_root_summaries(prior: dict[str, Any], *, run_id: str) -> None:
    """只还原已标记的根输入视图，避免回流再次压缩时改变历史摘要语义。"""

    summaries = prior["working_summaries"]
    if INPUT_VIEW_FIELD not in prior:
        if isinstance(summaries, list) and any(
            isinstance(value, dict)
            and (
                "view_version" in value
                or isinstance(value.get("summary"), dict)
                and "call_fields" in value["summary"]
            )
            for value in summaries
        ):
            raise ValueError("根输入压缩摘要缺少固定视图标记")
        return
    if not isinstance(summaries, list) or any(
        not isinstance(value, dict) or not isinstance(value.get("summary"), dict)
        for value in summaries
    ):
        raise ValueError("根输入压缩摘要结构不完整")
    restore_root_payload(prior, run_id=run_id, policy=SUMMARY_INPUT_POLICY)
    restored = prior["working_summaries"]
    if len({value["task_id"] for value in restored}) != len(restored):
        raise ValueError("根输入工作摘要身份重复")


def project_source(source: dict[str, Any]) -> dict[str, Any]:
    original = next(
        m["content"] for m in source["materials"] if m["kind"] == "original_investigation"
    )
    if "input_policy" not in original:
        return source

    try:
        policy = original["input_policy"]
        if policy not in (PROJECTION_POLICY, COMPACT_PROJECTION_POLICY):
            raise ValueError
        candidate = original["candidate_source"]
        (user_message,) = [
            message["content"]
            for message in candidate["prior_input"]["messages"]
            if message["role"] == "user"
        ]
        prior = json.loads(user_message)
        if not isinstance(prior, dict):
            raise ValueError
        if SUMMARY_FACTS_FIELD in prior:
            prior = restore_review_facts(
                prior, candidate["review_working_summaries"], version=REVIEW_SUMMARY_FACTS
            )
        restore_deployment_evidence(prior, candidate["evidence"])
        if set(prior) - {"output_json_schema", "input_view"} != {
            "incident",
            "evidence",
            "open_hypothesis",
            "task_context",
            "working_summaries",
        }:
            raise ValueError
        _restore_root_summaries(prior, run_id=source["investigation_run_id"])
        history = {
            "incident": prior["incident"],
            "task_context": prior["task_context"],
            "working_summaries": prior["working_summaries"],
            "evidence": candidate["evidence"],
            "hypothesis": candidate["hypothesis"],
            "failed_calls": original["failed_calls"],
            "input_policy": policy,
        }
        if policy == COMPACT_PROJECTION_POLICY:
            summaries = prior["working_summaries"]
            if not isinstance(summaries, list) or not 1 <= len(summaries) <= 3:
                raise ValueError("回流缺少有界工作摘要")
            views = [
                compact_summary(value, run_id=source["investigation_run_id"]) for value in summaries
            ]
            if len({view["summary"]["task_id"] for view in views}) != len(views):
                raise ValueError("回流工作摘要身份重复")
            history["working_summaries"] = views
        for old, current in (("evidence", "evidence"), ("open_hypothesis", "hypothesis")):
            if prior[old] != history[current]:
                history[f"prior_{old}"] = prior[old]
        if candidate["human_route"] is not None:
            history["unresolved_constraints"] = candidate["human_route"]["decision"][
                "unresolved_constraints"
            ]
    except (KeyError, TypeError, ValueError) as error:
        raise ReflowError(
            "reflow_projection_invalid", "回流历史业务输入无法按固定策略识别"
        ) from error

    materials = []
    for material in source["materials"]:
        kind = material["kind"]
        content = material["content"]
        if kind == "original_investigation":
            content = history
        elif kind == "execution":
            content = {"result": content["result"]}
        elif kind == "admission":
            materials.append({key: value for key, value in material.items() if key != "content"})
            continue
        materials.append(material | {"content": content})

    projected = {
        key: source[key]
        for key in (
            "version",
            "investigation_run_id",
            "next_round_number",
            "existing_task_count",
            "maximum_tasks",
            "coordination_policy",
        )
    }
    projected["materials"] = materials
    if "professionals" in source:
        projected["professionals"] = [
            {
                "task_id": professional["task_id"],
                "assignment": professional["assignment"],
                "effective_window": professional["effective_window"],
                "evidence": professional["evidence"],
                "report": professional["result"]["report"],
            }
            for professional in source["professionals"]
        ]
    if "synthesis_result" in source:
        projected["synthesis_result"] = source["synthesis_result"]
    return projected
