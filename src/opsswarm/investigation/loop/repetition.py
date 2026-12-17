"""不可变证据读取的精确重复上限，不依赖框架或数据库。"""

from collections.abc import Iterable
from typing import Final, Literal

from pydantic import Field

from opsswarm.investigation.loop.contracts import (
    AssistantMessage,
    PagedReadEvidenceArguments,
    ReadEvidenceArguments,
    ToolMessage,
)
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.tasks.errors import TaskFactConflict

EVIDENCE_REPEAT_POLICY = "evidence-repeat-v1"
PAGE_REPEAT_POLICY = "evidence-repeat-page-v2"
# 上限属于已冻结策略；调整时须增加版本并同步数据库防线，不能改写既有运行。
MAX_IDENTICAL_READS = 3
RepeatReadHintPolicy = Literal["repeat-read-hint-v1"]
REPEAT_READ_HINT: Final[RepeatReadHintPolicy] = "repeat-read-hint-v1"


class RepeatReadNotice(TaskModel):
    evidence_id: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")
    offset: int | None = Field(ge=0, le=16384, strict=True)

    def render(self) -> str:
        target = (
            self.evidence_id if self.offset is None else f"{self.evidence_id} offset={self.offset}"
        )
        details = (
            "未读页仍未核实，需要该页时按 next_offset 继续。"
            if self.offset is not None
            else "其他证据仍需分别核实。"
        )
        return f" 已两次成功读取 {target}。优先使用已有结果，仍有具体缺口时可以回读。{details}"


def repeat_read_notice(
    history: tuple[AssistantMessage | ToolMessage, ...],
    *,
    snapshot_sha256: str,
    evidence_ids: tuple[str, ...],
    paged: bool,
) -> RepeatReadNotice | None:
    """只在最新一对成功交互是该阅读身份的第二次时产生提醒。"""
    tool_name = "read_evidence_page" if paged else "read_evidence"
    argument_type = PagedReadEvidenceArguments if paged else ReadEvidenceArguments
    previous: list[ReadEvidenceArguments] = []
    latest = None
    for model, tool in zip(history[::2], history[1::2], strict=True):
        latest = None
        if not isinstance(model, AssistantMessage) or not isinstance(tool, ToolMessage):
            continue
        if len(model.tool_calls) != 1:
            continue
        call = model.tool_calls[0]
        if call.name != tool_name or tool.name != tool_name or tool.tool_call_id != call.id:
            continue
        args = argument_type.model_validate(call.args)
        if args.snapshot_sha256 != snapshot_sha256 or args.evidence_id not in evidence_ids:
            continue
        previous.append(args)
        latest = args
    if latest is None or previous.count(latest) != 2:
        return None
    return RepeatReadNotice(
        evidence_id=latest.evidence_id,
        offset=latest.offset if isinstance(latest, PagedReadEvidenceArguments) else None,
    )


def require_repeat_capacity(
    arguments: ReadEvidenceArguments,
    previous: Iterable[ReadEvidenceArguments],
    *,
    paged: bool = False,
) -> None:
    # 参数已通过严格契约归一化，调用 ID 和 JSON 字段顺序不影响同一请求身份。
    if paged:
        key = (arguments.evidence_id, arguments.snapshot_sha256, getattr(arguments, "offset", 0))
        repeated = sum(
            (item.evidence_id, item.snapshot_sha256, getattr(item, "offset", 0)) == key
            for item in previous
        )
    else:
        repeated = sum(item == arguments for item in previous)
    if repeated >= MAX_IDENTICAL_READS:
        raise TaskFactConflict("evidence_read_repeat_limit", "同一尝试的相同证据读取已达三次上限")
