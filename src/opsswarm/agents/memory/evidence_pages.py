"""校验真实分页交互，再复用原有重复正文引用护栏。"""

import json
from uuid import UUID

from opsswarm.agents.memory.evidence_duplicates import HistoryProjection, deduplicate_history
from opsswarm.investigation.budget.model_contracts import TextModelMessage
from opsswarm.investigation.context.evidence_pages import (
    ContextEvidencePage,
    parse_evidence_result,
    render_evidence,
)
from opsswarm.investigation.loop.contracts import (
    AssistantMessage,
    PagedReadEvidenceArguments,
    ToolMessage,
)
from opsswarm.investigation.loop.messages import validate_history
from opsswarm.investigation.loop.prompts import PAGE_DEDUP_PROMPT, PAGE_PROMPT


def project_page_history(
    history: tuple[AssistantMessage | ToolMessage, ...],
    *,
    run_id: UUID,
    task_id: UUID,
    snapshot_sha256: str,
    evidence_ids: tuple[str, ...],
) -> HistoryProjection:
    validate_history(
        (
            TextModelMessage(role="system", content=""),
            TextModelMessage(role="user", content=""),
            *history,
        )
    )
    for index in range(0, len(history), 2):
        request, response = history[index : index + 2]
        assert isinstance(request, AssistantMessage) and isinstance(response, ToolMessage)
        call = request.tool_calls[0]
        if call.name != "read_evidence_page":
            raise ValueError("分页历史只接受已授权的分页工具")
        args = PagedReadEvidenceArguments.model_validate(call.args)
        raw = json.loads(response.content)
        detail = parse_evidence_result(response.content)
        if (
            raw["investigation_run_id"] != str(run_id)
            or raw["task_id"] != str(task_id)
            or raw["snapshot_sha256"] != snapshot_sha256
            or detail.version != "task-evidence-live-dynamic-mcp-v1"
            or detail.evidence.evidence_id not in evidence_ids
            or args.evidence_id != detail.evidence.evidence_id
            or args.snapshot_sha256 != snapshot_sha256
            or (isinstance(detail, ContextEvidencePage) and detail.page.offset != args.offset)
            or (
                not isinstance(detail, ContextEvidencePage)
                and (args.offset != 0 or render_evidence(detail, 0) != detail)
            )
        ):
            raise ValueError("属性页历史的归属、位置或快照不匹配")
    return deduplicate_history(
        history,
        HistoryProjection(history, (), PAGE_PROMPT),
        snapshot_sha256=snapshot_sha256,
        reference_prompt=PAGE_DEDUP_PROMPT,
        reference_version="evidence-page-duplicate-v1",
    )
