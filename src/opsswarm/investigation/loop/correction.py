"""专业调用版本、可纠正原因及固定提示。"""

from typing import Final, Literal

CorrectionPolicy = Literal["single-tool-correction-v1", "single-tool-correction-v2"]
CorrectionReason = Literal["parallel_evidence_reads", "malformed_specialist_report"]
SINGLE_TOOL_CORRECTION: Final = "single-tool-correction-v1"
REPORT_TOOL_CORRECTION: Final = "single-tool-correction-v2"
CORRECTION_POLICIES = (SINGLE_TOOL_CORRECTION, REPORT_TOOL_CORRECTION)
PARALLEL_EVIDENCE_READS: Final = "parallel_evidence_reads"
MALFORMED_SPECIALIST_REPORT: Final = "malformed_specialist_report"
CORRECTION_REASONS = (PARALLEL_EVIDENCE_READS, MALFORMED_SPECIALIST_REPORT)
CORRECTION_HINT = (
    " 上一次请求了多条读取，系统已拒绝且未执行任何一条。"
    "本次仅选择一条尚需的证据，返回恰好一个工具调用。"
    "拿到结果后才可以在后续回复读取下一条。"
)


REPORT_CORRECTION_HINT = (
    " 上一次报告参数无法解析，系统已拒绝。只调用一次 SpecialistReport，"
    "参数必须是合法的 JSON 对象。用简短语句保留时间、反证和证据引用，避免粘贴含引号的原始日志。"
)


def allowed_correction(policy: str | None, error_code: str | None) -> CorrectionReason | None:
    if error_code == PARALLEL_EVIDENCE_READS and policy in CORRECTION_POLICIES:
        return PARALLEL_EVIDENCE_READS
    if error_code == MALFORMED_SPECIALIST_REPORT and policy == REPORT_TOOL_CORRECTION:
        return MALFORMED_SPECIALIST_REPORT
    return None


def correction_hint(reason: CorrectionReason | None) -> str:
    if reason == PARALLEL_EVIDENCE_READS:
        return CORRECTION_HINT
    if reason == MALFORMED_SPECIALIST_REPORT:
        return REPORT_CORRECTION_HINT
    return ""


class SpecialistCorrectionRequested(ValueError):
    """违规响应已拒绝，仅请求一次受限重发。"""

    def __init__(self, reason: CorrectionReason) -> None:
        super().__init__(reason)
        self.reason = reason
