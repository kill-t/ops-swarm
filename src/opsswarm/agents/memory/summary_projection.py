"""根阶段的摘要传输视图；业务摘要、证据和材料散列保持不变。"""

from typing import Any

from opsswarm.agents.memory.summary_compaction import compact_summary, restore_summary
from opsswarm.investigation.budget.model_contracts import TextModelMessage
from opsswarm.investigation.budget.policy import CallBudgetExceeded
from opsswarm.investigation.context.summary_policy import SUMMARY_INPUT_POLICY
from opsswarm.investigation.working_summary.hashing import canonical_json_bytes

INPUT_VIEW_FIELD = "input_view"
ENCODING_HINT = " 摘要 calls 按 call_fields 列序读取，所有字段均保留。"
MINIMUM_SAVING_BYTES = 256


def restore_root_payload(payload: dict[str, Any], *, run_id: str, policy: str | None) -> None:
    """只还原显式、固定策略的视图；后续仍须与持久业务来源逐项核对。"""

    if policy not in (None, SUMMARY_INPUT_POLICY):
        raise ValueError("根摘要输入策略不受支持")
    if INPUT_VIEW_FIELD not in payload:
        return
    if policy != SUMMARY_INPUT_POLICY or payload.pop(INPUT_VIEW_FIELD) != SUMMARY_INPUT_POLICY:
        raise ValueError("根摘要视图与运行策略不匹配")
    summaries = payload["working_summaries"]
    if (
        not isinstance(summaries, list)
        or not 1 <= len(summaries) <= 3
        or any(
            not isinstance(value, dict) or not isinstance(value.get("summary"), dict)
            for value in summaries
        )
    ):
        raise ValueError("根摘要视图缺少有界工作摘要")
    payload["working_summaries"] = [restore_summary(value, run_id=run_id) for value in summaries]


def summary_payload(
    payload: dict[str, Any], prompt: str, *, run_id: str, policy: str | None
) -> tuple[str, dict[str, Any]]:
    """完整规范请求含标记及提示仍有净收益才替换，不增加模型调用。"""

    if policy not in (None, SUMMARY_INPUT_POLICY):
        raise ValueError("根摘要输入策略不受支持")
    if policy is not None:
        projected = payload | {
            "working_summaries": [
                compact_summary(value, run_id=run_id) for value in payload["working_summaries"]
            ],
            INPUT_VIEW_FIELD: SUMMARY_INPUT_POLICY,
        }
        return choose_root_view(prompt, payload, projected, hint=ENCODING_HINT)
    return prompt, payload


def choose_root_view(
    prompt: str, payload: dict[str, Any], view: dict[str, Any], *, hint: str
) -> tuple[str, dict[str, Any]]:
    if root_view_saves(prompt, payload, prompt + hint, view):
        return prompt + hint, view
    return prompt, payload


def root_view_saves(
    prompt: str, payload: dict[str, Any], view_prompt: str, view: dict[str, Any]
) -> bool:
    def message_bytes(system: str, body: dict[str, Any]) -> int:
        return len(
            canonical_json_bytes(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": canonical_json_bytes(body).decode("utf-8")},
                ]
            )
        )

    # 只改变消息，消息数组的差值即完整请求差值。
    return message_bytes(prompt, payload) - message_bytes(view_prompt, view) >= MINIMUM_SAVING_BYTES


def render_root_messages(
    prompt: str, payload: dict[str, Any]
) -> tuple[TextModelMessage, TextModelMessage]:
    serialized = canonical_json_bytes(payload).decode("utf-8")
    if len(serialized.encode("utf-8")) > 262144:
        raise CallBudgetExceeded("model_input_too_large")
    return (
        TextModelMessage(role="system", content=prompt),
        TextModelMessage(role="user", content=serialized),
    )
