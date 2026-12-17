import { getIncident, requestJson } from "./api";
import { loadCollaboration } from "./collaboration";
import type { Incident } from "../types/incidents";

type IncidentLink = Pick<Incident, "id" | "display_number" | "title" | "service_name" | "severity">;

export interface ExperienceLink {
  incident: IncidentLink;
  entry_id: string;
  version: number;
  confirmed_at: string;
  status: "active" | "disabled" | "replaced";
}

export interface WorkbenchSnapshot {
  start: string;
  as_of: string;
  counts: {
    incidents_created: number;
    recovery_events: number;
    closure_events: number;
    reports_frozen: number;
  };
  candidates: IncidentLink[];
  next_before: number | null;
  reports: { incident: IncidentLink; report_id: string; frozen_at: string }[];
  experiences: ExperienceLink[];
}

export type WorkbenchTab = "overview" | "collaboration" | "disposition" | "report";

interface TaskDestination {
  tab: WorkbenchTab;
  actions: string[];
}

export interface TaskProjection {
  checked: number;
  failed: IncidentLink[];
  items: { incident: IncidentLink; destinations: TaskDestination[] }[];
}

export function sourceIncident(id: string, tab: WorkbenchTab) {
  return { name: "incidents", params: { incidentId: id }, query: { tab } };
}

export function incidentReference(incident: IncidentLink) {
  return "INC-" + String(incident.display_number).padStart(6, "0");
}

export function formatWorkbenchTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "UTC", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  }).format(new Date(value));
}

export function readWorkbench(days: number, before: number | null, signal: AbortSignal) {
  const query = new URLSearchParams({ days: String(days) });
  if (before !== null) query.set("before", String(before));
  return requestJson<WorkbenchSnapshot>(`/api/v1/workbench?${query}`, { signal });
}

async function currentDestinations(
  incidentId: string, permissions: readonly string[], signal: AbortSignal,
): Promise<TaskDestination[]> {
  const incident = await getIncident(incidentId, signal);
  signal.throwIfAborted();
  const manage = permissions.includes("manage_incident");
  if (incident.status === "open") {
    return manage && incident.service_name === "order-service"
      ? [{ tab: "overview", actions: ["启动调查"] }] : [];
  }
  if (incident.status === "resolved") {
    return manage ? [{ tab: "report", actions: ["关闭事故"] }] : [];
  }
  if (incident.status === "closed") return [];

  const panel = await loadCollaboration(incident.id, incident.version, signal, false);
  const destinations: Record<"collaboration" | "disposition", Set<string>> = {
    collaboration: new Set(),
    disposition: new Set(),
  };
  for (const command of panel?.commands ?? []) {
    if (permissions.includes(command.permission)) {
      destinations[command.section ?? "collaboration"].add(command.label);
    }
  }
  return (["collaboration", "disposition"] as const)
    .filter((tab) => destinations[tab].size > 0)
    .map((tab) => ({ tab, actions: [...destinations[tab]] }));
}

export async function readWorkbenchTasks(
  candidates: IncidentLink[], permissions: readonly string[], signal: AbortSignal,
): Promise<TaskProjection> {
  const result: TaskProjection = { checked: 0, items: [], failed: [] };
  // 逐组核对事故，避免积压页面请求并挤占作战室读取。
  for (let offset = 0; offset < candidates.length; offset += 2) {
    signal.throwIfAborted();
    const group = candidates.slice(offset, offset + 2);
    const reads = await Promise.allSettled(group.map(async (incident) => ({
      incident,
      destinations: await currentDestinations(incident.id, permissions, signal),
    })));
    signal.throwIfAborted();
    reads.forEach((read, index) => {
      if (read.status === "rejected") {
        result.failed.push(group[index]);
      } else {
        result.checked += 1;
        if (read.value.destinations.length > 0) result.items.push(read.value);
      }
    });
  }
  return result;
}

export async function readConfirmedExperience(link: ExperienceLink, signal: AbortSignal) {
  const entry = await requestJson<{
    id: string;
    version: number;
    content: {
      candidate_snapshot: { historical_summary: string };
      confirmation_notice: string;
    };
  }>(`/api/v1/experience-entries/${encodeURIComponent(link.entry_id)}`, { signal });
  if (entry.id !== link.entry_id || entry.version !== link.version) {
    throw new Error("已确认经验版本不一致，请重新读取工作台。");
  }
  return entry.content;
}
