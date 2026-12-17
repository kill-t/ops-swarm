export interface BoundRecord {
  id: string;
  content_sha256: string;
  incident_version: number;
}

export interface ApprovalBasisSection {
  title: string;
  fields: { label: string; value: string }[];
}

export interface RollbackStep {
  action_type: string;
  target_name: string;
  parameters: { current_version?: string; target_version?: string };
}

export interface PreparedReleaseRecord extends BoundRecord {
  expires_at: string;
  approval_decision_id: string;
  verification_version: number;
  content: {
    step: Pick<RollbackStep, "target_name">;
    cas_command: { expected_version: string; expected_revision: number; target_version: string };
  };
}

export function approvalAvailability(
  availability: string, record: BoundRecord, incidentVersion: number,
): string {
  if (availability === "expired") return "有效期已过";
  if (availability === "superseded") return "已被更新的核验版本替代";
  if (availability === "recorded") return "历史决定";
  if (availability === "pending") return "待记录";
  if ((availability === "current" || availability === "stale") && record.incident_version !== incidentVersion) {
    return `绑定事故 v${record.incident_version}，当前为 v${incidentVersion}`;
  }
  if (availability === "stale") return "服务端判定依据已失效";
  return availability === "current" ? "当前依据" : "状态未返回";
}

export function approvalOutcome(
  availability: string, record: BoundRecord & { outcome?: string }, incidentVersion: number,
): string {
  const outcomes: Record<string, string> = { approved: "已批准", rejected: "已拒绝", expired: "到期结案" };
  const decision = outcomes[record.outcome ?? ""] ?? "待决定";
  return `${decision} · ${approvalAvailability(availability, record, incidentVersion)}`;
}

export function approvalBasis(
  title: string, record: BoundRecord, fields: Record<string, string | number | undefined>,
): ApprovalBasisSection {
  return {
    title,
    fields: Object.entries({
      ...fields, "绑定事故版本": `v${record.incident_version}`, "记录 ID": record.id,
      "内容 SHA-256": record.content_sha256,
    }).flatMap(([label, value]) => value === undefined ? [] : [{ label, value: String(value) }]),
  };
}

export function releaseBasis(record: PreparedReleaseRecord): ApprovalBasisSection {
  const { step, cas_command: cas } = record.content;
  return approvalBasis("回滚准备", record, {
    "目标服务": step.target_name,
    "预期版本": cas.expected_version,
    "预期发布修订": cas.expected_revision,
    "回滚目标版本": cas.target_version,
    "核验版本": record.verification_version,
    "核验批准 ID": record.approval_decision_id,
    "派发有效期": record.expires_at,
  });
}
