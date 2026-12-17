"""把已验证来源投影为待审核事实草稿，不归纳新规律。"""

from uuid import uuid5

from opsswarm.experience.contracts import (
    ExperienceDraft,
    ExperienceError,
    ExperienceEvidenceReference,
    ExperienceSource,
    ExperienceSourceValue,
    LiveExperienceSource,
)
from opsswarm.reports.models import LiveIncidentReportContent


def project_source(source: ExperienceSourceValue) -> ExperienceDraft:
    """保留原判断强度与反证关系，不输出处置指令。"""
    try:
        if isinstance(source, LiveExperienceSource):
            return _project_live_source(source)
        return _project_source(source)
    except ExperienceError:
        raise
    except ValueError:
        raise ExperienceError("source_conflict", "经验来源或候选投影校验失败") from None


def _project_source(source: ExperienceSource) -> ExperienceDraft:
    source = ExperienceSource.model_validate(source.model_dump(mode="python"))
    hypothesis = source.hypothesis
    verification = source.verification
    relations = {item.evidence_item_id: item.relation for item in hypothesis.evidence_assessments}
    return ExperienceDraft(
        service_name=source.service_name,
        data_source_mode=source.data_source_mode,
        historical_summary=(
            f"历史事故 {source.report.content.incident.reference} 已关闭。"
            f"当时记录的假设为：{hypothesis.statement}；判断状态为 {hypothesis.status.value}，"
            f"置信度为 {hypothesis.confidence}。"
            f"历史执行状态为 {source.execution.status.value}；"
            f"验证 {verification.rule.signal} 的状态为 {verification.status.value}，"
            f"成功样本 {verification.successful_sample_count} 条。"
            "这些内容仅复述历史记录，尚未经过经验审核。"
        ),
        fault_tags=(hypothesis.root_cause.value,),
        preconditions=(
            f"适用服务仅为 {source.service_name}",
            "适用环境仅为隔离本地 Docker Compose 演练环境",
            f"调查材料来源模式为 {source.data_source_mode.value}，不得无说明跨范围使用",
            f"验证样本独立来源为 {verification.verifier_name}",
        ),
        evidence_refs=tuple(
            ExperienceEvidenceReference(
                evidence_item_id=item.id,
                evidence_id=item.observation.evidence_id,
                content_hash=item.content_hash,
                kind=item.observation.kind,
                relations=(relations[item.id],) if item.id in relations else (),
            )
            for item in source.evidence
        ),
        sample_ids=tuple(item.id for item in verification.samples),
        hypothesis_status=hypothesis.status.value,
        verifier_name=verification.verifier_name,
    )


def _project_live_source(source: LiveExperienceSource) -> ExperienceDraft:
    source = LiveExperienceSource.model_validate(source.model_dump(mode="python"))
    content = source.report.content
    assert isinstance(content, LiveIncidentReportContent)
    disposition = content.candidate_disposition
    observation = disposition.samples[0].observation
    assert observation is not None
    hypothesis = disposition.hypothesis.hypothesis
    status = (
        "support_sufficient" if disposition.review.support_is_sufficient else "support_insufficient"
    )
    run_id = disposition.convergence.investigation_run_id
    return ExperienceDraft(
        service_name=source.service_name,
        data_source_mode=source.data_source_mode,
        historical_summary=(
            f"现场事故 {content.incident.reference} 已关闭。"
            f"开放假设为：{hypothesis.statement}。置信度为 {hypothesis.confidence}，"
            f"独立审查判断为 {status}。"
            f"历史处置后的订单探针记录了 {len(disposition.samples)} 次成功采样。"
            f"原复盘保留了 {len(hypothesis.unresolved_questions)} 个未解问题。"
            "这些事实尚未经过经验审核。"
        ),
        fault_tags=("open_hypothesis",),
        preconditions=(
            f"适用服务仅为 {source.service_name}",
            "适用环境仅为隔离本地 Docker Compose 演练环境",
            "调查材料来源模式为 live，应用前须核对原复盘的未解问题与反证",
        ),
        evidence_refs=tuple(
            ExperienceEvidenceReference(
                evidence_item_id=uuid5(run_id, f"report-evidence:{item.evidence_id}"),
                evidence_id=item.evidence_id,
                content_hash=item.content_sha256,
                kind=item.kind,
                relations=(item.relation,),
            )
            for item in disposition.evidence
        ),
        sample_ids=tuple(
            uuid5(sample.attempt_id, f"recovery-sample:{sample.sequence}")
            for sample in disposition.samples
        ),
        hypothesis_status=status,
        verifier_name=observation.source,
    )
