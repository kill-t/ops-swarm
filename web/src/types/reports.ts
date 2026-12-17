import type {
  ActorType,
  IncidentEventType,
  IncidentSeverity,
  IncidentStatus,
  JsonObject,
} from "./incidents";
import type { IncidentWorkroomSnapshot } from "./workroom";

export interface IncidentReportIncident {
  id: string;
  display_number: number;
  reference: string;
  service_name: string;
  title: string;
  severity: IncidentSeverity;
  status: "closed";
  fingerprint: string;
  version: number;
  started_at: string;
  resolved_at: string;
  closed_at: string;
  duration_seconds: number;
}

export interface IncidentReportTimelineEntry {
  cursor: number;
  event_type: IncidentEventType;
  actor_type: ActorType;
  actor_id: string | null;
  from_status: IncidentStatus | null;
  to_status: IncidentStatus;
  reason: string;
  incident_version: number;
  payload: JsonObject;
  occurred_at: string;
}

interface ReportSnapshot {
  generated_at: string;
  generated_by_id: string;
  incident: IncidentReportIncident;
  workroom: IncidentWorkroomSnapshot;
  timeline: IncidentReportTimelineEntry[];
}

export interface ReportCandidateDisposition {
  hypothesis: {
    hypothesis: { statement: string; confidence: number; unresolved_questions: string[] };
  };
  review: { support_is_sufficient: boolean; rationale: string };
  evidence: { evidence_id: string; relation: "supports" | "refutes" | "context" }[];
  plan_summary: string;
  action_type: string;
  risk_level: string;
  approved_by_id: string;
  verification_version: number;
  operation_id: string;
  executed_at: string;
  samples: { sequence: number; observation: { http_status: number } | null }[];
}

export type IncidentReportContent = ReportSnapshot &
  (
    | { schema_version: "incident-report.v1" }
    | { schema_version: "incident-report.v2"; candidate_disposition: ReportCandidateDisposition }
  );

export interface IncidentReport {
  id: string;
  incident_id: string;
  incident_version: number;
  schema_version: IncidentReportContent["schema_version"];
  content_hash: string;
  content: IncidentReportContent;
  created_at: string;
}

export interface CreateIncidentReportInput {
  expected_incident_version: number;
  actor_id?: string;
}

export interface CreateIncidentReportResponse {
  created: boolean;
  report: IncidentReport;
}
