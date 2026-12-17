import type { IncidentStatus } from "./types/incidents";

export const statusLabels: Record<IncidentStatus, string> = {
  open: "待处理", investigating: "调查中", awaiting_approval: "待审批",
  mitigating: "处置中", verifying: "验证中", resolved: "已恢复", closed: "已关闭",
};
