<script setup lang="ts">
import ConsoleIcon from "../components/ConsoleIcon.vue";
import type { Incident } from "../types/incidents";
import { computed, ref, onMounted, onUnmounted, watch } from "vue";
import { useRoute, useRouter } from "vue-router";

import IncidentDetail from "../components/IncidentDetail.vue";
import IncidentList from "../components/IncidentList.vue";
import { useIncidentStore } from "../stores/incident-store";
import { useReportActionItemStore } from "../stores/report-action-item-store";
import { operatorIdentity } from "../services/operator-session";

const groups = [
  { label: "已加载事故", icon: "queue", match: () => true },
  { label: "处理中", icon: "pulse", match: (i: Incident) => !["resolved", "closed", "awaiting_approval"].includes(i.status) },
  { label: "待审批", icon: "clock", match: (i: Incident) => i.status === "awaiting_approval" },
  { label: "已恢复 / 关闭", icon: "check", match: (i: Incident) => ["resolved", "closed"].includes(i.status) },
] as const;
const group = ref(0);
const route = useRoute();
const router = useRouter();
const store = useIncidentStore();
const queues = computed(() => groups.map(item => store.incidents.filter(item.match)));
const followUpStore = useReportActionItemStore();

function routeIncidentId(): string | null {
  const value = route.params.incidentId;
  return typeof value === "string" && value.length > 0 ? value : null;
}

async function selectIncident(incidentId: string): Promise<void> {
  await router.push({ name: "incidents", params: { incidentId } });
}

async function loadIncidents(): Promise<void> {
  await store.loadIncidents();
  if (routeIncidentId() === null && store.incidents.length > 0) {
    await router.replace({
      name: "incidents",
      params: { incidentId: store.incidents[0]?.id },
    });
  }
}

onMounted(loadIncidents);
watch(operatorIdentity, () => {
  store.clearList();
  void loadIncidents();
});

watch(
  [() => route.params.incidentId, operatorIdentity],
  async () => {
    const incidentId = routeIncidentId();
    if (incidentId === null) {
      store.clearSelection();
      return;
    }
    await store.selectIncident(incidentId);
  },
  { immediate: true },
);

watch(
  () => store.incidentReport?.id ?? null,
  async (reportId) => {
    if (reportId === null) {
      followUpStore.clear();
      return;
    }
    await followUpStore.selectReport(reportId);
  },
  { immediate: true },
);

onUnmounted(() => {
  store.clearList();
  store.clearSelection();
  followUpStore.clear();
});
</script>

<template>
  <section class="overview" aria-label="按已加载事故筛选">
    <button v-for="(item, index) in groups" :key="item.icon" type="button"
      :aria-pressed="group === index" @click="group = index">
      <ConsoleIcon :name="item.icon" />
      <span>{{ item.label }}</span>
      <strong>{{ !store.incidents.length && (store.listLoading || store.listError) ? "—" : queues[index]?.length }}</strong>
    </button>
  </section>
  <div class="workroom-layout">
    <IncidentList
      :incidents="queues[group] ?? []"
      :filtered="group !== 0"
      :selected-incident-id="store.selectedIncidentId"
      :loading="store.listLoading"
      :error="store.listError"
      @select="selectIncident"
      :has-more="store.nextBefore !== null"
      @load-more="store.loadIncidents(true)"
      @refresh="loadIncidents"
    />
    <IncidentDetail
      :incident="store.selectedIncident"
      :events="store.events"
      :loading="store.detailLoading"
      :error="store.detailError"
      :stream-status="store.streamStatus"
      :stream-error="store.streamError"
      :workroom="store.workroom"
      :workroom-loading="store.workroomLoading"
      :workroom-error="store.workroomError"
      :investigation-attempts="store.investigationAttempts"
      :attempts-loading="store.attemptsLoading"
      :attempts-error="store.attemptsError"
      :evidence-board="store.evidenceBoard"
      :evidence-board-loading="store.evidenceBoardLoading"
      :evidence-board-error="store.evidenceBoardError"
      :starting="store.starting"
      :start-error="store.startError"
      :start-notice="store.startNotice"
      :close-loading="store.closeLoading"
      :close-error="store.closeError"
      :close-message="store.closeMessage"
      :incident-report="store.incidentReport"
      :report-loading="store.reportLoading"
      :report-error="store.reportError"
      :report-message="store.reportMessage"
      :report-action-items="followUpStore.items"
      :report-action-item-total="followUpStore.total"
      :report-action-items-loading="followUpStore.loading"
      :report-action-item-mutation-loading="followUpStore.mutationLoading"
      :report-action-items-error="followUpStore.error"
      :report-action-items-message="followUpStore.message"
      @refresh-workroom="store.refreshSelectedWorkroom"
      @start-investigation="store.startSelected"
      @close-incident="store.closeSelected"
      @generate-report="store.generateSelectedReport"
      @refresh-report="store.refreshSelectedReport"
      @refresh-report-action-items="followUpStore.refresh"
      @create-report-action-item="followUpStore.create"
      @complete-report-action-item="followUpStore.complete"
    />
  </div>
</template>
