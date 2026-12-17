<script setup lang="ts">
import { computed } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import type { TaskEvidenceReference } from "../types/workroom";
import IncidentQuestions from "./IncidentQuestions.vue";
import StartInvestigationPanel from "./StartInvestigationPanel.vue";
import EvidenceExplorer from "./EvidenceExplorer.vue";
import { statusLabels } from "../incident-labels";
import IncidentTimeline from "./IncidentTimeline.vue";
import IncidentClosurePanel from "./IncidentClosurePanel.vue";
import IncidentLifecycle from "./IncidentLifecycle.vue";
import IncidentReportPanel from "./IncidentReportPanel.vue";
import InvestigationAttemptHistory from "./InvestigationAttemptHistory.vue";
import DeploymentProvenance from "./DeploymentProvenance.vue";
import ReportActionItemsPanel from "./ReportActionItemsPanel.vue";
import TrustedCollaborationPanel from "./TrustedCollaborationPanel.vue";
import { operatorIdentity } from "../services/operator-session";
import type { EvidenceBoardSnapshot } from "../types/evidence-board";
import type {
  CloseIncidentAuditInput,
  Incident,
  IncidentEvent,
  StreamStatus,
} from "../types/incidents";
import type { InvestigationAttempt } from "../types/investigation-attempts";
import type { IncidentReport } from "../types/reports";
import type {
  CreateReportActionItemInput,
  ReportActionItem,
} from "../types/report-action-items";
import type { IncidentWorkroomSnapshot } from "../types/workroom";

const props = defineProps<{
  incident: Incident | null;
  events: IncidentEvent[];
  loading: boolean;
  error: string | null;
  streamStatus: StreamStatus;
  streamError: string | null;
  workroom: IncidentWorkroomSnapshot | null;
  workroomLoading: boolean;
  workroomError: string | null;
  investigationAttempts: InvestigationAttempt[];
  attemptsLoading: boolean;
  attemptsError: string | null;
  evidenceBoard: EvidenceBoardSnapshot | null;
  evidenceBoardLoading: boolean;
  evidenceBoardError: string | null;
  starting: boolean;
  startError: string | null;
  startNotice: string | null;
  closeLoading: boolean;
  closeError: string | null;
  closeMessage: string | null;
  incidentReport: IncidentReport | null;
  reportLoading: boolean;
  reportError: string | null;
  reportMessage: string | null;
  reportActionItems: ReportActionItem[];
  reportActionItemTotal: number;
  reportActionItemsLoading: boolean;
  reportActionItemMutationLoading: boolean;
  reportActionItemsError: string | null;
  reportActionItemsMessage: string | null;
}>();

const emit = defineEmits<{
  refreshWorkroom: [];
  startInvestigation: [reason: string];
  closeIncident: [input: CloseIncidentAuditInput];
  generateReport: [actorId: string | undefined];
  refreshReport: [];
  refreshReportActionItems: [];
  createReportActionItem: [input: CreateReportActionItemInput];
  completeReportActionItem: [itemId: string, actorId: string | undefined, completionNote: string];
}>();

const panes = [
  { id: "overview", label: "调查概览" },
  { id: "collaboration", label: "Agent 协作" },
  { id: "evidence", label: "证据" },
  { id: "questions", label: "事故问答" },
  { id: "disposition", label: "处置与验证" },
  { id: "timeline", label: "事件" },
  { id: "report", label: "关闭与复盘" },
] as const;

const route = useRoute();
const router = useRouter();
const pane = computed(() =>
  panes.find(item => item.id === route.query.tab)?.id ??
  (route.hash === "#collaboration" || route.hash === "#evidence" ||
    route.hash === "#report" || route.hash === "#timeline" ? route.hash.slice(1) : "overview"),
);

const evidenceReference = computed<(TaskEvidenceReference & { run: string }) | undefined>(() => {
  const { run, round, role, evidence } = route.query;
  if (pane.value !== "collaboration" || typeof run !== "string" ||
      (role !== "log" && role !== "metric" && role !== "change") ||
      typeof round !== "string" || !/^[1-9]\d*$/.test(round) ||
      typeof evidence !== "string" || !evidence) return undefined;
  return { run, round: Number(round), role, evidenceId: evidence };
});

function locateEvidence(run: string, reference: TaskEvidenceReference): void {
  void router.push({ query: {
    tab: "collaboration", run, round: String(reference.round),
    role: reference.role, evidence: reference.evidenceId,
  }, hash: "" });
}

function clearEvidenceReference(): void {
  if (evidenceReference.value) void router.replace({ query: { tab: "collaboration" }, hash: "" });
}

const evidenceMessage = computed(() => {
  if (props.workroomError) return props.workroomError;
  if (props.evidenceBoardError) return props.evidenceBoardError;
  if (props.workroomLoading || props.evidenceBoardLoading) return "正在读取调查证据…";
  if (!props.workroom) return "尚未读取调查快照。";
  if (!props.workroom.investigation) return "当前事故尚无调查。";
  return "当前调查暂无可读取的证据板。";
});

function forwardReportActionItemCompletion(
  itemId: string,
  actorId: string | undefined,
  completionNote: string,
): void {
  emit("completeReportActionItem", itemId, actorId, completionNote);
}

function formatDateTime(value: string | null): string {
  if (value === null) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(new Date(value));
}
</script>

<template>
  <main class="incident-detail-panel">
    <div v-if="loading" class="detail-placeholder" aria-live="polite">正在读取事故详情…</div>
    <div v-else-if="error" class="detail-placeholder error" role="alert">{{ error }}</div>
    <div v-else-if="incident === null" class="detail-placeholder">
      <svg class="radar" viewBox="0 0 300 180" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id="beam"><stop stop-color="#42e1cd" stop-opacity="0"/><stop offset="1" stop-color="#42e1cd" stop-opacity=".48"/></linearGradient>
        </defs>
        <g stroke="currentColor">
          <circle v-for="r in [22,42,62,82]" :key="r" cx="150" cy="90" :r="r" />
          <path d="M20 90H280M150 0V180M92 32l116 116M92 148 208 32" stroke-dasharray="3 5"/>
        </g>
        <path d="M150 90V8A82 82 0 0 1 224 55Z" fill="url(#beam)"/>
        <path d="M150 90 224 55" stroke="#59efdb" stroke-width="2"/>
        <g fill="#59efdb"><circle cx="150" cy="90" r="4"/><circle cx="184" cy="64" r="3"/><circle cx="105" cy="111" r="3"/></g>
      </svg>
      <h2>事故作战室</h2>
      <p>{{ operatorIdentity ? "选择事故，查看调查证据与处置进度。" : "可在顶部验证操作者身份，读取授权范围内的事故。" }}</p>
    </div>
    <template v-else>
      <header class="incident-hero">
        <div>
          <div class="hero-topline">
            <span class="reference">{{ incident.reference }}</span>
            <span class="severity" :class="`severity-${incident.severity}`">
              {{ incident.severity.toUpperCase() }}
            </span>
          </div>
          <h1>{{ incident.title }}</h1>
          <p>{{ incident.service_name }} · {{ incident.fingerprint }}</p>
        </div>
        <span class="hero-status" :class="`status-${incident.status}`">
          {{ statusLabels[incident.status] }}
        </span>
      </header>

      <section class="facts-grid" aria-label="事故关键事实">
        <div>
          <span>当前版本</span>
          <strong>v{{ incident.version }}</strong>
        </div>
        <div>
          <span>首次发生</span>
          <strong>{{ formatDateTime(incident.started_at) }}</strong>
        </div>
        <div>
          <span>确认恢复</span>
          <strong>{{ formatDateTime(incident.resolved_at) }}</strong>
        </div>
        <div>
          <span>正式关闭</span>
          <strong>{{ formatDateTime(incident.closed_at) }}</strong>
        </div>
      </section>

      <StartInvestigationPanel v-if="incident.status === 'open' || startNotice || startError"
        :key="incident.id + ':' + (operatorIdentity?.credential_id ?? '')"
        :incident="incident" :loading="starting" :error="startError" :notice="startNotice"
        @start="emit('startInvestigation', $event)" />

      <nav class="jumps" aria-label="事故详情导航">
        <RouterLink v-for="item in panes" :key="item.id" :to="{ query: { tab: item.id }, hash: '' }"
          custom v-slot="{ href, navigate }">
          <a :href="href" :aria-current="pane === item.id ? 'page' : undefined" @click="navigate">
            {{ item.label }}<span v-if="item.id === 'timeline' && events.length"> · {{ events.length }}</span>
          </a>
        </RouterLink>
      </nav>

      <section v-if="!operatorIdentity && (pane === 'collaboration' || pane === 'disposition')" class="raw-record">
        <p>验证操作者身份后可查看现场协作、审批依据与恢复采样。</p>
      </section>

      <RouterLink v-if="operatorIdentity && pane === 'collaboration'" :to="{ query: { tab: 'disposition' } }">
        查看审批、执行与恢复验证
      </RouterLink>

      <TrustedCollaborationPanel id="collaboration"
        v-if="operatorIdentity"
        v-show="pane === 'collaboration' || pane === 'disposition'"
        :key="incident.id + ':' + operatorIdentity.credential_id"
        :incident-id="incident.id"
        :version="incident.version"
        :cursor="events.at(-1)?.cursor ?? 0"
        :disposition="pane === 'disposition'"
        :evidence-reference="evidenceReference"
        @locate-evidence="locateEvidence"
        @clear-evidence-reference="clearEvidenceReference"
      />

      <template v-if="pane === 'questions'">
        <IncidentQuestions v-if="operatorIdentity && workroom?.investigation?.data_source_mode === 'live'"
          :key="workroom.investigation.id + ':' + operatorIdentity.credential_id"
          :incident-id="incident.id" :run-id="workroom.investigation.id"
          @locate-evidence="locateEvidence" />
        <p v-else class="raw-record" role="status">
          {{ !operatorIdentity ? "验证操作者身份后可查看事故问答。"
            : workroomLoading ? "正在读取调查状态…" : workroomError ?? "当前事故暂无支持问答的现场调查。" }}
        </p>
      </template>

      <div v-show="pane === 'overview'">
        <IncidentLifecycle id="investigation"
          :snapshot="workroom"
          :loading="workroomLoading"
          :error="workroomError"
          @refresh="emit('refreshWorkroom')"
        />

        <details v-if="workroom" class="raw-record">
          <summary>查看完整调查与处置快照</summary>
          <pre>{{ JSON.stringify(workroom, null, 2) }}</pre>
        </details>
      </div>
      <section v-show="pane === 'evidence'" id="evidence" aria-label="事故证据">
        <EvidenceExplorer v-if="evidenceBoard && !evidenceBoardLoading && !evidenceBoardError"
          :key="evidenceBoard.investigation_run_id" :board="evidenceBoard" />
        <div v-else class="raw-record">
          <p v-if="workroomError || evidenceBoardError" class="inline-error" role="alert">{{ evidenceMessage }}</p>
          <p v-else role="status">{{ evidenceMessage }}</p>
          <button v-if="workroomError || evidenceBoardError" type="button" @click="emit('refreshWorkroom')">重新读取</button>
        </div>
        <DeploymentProvenance
          v-if="workroom?.investigation && evidenceBoard && !evidenceBoardError"
          :board="evidenceBoard"
          :loading="evidenceBoardLoading"
          :error="evidenceBoardError"
        />

        <InvestigationAttemptHistory
          v-if="workroom?.investigation"
          :attempts="investigationAttempts"
          :loading="attemptsLoading"
          :error="attemptsError"
        />
      </section>

      <section v-show="pane === 'report'" id="report" aria-label="事故关闭与复盘">
        <p v-if="incident.status !== 'closed' && incident.status !== 'resolved'" class="raw-record">
          当前事故尚未达到关闭阶段。
        </p>
        <IncidentClosurePanel
          :incident="incident"
          :loading="closeLoading"
          :error="closeError"
          :message="closeMessage"
          @close="emit('closeIncident', $event)"
        />

        <IncidentReportPanel
          :incident="incident"
          :report="incidentReport"
          :loading="reportLoading"
          :error="reportError"
          :message="reportMessage"
          @generate="emit('generateReport', $event)"
          @refresh="emit('refreshReport')"
        />

        <ReportActionItemsPanel
          v-if="incidentReport"
          :key="incidentReport.id"
          :report-id="incidentReport.id"
          :items="reportActionItems"
          :total="reportActionItemTotal"
          :loading="reportActionItemsLoading"
          :mutation-loading="reportActionItemMutationLoading"
          :error="reportActionItemsError"
          :message="reportActionItemsMessage"
          @refresh="emit('refreshReportActionItems')"
          @create="emit('createReportActionItem', $event)"
          @complete="forwardReportActionItemCompletion"
        />

      </section>

      <IncidentTimeline id="timeline" v-show="pane === 'timeline'"
        :events="events"
        :stream-status="streamStatus"
        :stream-error="streamError"
      />
    </template>
  </main>
</template>
