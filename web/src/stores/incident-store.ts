import { defineStore } from "pinia";
import { computed, ref } from "vue";

import {
  ApiRequestError,
  closeIncident,
  createIncidentReport,
  getEvidenceBoard,
  getIncident,
  getIncidentReport,
  getIncidentWorkroom,
  listIncidents,
  listInvestigationAttempts,
  startInvestigation,
} from "../services/api";
import {
  connectIncidentEvents,
  type IncidentStreamConnection,
} from "../services/incident-stream";
import { operatorFormActor, operatorFormMode, operatorIdentity } from "../services/operator-session";
import type { EvidenceBoardSnapshot } from "../types/evidence-board";
import type {
  CloseIncidentAuditInput,
  Incident,
  IncidentEvent,
  IncidentStatus,
  StreamStatus,
} from "../types/incidents";
import type { InvestigationAttempt } from "../types/investigation-attempts";
import type { IncidentReport } from "../types/reports";
import type { IncidentWorkroomSnapshot } from "../types/workroom";

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "发生未知错误";
}

function preferNewerSnapshot(current: Incident | undefined, incoming: Incident): Incident {
  if (current === undefined) {
    return incoming;
  }
  if (current.version > incoming.version) {
    return current;
  }
  if (current.version === incoming.version && current.updated_at > incoming.updated_at) {
    return current;
  }
  return incoming;
}

function applyEventSnapshot(incident: Incident, event: IncidentEvent): Incident {
  if (event.incident_version < incident.version) {
    return incident;
  }
  const nextStatus: IncidentStatus = event.to_status;
  return {
    ...incident,
    status: nextStatus,
    version: event.incident_version,
    updated_at: event.occurred_at,
    resolved_at:
      nextStatus === "resolved"
        ? event.occurred_at
        : nextStatus === "investigating"
          ? null
          : incident.resolved_at,
    closed_at: nextStatus === "closed" ? event.occurred_at : incident.closed_at,
  };
}

export const useIncidentStore = defineStore("incidents", () => {
  const incidents = ref<Incident[]>([]);
  const selectedIncident = ref<Incident | null>(null);
  const events = ref<IncidentEvent[]>([]);
  const listLoading = ref(false);
  const detailLoading = ref(false);
  const listError = ref<string | null>(null);
  const detailError = ref<string | null>(null);
  const streamStatus = ref<StreamStatus>("idle");
  const streamError = ref<string | null>(null);
  const workroom = ref<IncidentWorkroomSnapshot | null>(null);
  const workroomLoading = ref(false);
  const workroomError = ref<string | null>(null);
  const investigationAttempts = ref<InvestigationAttempt[]>([]);
  const attemptsLoading = ref(false);
  const attemptsError = ref<string | null>(null);
  const evidenceBoard = ref<EvidenceBoardSnapshot | null>(null);
  const evidenceBoardLoading = ref(false);
  const evidenceBoardError = ref<string | null>(null);
  const starting = ref(false);
  const startError = ref<string | null>(null);
  const startNotice = ref<string | null>(null);
  const closeLoading = ref(false);
  const closeError = ref<string | null>(null);
  const closeMessage = ref<string | null>(null);
  const incidentReport = ref<IncidentReport | null>(null);
  const reportLoading = ref(false);
  const reportError = ref<string | null>(null);
  const reportMessage = ref<string | null>(null);
  let streamConnection: IncidentStreamConnection | null = null;
  let selectionGeneration = 0;
  let workroomRequestGeneration = 0;
  let reportRequestGeneration = 0;

  const selectedIncidentId = computed(() => selectedIncident.value?.id ?? null);

  async function refreshEvidenceBoard(
    incidentId: string,
    runId: string,
    selection: number,
    requestGeneration: number,
  ): Promise<void> {
    evidenceBoardLoading.value = true;
    evidenceBoardError.value = null;
    try {
      const response = await getEvidenceBoard(runId);
      if (response.investigation_run_id !== runId) {
        throw new Error("Evidence Board 响应与当前运行不一致");
      }
      if (
        selection !== selectionGeneration ||
        requestGeneration !== workroomRequestGeneration ||
        selectedIncident.value?.id !== incidentId ||
        workroom.value?.investigation?.id !== runId
      ) {
        return;
      }
      evidenceBoard.value = response;
    } catch (error) {
      if (
        selection === selectionGeneration &&
        requestGeneration === workroomRequestGeneration &&
        selectedIncident.value?.id === incidentId &&
        workroom.value?.investigation?.id === runId
      ) {
        evidenceBoardError.value = errorMessage(error);
      }
    } finally {
      if (
        selection === selectionGeneration &&
        requestGeneration === workroomRequestGeneration &&
        selectedIncident.value?.id === incidentId
      ) {
        evidenceBoardLoading.value = false;
      }
    }
  }

  async function refreshAttempts(
    incidentId: string,
    runId: string,
    selection: number,
    requestGeneration: number,
  ): Promise<void> {
    attemptsLoading.value = true;
    attemptsError.value = null;
    try {
      const response = await listInvestigationAttempts(runId);
      if (response.investigation_run_id !== runId) {
        throw new Error("调查尝试响应与当前运行不一致");
      }
      if (
        selection !== selectionGeneration ||
        requestGeneration !== workroomRequestGeneration ||
        selectedIncident.value?.id !== incidentId ||
        workroom.value?.investigation?.id !== runId
      ) {
        return;
      }
      investigationAttempts.value = response.items;
    } catch (error) {
      if (
        selection === selectionGeneration &&
        requestGeneration === workroomRequestGeneration &&
        selectedIncident.value?.id === incidentId &&
        workroom.value?.investigation?.id === runId
      ) {
        attemptsError.value = errorMessage(error);
      }
    } finally {
      if (
        selection === selectionGeneration &&
        requestGeneration === workroomRequestGeneration &&
        selectedIncident.value?.id === incidentId
      ) {
        attemptsLoading.value = false;
      }
    }
  }

  const nextBefore = ref<number | null>(null);
  let listGeneration = 0;

  function clearList(): void {
    listGeneration++;
    incidents.value = [];
    nextBefore.value = null;
    listError.value = null;
    listLoading.value = false;
  }

  async function loadIncidents(append = false): Promise<void> {
    if (append && (listLoading.value || nextBefore.value === null)) return;
    const generation = ++listGeneration;
    listLoading.value = true;
    listError.value = null;
    try {
      const page = await listIncidents(undefined, append ? nextBefore.value ?? undefined : undefined);
      if (generation !== listGeneration) return;
      // 请求期间事件流可能已推进事故版本。
      const current = new Map(incidents.value.map(item => [item.id, item]));
      const merged = append ? current : new Map<string, Incident>();
      for (const item of page.items) {
        merged.set(item.id, preferNewerSnapshot(current.get(item.id), item));
      }
      incidents.value = [...merged.values()];
      nextBefore.value = page.next_before_display_number;
    } catch (error) {
      if (generation === listGeneration) listError.value = errorMessage(error);
    } finally {
      if (generation === listGeneration) listLoading.value = false;
    }
  }

  async function refreshWorkroom(incidentId: string, selection: number): Promise<void> {
    const requestGeneration = ++workroomRequestGeneration;
    workroomLoading.value = true;
    workroomError.value = null;
    try {
      const snapshot = await getIncidentWorkroom(incidentId);
      if (
        selection !== selectionGeneration ||
        requestGeneration !== workroomRequestGeneration ||
        selectedIncident.value?.id !== incidentId
      ) {
        return;
      }
      if (snapshot.incident_version < selectedIncident.value.version) {
        return;
      }
      const previousRunId = workroom.value?.investigation?.id ?? null;
      const currentRunId = snapshot.investigation?.id ?? null;
      workroom.value = snapshot;
      if (currentRunId === null) {
        investigationAttempts.value = [];
        attemptsLoading.value = false;
        attemptsError.value = null;
        evidenceBoard.value = null;
        evidenceBoardLoading.value = false;
        evidenceBoardError.value = null;
      } else {
        if (currentRunId !== previousRunId) {
          investigationAttempts.value = [];
          evidenceBoard.value = null;
        }
        await Promise.all([
          refreshAttempts(incidentId, currentRunId, selection, requestGeneration),
          refreshEvidenceBoard(incidentId, currentRunId, selection, requestGeneration),
        ]);
      }
    } catch (error) {
      if (selection === selectionGeneration && requestGeneration === workroomRequestGeneration) {
        workroomError.value = errorMessage(error);
      }
    } finally {
      if (selection === selectionGeneration && requestGeneration === workroomRequestGeneration) {
        workroomLoading.value = false;
      }
    }
  }

  async function refreshSelectedWorkroom(): Promise<void> {
    const incidentId = selectedIncident.value?.id;
    if (incidentId !== undefined) {
      await refreshWorkroom(incidentId, selectionGeneration);
    }
  }

  async function refreshReport(incidentId: string, selection: number): Promise<void> {
    const requestGeneration = ++reportRequestGeneration;
    reportLoading.value = true;
    reportError.value = null;
    try {
      const report = await getIncidentReport(incidentId);
      if (
        selection !== selectionGeneration ||
        requestGeneration !== reportRequestGeneration ||
        selectedIncident.value?.id !== incidentId
      ) {
        return;
      }
      if (report.incident_id !== incidentId) {
        throw new Error("复盘报告响应与当前 Incident 不一致");
      }
      incidentReport.value = report;
    } catch (error) {
      if (
        selection !== selectionGeneration ||
        requestGeneration !== reportRequestGeneration ||
        selectedIncident.value?.id !== incidentId
      ) {
        return;
      }
      if (error instanceof ApiRequestError && error.errorCode === "incident_report_not_found") {
        incidentReport.value = null;
        reportError.value = null;
      } else {
        incidentReport.value = null;
        reportError.value = errorMessage(error);
      }
    } finally {
      if (selection === selectionGeneration && requestGeneration === reportRequestGeneration) {
        reportLoading.value = false;
      }
    }
  }

  async function refreshSelectedReport(): Promise<void> {
    const incident = selectedIncident.value;
    if (incident?.status === "closed") {
      reportMessage.value = null;
      await refreshReport(incident.id, selectionGeneration);
    }
  }

  function receiveEvent(event: IncidentEvent): void {
    if (event.incident_id !== selectedIncident.value?.id) {
      return;
    }
    const previousVersion = selectedIncident.value.version;
    const isNewEvent = !events.value.some((item) => item.cursor === event.cursor);
    if (isNewEvent) {
      events.value = [...events.value, event].sort((left, right) => left.cursor - right.cursor);
    }
    selectedIncident.value = applyEventSnapshot(selectedIncident.value, event);
    incidents.value = incidents.value.map((incident) =>
      incident.id === event.incident_id ? applyEventSnapshot(incident, event) : incident,
    );
    if (
      isNewEvent &&
      event.event_type === "incident.status_changed" &&
      event.incident_version >= previousVersion
    ) {
      void refreshWorkroom(event.incident_id, selectionGeneration);
      if (event.to_status === "closed") {
        void refreshReport(event.incident_id, selectionGeneration);
      }
    }
  }

  async function selectIncident(incidentId: string): Promise<void> {
    const generation = ++selectionGeneration;
    streamConnection?.close();
    streamConnection = null;
    events.value = [];
    detailError.value = null;
    streamError.value = null;
    workroom.value = null;
    workroomError.value = null;
    investigationAttempts.value = [];
    attemptsLoading.value = false;
    attemptsError.value = null;
    evidenceBoard.value = null;
    evidenceBoardLoading.value = false;
    evidenceBoardError.value = null;
    starting.value = false;
    startError.value = null;
    startNotice.value = null;
    closeLoading.value = false;
    closeError.value = null;
    closeMessage.value = null;
    incidentReport.value = null;
    reportLoading.value = false;
    reportError.value = null;
    reportMessage.value = null;
    workroomRequestGeneration += 1;
    reportRequestGeneration += 1;
    streamStatus.value = "connecting";
    detailLoading.value = true;
    try {
      const incident = await getIncident(incidentId);
      if (generation !== selectionGeneration) {
        return;
      }
      selectedIncident.value = incident;
      streamConnection = connectIncidentEvents(incidentId, {
        onEvent: receiveEvent,
        onStatus: (status) => {
          if (generation === selectionGeneration) {
            streamStatus.value = status;
          }
        },
        onMalformedEvent: (message) => {
          if (generation === selectionGeneration) {
            streamError.value = message;
          }
        },
      });
      await Promise.all([
        refreshWorkroom(incidentId, generation),
        incident.status === "closed" ? refreshReport(incidentId, generation) : Promise.resolve(),
      ]);
    } catch (error) {
      if (generation === selectionGeneration) {
        selectedIncident.value = null;
        detailError.value = errorMessage(error);
        streamStatus.value = "closed";
      }
    } finally {
      if (generation === selectionGeneration) {
        detailLoading.value = false;
      }
    }
  }

  async function startSelected(reason: string): Promise<void> {
    const incident = selectedIncident.value;
    const principal = operatorIdentity.value;
    if (starting.value || incident?.status !== "open" || incident.service_name !== "order-service" ||
        !principal?.permissions.includes("manage_incident") || !reason.trim()) return;

    const selection = selectionGeneration;
    const current = () => selection === selectionGeneration && principal === operatorIdentity.value;
    starting.value = true;
    startError.value = null;

    function applySnapshot(snapshot: Incident): void {
      selectedIncident.value = preferNewerSnapshot(selectedIncident.value ?? undefined, snapshot);
      incidents.value = incidents.value.map((item) =>
        item.id === snapshot.id ? preferNewerSnapshot(item, snapshot) : item,
      );
    }

    try {
      const result = await startInvestigation(incident.id, incident.version, reason.trim());
      if (!current()) return;
      applySnapshot(result.incident);
      startNotice.value = "调查已启动，可在协作处置中查看进度。";
    } catch (error) {
      if (!current()) return;
      startError.value = errorMessage(error);
      try {
        // 响应可能丢失或已被另一位工程师启动。先读权威状态，再决定是否还能提交。
        const latest = await getIncident(incident.id);
        if (!current()) return;
        applySnapshot(latest);
      } catch {
        // 保留原始错误，提交时的版本仍由服务端校验。
      }
    } finally {
      if (current()) {
        starting.value = false;
        await refreshWorkroom(incident.id, selection);
      }
    }
  }

  async function closeSelected(input: CloseIncidentAuditInput): Promise<boolean> {
    const incident = selectedIncident.value;
    if (incident === null || closeLoading.value) return false;
    if (incident.status !== "resolved") {
      closeError.value = "只有已经确认恢复的 Incident 可以关闭。";
      return false;
    }
    const actor = operatorFormActor("manage_incident", input.actor_id);
    if (actor === null) {
      closeError.value = operatorFormMode("manage_incident") === "readonly"
        ? "当前操作者没有事故管理权限。"
        : "请填写关闭操作者。";
      return false;
    }
    const selection = selectionGeneration;
    closeLoading.value = true;
    closeError.value = null;
    closeMessage.value = null;
    try {
      const closed = await closeIncident(incident.id, {
        expected_version: incident.version,
        ...actor,
        reason: input.reason.trim(),
      });
      if (selection !== selectionGeneration || selectedIncident.value?.id !== incident.id) {
        return false;
      }
      selectedIncident.value = preferNewerSnapshot(selectedIncident.value, closed);
      incidents.value = incidents.value.map((item) =>
        item.id === closed.id ? preferNewerSnapshot(item, closed) : item,
      );
      closeMessage.value = "Incident 已正式关闭，历史审计记录保持只读。";
      incidentReport.value = null;
      reportError.value = null;
      reportMessage.value = null;
      await refreshWorkroom(incident.id, selection);
      return true;
    } catch (error) {
      if (selection !== selectionGeneration || selectedIncident.value?.id !== incident.id) {
        return false;
      }
      closeError.value = errorMessage(error);
      try {
        const latest = await getIncident(incident.id);
        if (selection === selectionGeneration && selectedIncident.value?.id === incident.id) {
          selectedIncident.value = preferNewerSnapshot(selectedIncident.value, latest);
          incidents.value = incidents.value.map((item) =>
            item.id === latest.id ? preferNewerSnapshot(item, latest) : item,
          );
        }
      } catch {
        // 保留原始关闭错误；读取最新状态失败不能掩盖第一次失败。
      }
      return false;
    } finally {
      if (selection === selectionGeneration) closeLoading.value = false;
    }
  }

  async function generateSelectedReport(actorId?: string): Promise<boolean> {
    const incident = selectedIncident.value;
    if (incident === null || reportLoading.value) return false;
    if (incident.status !== "closed") {
      reportError.value = "只有已经关闭的 Incident 可以生成最终复盘报告。";
      return false;
    }
    const actor = operatorFormActor("manage_report", actorId);
    if (actor === null) {
      reportError.value = operatorFormMode("manage_report") === "readonly"
        ? "当前操作者没有报告管理权限。"
        : "请填写报告生成操作者。";
      return false;
    }

    const selection = selectionGeneration;
    const requestGeneration = ++reportRequestGeneration;
    reportLoading.value = true;
    reportError.value = null;
    reportMessage.value = null;
    try {
      const result = await createIncidentReport(incident.id, {
        expected_incident_version: incident.version,
        ...actor,
      });
      if (result.report.incident_id !== incident.id) {
        throw new Error("复盘报告响应与当前 Incident 不一致");
      }
      if (
        selection !== selectionGeneration ||
        requestGeneration !== reportRequestGeneration ||
        selectedIncident.value?.id !== incident.id
      ) {
        return false;
      }
      incidentReport.value = result.report;
      reportMessage.value = result.created
        ? "事故复盘报告已冻结，后续读取将返回同一份审计快照。"
        : "已读取此前冻结的事故复盘报告。";
      return true;
    } catch (error) {
      if (
        selection === selectionGeneration &&
        requestGeneration === reportRequestGeneration &&
        selectedIncident.value?.id === incident.id
      ) {
        reportError.value = errorMessage(error);
      }
      return false;
    } finally {
      if (selection === selectionGeneration && requestGeneration === reportRequestGeneration) {
        reportLoading.value = false;
      }
    }
  }

  function clearSelection(): void {
    selectionGeneration += 1;
    streamConnection?.close();
    streamConnection = null;
    selectedIncident.value = null;
    events.value = [];
    detailError.value = null;
    streamError.value = null;
    workroomRequestGeneration += 1;
    workroom.value = null;
    workroomLoading.value = false;
    workroomError.value = null;
    investigationAttempts.value = [];
    attemptsLoading.value = false;
    attemptsError.value = null;
    evidenceBoard.value = null;
    evidenceBoardLoading.value = false;
    evidenceBoardError.value = null;
    starting.value = false;
    startError.value = null;
    startNotice.value = null;
    closeLoading.value = false;
    closeError.value = null;
    closeMessage.value = null;
    reportRequestGeneration += 1;
    incidentReport.value = null;
    reportLoading.value = false;
    reportError.value = null;
    reportMessage.value = null;
    streamStatus.value = "idle";
  }

  return {
    incidents,
    selectedIncident,
    selectedIncidentId,
    events,
    listLoading,
    detailLoading,
    listError,
    detailError,
    streamStatus,
    streamError,
    workroom,
    workroomLoading,
    workroomError,
    investigationAttempts,
    attemptsLoading,
    attemptsError,
    evidenceBoard,
    evidenceBoardLoading,
    evidenceBoardError,
    starting,
    startError,
    startNotice,
    startSelected,
    closeLoading,
    closeError,
    closeMessage,
    incidentReport,
    reportLoading,
    reportError,
    reportMessage,
    loadIncidents,
    nextBefore,
    clearList,
    selectIncident,
    refreshSelectedWorkroom,
    refreshSelectedReport,
    closeSelected,
    generateSelectedReport,
    clearSelection,
  };
});
