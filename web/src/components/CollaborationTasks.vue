<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, shallowRef, watch } from "vue";
import {
  readCollaborationTask, type CollaborationTask, type CollaborationTaskReadback,
} from "../services/collaboration";

import type { TaskEvidenceReference } from "../types/workroom";

const props = defineProps<{
  runPath: string; tasks: CollaborationTask[]; reference?: TaskEvidenceReference;
}>();
const emit = defineEmits<{ clearReference: [] }>();
const rounds = computed(() => {
  const grouped = new Map<number, CollaborationTask[]>();
  for (const task of props.tasks) {
    const group = grouped.get(task.round) ?? [];
    group.push(task);
    grouped.set(task.round, group);
  }
  return [...grouped].sort(([left], [right]) => left - right);
});
const referenceTask = computed(() => props.tasks.find(task =>
  task.round === props.reference?.round && task.role === props.reference.role,
));
const highlightedEvidence = computed(() =>
  referenceTask.value?.id === selectedId.value ? props.reference?.evidenceId : undefined,
);
const evidenceLinkTarget = ref<HTMLDetailsElement | null>(null);
const selectedId = ref<string | null>(null);
const selected = computed(() => props.tasks.find((task) => task.id === selectedId.value));
const queryWindow = computed(() => selected.value?.followUp ?? selected.value?.queryWindow);
const detail = shallowRef<CollaborationTaskReadback | null>(null);
const loading = ref(false);
const error = ref("");
let reader: AbortController | undefined;

const roles = { log: "日志", metric: "指标", change: "变更" } as const;
const taskStates = { pending: "等待领取", running: "进行中", succeeded: "已完成", failed: "已停止" } as const;
const attemptStates = { running: "进行中", succeeded: "成功", failed: "失败", lease_expired: "租约到期" } as const;
const evidence = computed(() => detail.value?.kind === "evidence"
  ? detail.value.record?.snapshot.evidence
  : detail.value?.record?.result.evidence);
const report = computed(() => detail.value?.kind === "result" ? detail.value.record?.result.report : null);
const sourceAttempt = computed(() => selected.value?.attempts.find(
  (attempt) => attempt.id === detail.value?.record?.attempt_id,
)?.attempt_number);

function toggle(task: CollaborationTask): void {
  if (props.reference) emit("clearReference");
  selectedId.value = selectedId.value === task.id ? null : task.id;
}

async function load(task: CollaborationTask): Promise<void> {
  reader?.abort();
  const controller = new AbortController();
  reader = controller;
  detail.value = null;
  loading.value = true;
  error.value = "";
  try {
    const saved = await readCollaborationTask(props.runPath, task, controller.signal);
    if (!controller.signal.aborted) detail.value = saved;
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : "任务详情读取失败";
  } finally {
    if (!controller.signal.aborted) loading.value = false;
  }
}

watch(selected, (task, previous) => {
  if (!task) {
    reader?.abort();
    detail.value = null;
    loading.value = false;
    error.value = "";
    selectedId.value = null;
  } else if (task.id !== previous?.id || task.version !== previous.version) {
    void load(task);
  } else if ((task.status === "pending" || task.status === "running")
    && detail.value?.kind === "evidence" && detail.value.record === null) {
    // 采集先于任务结算，写入快照时任务版本可以保持不变。
    void load(task);
  }
});
watch([() => props.reference, referenceTask], ([reference, task], [, previous]) => {
  if (reference && task) selectedId.value = task.id;
  else if (previous?.id === selectedId.value && reference) selectedId.value = null;
}, { immediate: true });

watch([highlightedEvidence, evidence], async () => {
  if (!highlightedEvidence.value || !evidence.value?.some(item => item.evidence_id === highlightedEvidence.value)) return;
  await nextTick();
  const element = evidenceLinkTarget.value;
  if (element) {
    element.open = true;
    element.querySelector("summary")?.focus();
  }
});

onScopeDispose(() => reader?.abort());
</script>

<template>
  <h3>调查轮次与任务</h3>
  <p v-if="reference && !referenceTask" role="status">
    第 {{ reference.round }} 轮{{ roles[reference.role] }}任务暂无可定位的记录。
  </p>
  <p v-if="!tasks.length">尚无已分派的专业任务。</p>
  <section v-for="[round, group] in rounds" :key="round" class="task-round">
    <h4>第 {{ round }} 轮 <small>{{ group.length }} 项任务</small></h4>
    <ul>
      <li v-for="task in group" :key="task.id">
        <div class="task-row">
          <div>
            <strong>{{ roles[task.role] }}</strong>
            <span class="task-state">
              {{ task.status === "pending" && task.attempts.length ? "等待接手" : taskStates[task.status] }}
            </span>
            <p>{{ task.goal }}</p>
          </div>
          <button type="button" :aria-expanded="selectedId === task.id" @click="toggle(task)">
            {{ selectedId === task.id ? "收起详情" : "查看详情" }}
          </button>
        </div>
      </li>
    </ul>
  </section>
  <section v-if="selected" class="task-detail" aria-label="专业任务详情" :aria-busy="loading">
    <h4>第 {{ selected.round }} 轮{{ roles[selected.role] }}任务</h4>
    <p v-if="queryWindow">
      {{ selected.status === "succeeded" ? "实际查询范围" : "分派查询窗口" }}
      {{ queryWindow.service }} · {{ queryWindow.start }} 至 {{ queryWindow.end }}
    </p>
    <p v-if="!selected.attempts.length">尚无专业尝试。</p>
    <ol v-else aria-label="专业尝试记录">
      <li v-for="attempt in selected.attempts" :key="attempt.id">
        第 {{ attempt.attempt_number }} 次 · {{ attemptStates[attempt.status] }}
        <code v-if="attempt.outcome?.error_code">{{ attempt.outcome.error_code }}</code>
      </li>
    </ol>
    <p v-if="loading" role="status">正在读取任务详情…</p>
    <template v-else-if="error">
      <p role="alert">{{ error }}</p>
      <button type="button" @click="load(selected)">重试读取</button>
    </template>
    <template v-else-if="detail">
      <p v-if="highlightedEvidence && !evidence?.some(item => item.evidence_id === highlightedEvidence)" role="status">
        当前任务保存的记录中没有证据 {{ highlightedEvidence }}。
      </p>
      <template v-if="report">
        <h5>已提交的专业报告</h5>
        <p v-if="sourceAttempt !== undefined">第 {{ sourceAttempt }} 次尝试提交</p>
        <p>{{ report.summary }}</p>
        <ul v-if="report.findings.length">
          <li v-for="(finding, index) in report.findings" :key="index">{{ finding }}</li>
        </ul>
      </template>
      <p v-if="!detail.record">
        {{ detail.kind === "result" ? "暂无可读的专业报告。"
          : selected.status === "failed" ? "任务已停止，未保存取证快照。"
          : "尚未保存取证快照。" }}
      </p>
      <template v-else>
        <p v-if="detail.kind === 'evidence'">
          已保存取证快照<span v-if="sourceAttempt !== undefined">（第 {{ sourceAttempt }} 次尝试采集）</span>，暂无已提交报告。
        </p>
        <p v-if="detail.kind === 'result' && detail.readEvidenceIds">
          读取回执 {{ detail.readEvidenceIds.join("、") || "无已读证据" }}
        </p>
        <p v-if="!evidence?.length">取证完成，当前窗口无匹配证据。</p>
        <ul v-else aria-label="任务证据">
          <li v-for="item in evidence" :key="item.evidence_id">
            <details :open="highlightedEvidence === item.evidence_id"
              :ref="el => { if (highlightedEvidence === item.evidence_id) evidenceLinkTarget = el as HTMLDetailsElement | null; }"
              :class="{ 'linked-evidence': highlightedEvidence === item.evidence_id }">
              <summary>{{ item.summary }} · {{ item.source }} · {{ item.observed_at }} · {{ item.evidence_id }}</summary>
              <pre>{{ JSON.stringify(item, null, 2) }}</pre>
            </details>
          </li>
        </ul>
      </template>
    </template>
  </section>
</template>

<style scoped>
.task-detail { padding-inline-start: 1rem; border-inline-start: 2px solid currentColor; overflow-wrap: anywhere; }
code { margin-inline-start: .4rem; }
.task-round {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 12px;
  background: var(--surface-soft);
}
.task-round h4 { margin: 0 0 .5rem; }
.task-round small { margin-inline-start: .4rem; color: var(--muted); font-weight: 400; }
.task-round ul { padding: 0; margin: 0; list-style: none; }
.task-round li + li { border-top: 1px solid var(--line); }
.task-row { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; justify-content: space-between; padding: .45rem 0; }
.task-row p { margin: .2rem 0 0; }
.task-state { margin-inline-start: .5rem; color: var(--muted); font-size: .85em; }
.linked-evidence { border-inline-start: 2px solid var(--cyan); padding-inline-start: .6rem; }
.linked-evidence summary { scroll-margin-block-start: 6rem; }
</style>
