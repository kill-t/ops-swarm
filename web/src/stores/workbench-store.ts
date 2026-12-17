import { computed, ref, shallowRef, watch } from "vue";
import { listOpenReportActionItems } from "../services/api";
import { operatorIdentity } from "../services/operator-session";
import { readWorkbench, readWorkbenchTasks, type TaskProjection, type WorkbenchSnapshot } from "../services/workbench";
import type { ReportActionItemGovernancePage } from "../types/report-action-items";

export function useWorkbenchStore() {
  const canRead = computed(() => operatorIdentity.value?.permissions.includes("read") ?? false);
  const canHandle = computed(() => operatorIdentity.value?.permissions.some(
    (permission) => ["manage_incident", "decide_approval", "execute_action", "verify_action",
      "plan_action", "request_approval"].includes(permission),
  ) ?? false);

  const days = ref(7);
  const before = ref<number | null>(null);
  const revision = ref(0);
  const snapshot = shallowRef<WorkbenchSnapshot | null>(null);
  const tasks = shallowRef<TaskProjection | null>(null);
  const followUp = shallowRef<ReportActionItemGovernancePage | null>(null);
  const snapshotError = ref(false);
  const followUpError = ref(false);
  const queueLoading = ref(false);
  const ownActions = computed(() => followUp.value?.items.slice(0, 8) ?? []);

  function setPeriod(period: number) {
    days.value = period;
    before.value = null;
  }

  function refresh() {
    revision.value += 1;
  }

  watch([operatorIdentity, days, before, revision], async ([identity, period, cursor], _, onCleanup) => {
    const controller = new AbortController();
    const { signal } = controller;
    onCleanup(() => controller.abort());
    snapshot.value = null;
    tasks.value = null;
    snapshotError.value = false;
    queueLoading.value = false;
    if (!identity?.permissions.includes("read")) return;
    queueLoading.value = true;
    try {
      const result = await readWorkbench(period, cursor, signal);
      signal.throwIfAborted();
      snapshot.value = result;
      const projection = await readWorkbenchTasks(result.candidates, identity.permissions, signal);
      signal.throwIfAborted();
      tasks.value = projection;
    } catch {
      if (!signal.aborted) snapshotError.value = true;
    } finally {
      if (!signal.aborted) queueLoading.value = false;
    }
  }, { immediate: true });

  watch([operatorIdentity, revision], async ([identity], _, onCleanup) => {
    const controller = new AbortController();
    const { signal } = controller;
    onCleanup(() => controller.abort());
    followUp.value = null;
    followUpError.value = false;
    if (!identity?.permissions.includes("read")) return;
    try {
      const result = await listOpenReportActionItems({ ownerId: identity.subject_id }, signal);
      signal.throwIfAborted();
      if (result.owner_id !== identity.subject_id) throw new Error("行动项归属不一致。");
      followUp.value = result;
    } catch {
      if (!signal.aborted) followUpError.value = true;
    }
  }, { immediate: true });

  return {
    canRead, canHandle, days, before, snapshot, tasks, followUp,
    snapshotError, followUpError, queueLoading, ownActions, setPeriod, refresh,
  };
}
