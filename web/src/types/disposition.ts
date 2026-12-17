import type { IncidentStatus } from "./incidents";

interface Attempt {
  id: string;
  number: number;
  status: "running" | "succeeded" | "failed" | "lease_expired";
  started_at: string;
  finished_at: string | null;
}

export interface ExecutionReadback {
  record: {
    id: string;
    operation_id: string;
    request_id: string;
    status: "queued" | "running" | "succeeded" | "failed" | "unknown";
    phase: "prepared" | "dispatched";
    dispatched_at: string | null;
    last_error_code: string | null;
  } | null;
  attempts: (Attempt & { error_code: string | null })[];
  result: {
    outcome: "applied_current" | "applied_superseded" | "not_applied" | "unknown" | "blocked";
    reason_code: string;
    created_at: string;
    observation: {
      observed_at: string;
      view: {
        receipt: {
          status: "recorded" | "not_found";
          effect_current: boolean;
          command: { id: string; version: string; revision: number } | null;
          current: { version: string; revision: number };
        };
      };
    } | null;
  } | null;
}

export interface RecoverySample {
  attempt_id: string;
  sequence: number;
  created_at: string;
  error_code: string | null;
  observation: {
    source: "local-order-probe-v1" | "local-order-probe-v2";
    http_status: number;
    order_id: string | null;
    requested_at: string;
    observed_at: string;
    value: 0 | 1;
  } | null;
}

export interface RecoveryReadback {
  record: {
    id: string;
    status: "queued" | "running" | "completed";
    window_start: string;
    window_end: string;
  } | null;
  attempts: Attempt[];
  samples: RecoverySample[];
  result: {
    outcome: "recovered" | "not_recovered" | "source_failed" | "execution_unknown" | "not_executed";
    attempt_id: string | null;
    reason_code: string;
    created_at: string;
  } | null;
}

export interface ConvergenceReadback {
  content_sha256: string;
  outcome: "recovered" | "observed_failure" | "held_uncertain" | "held_stale" | "held_incident_changed" | "held_new_alert";
  before_status: IncidentStatus;
  before_version: number;
  after_status: IncidentStatus;
  after_version: number;
  reason_code: string;
  slot_released: boolean;
  created_at: string;
}
