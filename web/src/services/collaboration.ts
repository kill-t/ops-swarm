import { requestJson } from "./api";
import type { ConvergenceReadback, ExecutionReadback, RecoveryReadback } from "../types/disposition";
import type { EvidenceItem, EvidenceKind } from "../types/evidence-board";
import {
  approvalAvailability, approvalBasis, approvalOutcome, releaseBasis,
  type ApprovalBasisSection, type BoundRecord, type PreparedReleaseRecord, type RollbackStep,
} from "./approval-basis";

export interface Command {
  label: string;
  permission: string;
  path: string;
  body: Record<string, unknown>;
  input?: "statement" | "confirm" | "conditions";
  catalog?: ConditionItem[];
  preparesRelease?: boolean;
  section?: "disposition";
}

export interface ConditionItem {
  condition_id: string;
  text: string;
}

export interface CollaborationPanel {
  execution?: ExecutionReadback;
  recovery?: RecoveryReadback;
  convergence?: ConvergenceReadback;
  facts: { title: string; value: string }[];
  dispositionFacts: { title: string; value: string }[];
  approvalBasis?: ApprovalBasisSection[];
  commands: Command[];
  tasks: CollaborationTask[];
  runPath: string;
  reviewId: string | null;
  pending: boolean;
}

interface CollaborationTaskAttempt {
  id: string;
  attempt_number: number;
  status: "running" | "succeeded" | "failed" | "lease_expired";
  outcome: { error_code: string | null } | null;
}

export interface CollaborationTask {
  id: string;
  round: number;
  role: EvidenceKind;
  goal: string;
  status: "pending" | "running" | "succeeded" | "failed";
  version: number;
  attempts: CollaborationTaskAttempt[];
  followUp?: { service: string; start: string; end: string };
  queryWindow?: { service: string; start: string; end: string };
}

type TaskEvidence = Pick<EvidenceItem, "evidence_id" | "summary" | "source" | "observed_at">;

interface TaskEvidenceRecord {
  attempt_id: string;
  snapshot: { evidence: TaskEvidence[] };
}

interface TaskResultRecord {
  attempt_id: string;
  result: { report: { summary: string; findings: string[] }; evidence: TaskEvidence[] };
}

interface TaskWorkingSummary {
  summary: { read_evidence_ids: string[] };
}

interface FollowUpScope {
  round_number: number;
  window_end: string;
  permits_dispatch: boolean;
  prior_uncovered: boolean;
  items: {
    suggestion: { role: EvidenceKind; question: string };
    coverage: "full" | "partial" | "unavailable";
    targets: {
      target: {
        service_name: string; kind: EvidenceKind; signal: string; question: string;
        lookback_seconds: number; end_offset_seconds: number;
      };
      authorized_lookback_seconds: number | null;
      gaps: (keyof typeof followUpGapLabels)[];
    }[];
  }[];
}

const followUpGapLabels = {
  service_outside_run: "超出本次调查服务",
  role_mismatch: "该角色未获此来源权限",
  signal_unavailable: "现场来源无此信号",
  window_end_outside_cutoff: "窗口结束时间与现场截止不一致",
  window_not_whole_minutes: "现场来源只读完整分钟",
  window_exceeds_limit: "部分时段超出该角色的查询上限",
};

export type CollaborationTaskReadback =
  | { kind: "evidence"; record: TaskEvidenceRecord | null }
  | { kind: "result"; record: TaskResultRecord | null; readEvidenceIds?: string[] };

export async function readCollaborationTask(
  runPath: string, task: CollaborationTask, signal: AbortSignal,
): Promise<CollaborationTaskReadback> {
  const path = `${runPath}/collaboration/tasks/${encodeURIComponent(task.id)}`;
  if (task.status === "succeeded") {
    const [record, receipt] = await Promise.all([
      requestJson<TaskResultRecord | null>(`${path}/result`, { signal }),
      task.followUp ? requestJson<TaskWorkingSummary | null>(`${path}/working-summary`, { signal }) : null,
    ]);
    return { kind: "result", record, readEvidenceIds: receipt?.summary.read_evidence_ids };
  }
  const record = await requestJson<TaskEvidenceRecord | null>(`${path}/evidence`, { signal });
  return { kind: "evidence", record };
}

interface Navigation {
  run_id: string;
  status: string;
  handoff: {
    id: string;
    source_sha256: string;
    destination: string;
    unreviewed_round_id?: string;
    insufficient_evidence?: {
      reason: "empty_snapshot" | "model_abstained";
      abstention: {
        known_evidence_ids: string[];
        counter_evidence_ids: string[];
        conflicts: string[];
        unresolved_questions: string[];
        suggested_checks: string[];
      } | null;
    };
    synthesis_input_rejection?: {
      estimated_input_tokens: number;
      input_token_capacity: number;
    };
  } | null;
  handoff_sha256: string | null;
  preparation_id: string | null;
  review_job_id: string | null;
  review_route_sha256: string | null;
  candidate_id: string | null;
  review_rationale: string | null;
  unreviewed_hypothesis?: { hypothesis: { statement: string } };
  follow_up_scopes?: FollowUpScope[];
  review_id: string | null;
  experience_ids: string[] | null;
}

interface RecordView<T> {
  record: T | null;
  availability: string;
}

export interface ReleasePreparation {
  request: RecordView<PreparedReleaseRecord>;
}

export function dispatchCommand(path: string, record: BoundRecord): Command {
  return {
    label: "派发演练回滚", section: "disposition", permission: "execute_action", path: path + "/execution-job",
    body: {
      expected_incident_version: record.incident_version,
      request_id: record.id, request_content_sha256: record.content_sha256,
    },
    input: "confirm",
  };
}

interface Job {
  status: string;
  last_error_code: string | null;
  availability: string;
}

export interface ReviewEvidenceReads {
  review_id: string;
  round_number: number;
  claim_citations?: {
    statement: string;
    evidence_id: string;
    review_use: "support" | "counter";
    receipt_status: "covered" | "outside_read" | "excerpt_unverified";
    read_call_ids: string[];
  }[];
  evidence: {
    evidence_id: string;
    specialist: "log" | "metric" | "change";
    read_status: "unread" | "partial" | "complete";
    page_coverage: { ranges: [number, number][]; total_bytes: number } | null;
    review_use: "support" | "counter" | null;
  }[];
}

export function getReviewEvidenceReads(runPath: string, reviewId: string, signal: AbortSignal) {
  return requestJson<ReviewEvidenceReads>(
    `${runPath}/collaboration/reviews/${encodeURIComponent(reviewId)}/evidence-reads`, { signal },
  );
}

interface ConditionRecord extends BoundRecord {
  version: number;
  expires_at: string;
  content: {
    status: string;
    items: { condition: ConditionItem; status: string; explanation: string }[];
  };
}

export async function loadCollaboration(
  incidentId: string,
  incidentVersion: number,
  signal: AbortSignal,
  includeTaskDetails = true,
): Promise<CollaborationPanel | null> {
  const get = <T>(path: string) => requestJson<T>(path, { signal });
  const navigation = await get<Navigation | null>(
    `/api/v1/incidents/${encodeURIComponent(incidentId)}/collaboration-navigation`,
  );
  if (!navigation) return null;

  const { status, handoff } = navigation;
  const unreviewedFollowUp = Boolean(handoff?.unreviewed_round_id);
  const synthesisRejection = handoff?.synthesis_input_rejection;
  const insufficient = handoff?.insufficient_evidence;
  const base = `/api/v1/investigations/${encodeURIComponent(navigation.run_id)}`;
  const panel: CollaborationPanel = {
    facts: [], dispositionFacts: [], commands: [], tasks: [], runPath: base,
    reviewId: navigation.review_id ?? null,
    pending: status === "queued" || status === "running",
  };
  const fact = (title: string, value: string | null | undefined) => {
    if (value) panel.facts.push({ title, value });
  };
  const recordCommand = (section?: Command["section"]): AddCommand =>
    (label, permission, path, body, input, catalog) =>
      panel.commands.push({ label, permission, path, body, input, catalog, section });
  const command = recordCommand();
  const [collaboration, budget] = await Promise.all([
    includeTaskDetails ? get<{ rounds: {
      round_number: number;
      tasks: (Pick<CollaborationTask, "id" | "status" | "version" | "attempts"> & {
        assignment: Pick<CollaborationTask, "role" | "goal"> & {
          service_name?: string; window_start?: string; window_end?: string;
        };
      })[];
    }[] }>(base + "/collaboration") : { rounds: [] },
    includeTaskDetails ? get<{
      policy: { max_model_calls: number; max_tool_calls: number };
      reserved_model_calls: number;
      reserved_tool_calls: number;
      deadline: string | null;
    }>(base + "/call-budget") : null,
  ]);
  fact("调查状态", status);
  fact(unreviewedFollowUp && !insufficient ? "首轮独立审查意见" : "独立审查意见", navigation.review_rationale);
  const scopes = navigation.follow_up_scopes ?? [];
  const scopeUncovered = scopes.some(
    (scope) => scope.prior_uncovered || scope.items.some((item) => item.coverage !== "full"),
  );
  const coverageLabels = { full: "范围可查", partial: "仅部分可查", unavailable: "无法取证" };
  const roleLabels = { log: "日志", metric: "指标", change: "变更" };
  for (const scope of scopes) {
    for (const item of scope.items) {
      const nextTasks = collaboration.rounds.find(
        (round) => round.round_number === scope.round_number + 1,
      )?.tasks;
      const hasTask = nextTasks?.some((task) => task.assignment.role === item.suggestion.role);
      const state = hasTask ? "已创建取证任务"
        : scope.permits_dispatch && item.coverage !== "unavailable" ? "等待创建取证任务" : "未派发";
      fact(`第 ${scope.round_number} 轮补查问题`,
        `${item.suggestion.question} · ${coverageLabels[item.coverage]} · ${state}`);
      for (const { target, authorized_lookback_seconds, gaps } of item.targets) {
        const finish = target.end_offset_seconds
          ? `截止前 ${target.end_offset_seconds} 秒` : scope.window_end;
        const requested = `${target.service_name} · ${roleLabels[target.kind]} · ${target.signal} · 回看 ${target.lookback_seconds} 秒，结束于 ${finish}`;
        const authorized = authorized_lookback_seconds
          ? `授权窗口回看 ${authorized_lookback_seconds} 秒` : "无授权查询";
        const gap = gaps.length ? ` · 待核实：${gaps.map((code) => followUpGapLabels[code]).join("、")}` : "";
        fact(target.question, `${requested} · ${authorized}${gap}`);
      }
    }
  }
  if (scopeUncovered) fact("未覆盖的关键补查", "仍待人工核实，当前证据不足以进入候选。");
  if (insufficient) {
    fact("证据不足交接", insufficient.reason === "empty_snapshot"
      ? "本轮取证成功，所有快照为空，待人工补充材料。"
      : "本轮综合判断证据不足，待人工核查。");
    const decision = insufficient.abstention;
    if (decision) {
      fact("已知证据", decision.known_evidence_ids.join("、"));
      fact("反证", decision.counter_evidence_ids.join("、"));
      fact("证据冲突", decision.conflicts.join("、"));
      fact("未解问题", decision.unresolved_questions.join("、"));
      fact("建议检查项", decision.suggested_checks.join("、"));
    }
  } else if (unreviewedFollowUp) {
    fact("补查交接", synthesisRejection
      ? `第二轮证据已保存，综合输入估算 ${synthesisRejection.estimated_input_tokens} Token，超过单次上限 ${synthesisRejection.input_token_capacity} Token，待人工核查。`
      : "第二轮证据已保存，模型调用额度耗尽，待人工核查。");
    fact("第二轮未审假设", navigation.unreviewed_hypothesis?.hypothesis.statement);
  }
  fact("历史经验引用", navigation.experience_ids?.join("、") || "暂无引用");
  if (budget) fact(
    "共享调用预算",
    `模型 ${budget.reserved_model_calls}/${budget.policy.max_model_calls} · 工具 ${budget.reserved_tool_calls}/${budget.policy.max_tool_calls} · 截止 ${budget.deadline ?? "尚未开始"}`,
  );
  panel.tasks = collaboration.rounds.flatMap((round) => round.tasks.map((task) => {
    const { role, goal, service_name: service, window_start: start, window_end: end } = task.assignment;
    const scoped = scopes.some(
      (scope) => scope.permits_dispatch && scope.round_number + 1 === round.round_number,
    );
    return {
      id: task.id, round: round.round_number, role, goal, status: task.status,
      version: task.version, attempts: task.attempts,
      followUp: scoped && service && start && end ? { service, start, end } : undefined,
      ...(!scoped && service && start && end ? { queryWindow: { service, start, end } } : {}),
    };
  }));

  const writable = status === "await_candidate" || status === "await_human";
  let source = handoff?.destination === "candidate_evaluation" ? {
    source_kind: "terminal_handoff",
    source_id: handoff.id,
    source_sha256: navigation.handoff_sha256,
    expected_wait_version: null as number | null,
  } : null;
  if (status === "await_human" && handoff) {
    const path = base + "/human-wait";
    const wait = await get<{
      state_version: number;
      events: { id: string; command: { items?: { kind: string; text: string }[] } }[];
    }>(path);
    for (const event of wait.events) {
      for (const item of event.command.items ?? []) fact("人工补充 · " + item.kind, item.text);
    }
    const basis = {
      handoff_id: handoff.id,
      source_sha256: handoff.source_sha256,
      expected_wait_version: wait.state_version,
    };
    if (wait.state_version < 16 && !navigation.candidate_id) {
      command("提交人工补充", "manage_incident", path + "/supplements",
        { ...basis, action: "supplement" }, "statement");
    }
    if (!navigation.candidate_id) {
      command("取消本次调查", "manage_incident", path + "/cancel",
        { ...basis, action: "cancel" }, "confirm");
    }
    if (!unreviewedFollowUp && !scopeUncovered && !navigation.preparation_id && wait.state_version > 1) {
      command("准备重评材料", "manage_incident", path + "/preparations",
        { ...basis, action: "prepare" });
    }
    if (navigation.preparation_id) {
      const preparationPath = path + "/preparations/" + navigation.preparation_id;
      const prepared = await get<Job & { artifact_sha256: string; availability_reason: string }>(
        preparationPath,
      );
      panel.pending ||= prepared.availability === "pending";
      fact("重评材料", prepared.availability_reason || prepared.last_error_code || prepared.status);
      if (prepared.availability === "ready" && !navigation.review_job_id) {
        command("提交独立重评", "manage_incident", preparationPath + "/reassessments",
          { ...basis, action: "reassess", preparation_sha256: prepared.artifact_sha256 });
      }
      if (navigation.review_job_id) {
        const reviewPath = preparationPath + "/reassessments/" + navigation.review_job_id;
        const review = await get<Job & { result: { content: { proposal: { rationale: string } } } | null }>(
          reviewPath,
        );
        panel.pending ||= review.availability === "pending";
        fact("人工重评", review.result?.content.proposal.rationale || review.last_error_code || review.status);
        if (review.status === "succeeded") {
          const route = await get<RecordView<{
            id: string; wait_version: number;
            decision: { route: string; blocking_reason_codes: string[] };
          }>>(reviewPath + "/route");
          panel.pending ||= route.availability === "pending";
          fact("重评去向", route.record?.decision.route);
          fact("重评阻断", route.record?.decision.blocking_reason_codes.join("、"));
          if (route.record?.decision.route === "candidate_evaluation" && route.availability === "current") {
            // 重评去向可能在导航读取后才落库，需继续刷新以取得完整依据摘要。
            panel.pending ||= !navigation.review_route_sha256;
            source = {
              source_kind: "human_route", source_id: route.record.id,
              source_sha256: navigation.review_route_sha256,
              expected_wait_version: route.record.wait_version,
            };
          }
        }
      }
    }
  }

  const dispositionFact = (title: string, value: string | null | undefined) => {
    if (value) panel.dispositionFacts.push({ title, value });
  };
  const dispositionCommand = recordCommand("disposition");
  const candidates = base + "/candidate-evaluations";
  if (!navigation.candidate_id && writable && source?.source_sha256) {
    dispositionCommand("评估单步骤候选", "manage_incident", candidates, { ...source, action: "evaluate_candidate" });
  }
  if (navigation.candidate_id) {
    await loadDisposition(get, candidates + "/" + navigation.candidate_id, incidentVersion,
      writable, dispositionFact, dispositionCommand, panel);
  }
  if (status === "settled") {
    const convergence = await get<{ record: ConvergenceReadback | null }>(
      base + "/incident-convergence",
    );
    panel.pending ||= !convergence.record;
    panel.convergence = convergence.record ?? undefined;
    if (convergence.record?.outcome === "observed_failure") {
      const path = base + "/reinvestigation-admission";
      const admission = await get<RecordView<BoundRecord>>(path);
      if (!admission.record && convergence.record.after_version === incidentVersion) {
        dispositionCommand("申请一次失败回流", "manage_incident", path, {
          action: "request_reinvestigation", convergence_sha256: convergence.record.content_sha256,
          expected_incident_version: convergence.record.after_version,
        });
      }
      if (admission.record) {
        const route = await get<RecordView<{ route: string; blocking_reason_codes: string[] }>>(
          base + "/reinvestigation-routing",
        );
        panel.pending ||= route.availability === "pending";
        dispositionFact("失败回流交接", route.record?.route === "await_human" ? "等待工程师接管" : route.availability);
        dispositionFact("交接原因", route.record?.blocking_reason_codes.join("、"));
        if (!route.record) {
          const stages = await Promise.all(["coordination", "dispatch", "execution", "synthesis", "review"]
            .map((stage) => get<{
              status?: string; last_error_code?: string;
              record?: { status: string; reason_code: string };
              tasks?: { status: string; last_error_code?: string }[];
            }>(base + "/reinvestigation-" + stage)));
          stages.forEach((stage, index) => dispositionFact(
            ["回流协调", "回流分派", "回流取证", "回流综合", "回流独立审查"][index]!,
            stage.last_error_code ?? stage.record?.reason_code ?? stage.status ?? stage.record?.status
              ?? stage.tasks?.map((task) => task.last_error_code ?? task.status).join("、"),
          ));
        }
      }
    }
  }
  return panel;
}

type AddCommand = (label: string, permission: string, path: string, body: Command["body"],
  input?: Command["input"], catalog?: ConditionItem[]) => void;

interface ApprovalDecision extends BoundRecord {
  outcome: string;
  decided_by_id: string;
  created_at: string;
}

async function loadDisposition(
  get: <T>(path: string) => Promise<T>,
  path: string,
  incidentVersion: number,
  writable: boolean,
  fact: (title: string, value: string | null | undefined) => void,
  command: AddCommand,
  panel: CollaborationPanel,
): Promise<void> {
  const job = await get<Job & {
    wait_version: number | null;
    result: { content_sha256: string; content: {
      disposition: string; proposal: { rationale: string };
    } } | null;
  }>(path);
  panel.pending ||= job.availability === "pending";
  fact("候选评估", job.result?.content.proposal.rationale || job.last_error_code || job.status);
  if (!job.result || job.result.content.disposition !== "planning_review") return;
  const editable = writable && job.availability === "current";
  const expected = { expected_incident_version: incidentVersion };
  const wait = { ...expected, expected_wait_version: job.wait_version };
  const planPath = path + "/action-plan";
  const plan = await get<RecordView<BoundRecord & {
    content: {
      plan: { steps: RollbackStep[]; summary: string; risk_level: "low" | "medium" | "high" | "critical" };
      evidence_ids: string[];
      preconditions: string[];
      unresolved_questions: string[];
    };
  }>>(planPath);
  if (!plan.record) {
    if (editable) command("创建单步骤草案", "plan_action", planPath,
      { ...wait, action: "create_plan", candidate_result_sha256: job.result.content_sha256 });
    return;
  }
  const { plan: draftPlan, evidence_ids: evidenceIds } = plan.record.content;
  const [step] = draftPlan.steps;
  const risks = { low: "低", medium: "中", high: "高", critical: "严重" };
  fact("处置草案", step?.action_type === "rollback_release" ? "演练版本回滚" : step?.action_type);
  const basis = panel.approvalBasis = [approvalBasis("处置草案", plan.record, {
    "摘要": draftPlan.summary,
    "风险等级": risks[draftPlan.risk_level],
    "适用状态": approvalAvailability(plan.availability, plan.record, incidentVersion),
    "证据 ID": evidenceIds?.join("、"),
    "目标服务": step?.target_name,
    "当前版本": step?.parameters.current_version,
    "回滚目标版本": step?.parameters.target_version,
  })];
  for (const item of plan.record.content.preconditions) fact("前置条件", item);
  for (const item of plan.record.content.unresolved_questions) fact("未解问题", item);
  const approvalPath = planPath + "/approval-request";
  const approval = await get<RecordView<BoundRecord & {
    plan_content_sha256: string; expires_at: string; requested_by_id: string;
  }>>(
    approvalPath,
  );
  if (!approval.record) {
    if (editable && plan.availability === "current") command("申请草案审批", "request_approval", approvalPath,
      { ...wait, action: "request_approval", plan_content_sha256: plan.record.content_sha256,
        acknowledge_unresolved_conditions: true }, "confirm");
    return;
  }
  const decision = await get<RecordView<ApprovalDecision>>(approvalPath + "/decision");
  const draftBasis = decision.record ?? approval.record;
  const draftAvailability = decision.record ? decision.availability : approval.availability;
  const draftState = approvalOutcome(draftAvailability, draftBasis, incidentVersion);
  fact("草案审批", draftState);
  basis.push(approvalBasis("草案审批", draftBasis, {
    "请求 ID": decision.record ? approval.record.id : undefined,
    "状态": draftState,
    "申请人": approval.record.requested_by_id,
    "审批人": decision.record?.decided_by_id,
    "决定时间": decision.record?.created_at,
    "绑定草案 SHA-256": approval.record.plan_content_sha256,
    "审批有效期": approval.record.expires_at,
  }));
  if (!decision.record) {
    // 草案审批已推进事故版本，此阶段使用审批请求自身的适用性与版本。
    const request = approval.record;
    if (writable && approval.availability === "current" && request.incident_version === incidentVersion) {
      for (const action of ["approve", "reject"]) command(
        action === "approve" ? "批准草案" : "拒绝草案", "decide_approval", approvalPath + "/decision", {
          ...expected, action, request_id: request.id,
          plan_content_sha256: request.plan_content_sha256,
          acknowledge_unresolved_conditions: action === "approve",
        }, action === "approve" ? "confirm" : undefined,
      );
    }
    return;
  }
  if (decision.record.outcome !== "approved") return;
  const decisionCurrent = writable && decision.availability === "current"
    && decision.record.incident_version === incidentVersion;
  const conditionPath = path + "/execution-conditions";
  const conditions = await get<{
    catalog: ConditionItem[]; condition_version: number; latest: ConditionRecord | null;
    availability: string;
  }>(conditionPath);
  const latest = conditions.latest;
  fact("条件核验", latest
    ? `${latest.content.status} · ${approvalAvailability(conditions.availability, latest, incidentVersion)}`
    : "待核验");
  if (latest) basis.push(approvalBasis("条件核验", latest, {
    "核验版本": latest.version, "核验有效期": latest.expires_at,
  }));
  for (const item of latest?.content.items ?? []) {
    fact(item.condition.text, `${item.status} · ${item.explanation}`);
  }
  const renewConditions = (reason: string): void => {
    fact("核验续接", reason);
    if (!decisionCurrent || (!latest && conditions.availability !== "pending")) {
      fact("续接阻断", "原草案批准或候选依据已失效，请由工程师接管；不能复用旧批准。");
      return;
    }
    if (conditions.condition_version >= 8) {
      fact("续接阻断", "已达到八个核验版本上限，请由工程师接管。");
      return;
    }
    command(latest ? "重新提交条件核验" : "提交逐条条件核验", "verify_action", conditionPath, {
      ...expected, decision_id: decision.record!.id,
      decision_content_sha256: decision.record!.content_sha256,
      expected_condition_version: conditions.condition_version, previous_content_sha256: latest?.content_sha256 ?? null,
    }, "conditions", conditions.catalog);
  };
  if (!latest || latest.content.status === "blocked") {
    renewConditions("请核对当前条件；新核验版本必须重新审批。");
  }
  if (latest?.content.status === "plan_revision_required") {
    fact("续接阻断", "当前核验要求修改计划，请由工程师接管，不能沿用原方案执行。");
  }
  if (!latest || latest.content.status !== "ready_for_review") return;
  const versionPath = conditionPath + "/versions/" + latest.version;
  const conditionApprovalPath = versionPath + "/approval-request";
  const conditionRequest = await get<RecordView<BoundRecord & {
    expires_at: string; requested_by_id: string; verification_content_sha256: string;
  }>>(conditionApprovalPath);
  if (!conditionRequest.record) {
    if (conditions.availability === "expired" || conditions.availability === "stale") {
      renewConditions("原核验已失效，需要重新核验并审批。");
      return;
    }
    if (decisionCurrent && conditions.availability === "current" && latest.incident_version === incidentVersion) command("申请核验审批", "request_approval", conditionApprovalPath, {
      ...expected, verification_id: latest.id, verification_content_sha256: latest.content_sha256,
    });
    return;
  }
  const conditionDecision = await get<RecordView<ApprovalDecision>>(
    conditionApprovalPath + "/decision",
  );
  const verificationBasis = conditionDecision.record ?? conditionRequest.record;
  const verificationAvailability = conditionDecision.record
    ? conditionDecision.availability : conditionRequest.availability;
  const verificationState = approvalOutcome(verificationAvailability, verificationBasis, incidentVersion);
  fact("核验审批", verificationState);
  basis.push(approvalBasis("核验审批", verificationBasis, {
    "请求 ID": conditionDecision.record ? conditionRequest.record.id : undefined,
    "状态": verificationState,
    "申请人": conditionRequest.record.requested_by_id,
    "审批人": conditionDecision.record?.decided_by_id,
    "决定时间": conditionDecision.record?.created_at,
    "绑定核验 SHA-256": conditionRequest.record.verification_content_sha256,
    "核验版本": latest.version, "审批有效期": conditionRequest.record.expires_at,
  }));
  if (!conditionDecision.record) {
    if (conditionRequest.availability !== "current" || conditions.availability === "expired" || conditions.availability === "stale") {
      renewConditions("核验审批请求已不可用，需要新核验版本。");
      return;
    }
    if (writable && conditionRequest.availability === "current"
        && conditionRequest.record.incident_version === incidentVersion) {
      for (const action of ["approve", "reject"]) command(
        action === "approve" ? "批准核验" : "拒绝核验", "decide_approval", conditionApprovalPath + "/decision", {
          ...expected, action, request_id: conditionRequest.record.id,
          request_content_sha256: conditionRequest.record.content_sha256,
          acknowledge_verification: action === "approve",
        }, action === "approve" ? "confirm" : undefined,
      );
    }
    return;
  }
  if (conditionDecision.record.outcome !== "approved") {
    renewConditions("核验未获批准；重新核验后必须申请新的审批。");
    return;
  }
  const releasePath = versionPath + "/release-execution-request";
  const release = await get<RecordView<PreparedReleaseRecord>>(releasePath);
  if (!release.record) {
    if (conditionDecision.availability !== "current") {
      renewConditions("核验批准已失效，需要重新核验并审批。");
      return;
    }
    if (writable && conditionDecision.record.incident_version === incidentVersion) panel.commands.push({
      label: "准备演练回滚", section: "disposition", permission: "execute_action", path: releasePath, input: "confirm",
      preparesRelease: true,
      body: {
        ...expected, approval_decision_id: conditionDecision.record.id,
        approval_content_sha256: conditionDecision.record.content_sha256,
      },
    });
    return;
  }
  fact("回滚准备", approvalAvailability(release.availability, release.record, incidentVersion));
  basis.push(releaseBasis(release.record));
  const executionPath = releasePath + "/execution-job";
  const execution = await get<ExecutionReadback>(executionPath);
  panel.execution = execution;
  if (!execution.record) {
    if (release.availability !== "current") {
      renewConditions("回滚准备已失效，需要重新核验并审批；旧准备不能派发。");
      return;
    }
    if (writable && release.availability === "current" && release.record.incident_version === incidentVersion) {
      panel.commands.push(dispatchCommand(releasePath, release.record));
    }
  } else if (execution.result) {
    const recovery = await get<RecoveryReadback>(executionPath + "/recovery-verification");
    // 采样完成后仍需等父运行收尾，之后才可读取事故收敛决定。
    panel.pending ||= !recovery.result || writable;
    panel.recovery = recovery;
  } else {
    panel.pending ||= execution.record.status === "queued" || execution.record.status === "running";
  }
}
