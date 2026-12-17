<script setup lang="ts">
import { computed, ref, shallowRef } from "vue";
import type { Command } from "../services/collaboration";
import { useCollaborationPanel, type ConditionAnswer } from "../stores/collaboration-panel";
import DispositionReadback from "./DispositionReadback.vue";
import CollaborationTasks from "./CollaborationTasks.vue";
import ReviewEvidenceReads from "./ReviewEvidenceReads.vue";

import type { TaskEvidenceReference } from "../types/workroom";
const props = defineProps<{
  incidentId: string; version: number; cursor: number;
  disposition?: boolean;
  evidenceReference?: TaskEvidenceReference & { run: string };
}>();
const emit = defineEmits<{
  locateEvidence: [run: string, reference: TaskEvidenceReference];
  clearEvidenceReference: [];
}>();
const { panel, loading, error, commands, sending, notice, refresh, submit } = useCollaborationPanel(
  () => ({ id: props.incidentId, version: props.version, cursor: props.cursor }),
);
const runId = computed(() => panel.value?.runPath.split("/").at(-1));
const reference = computed(() =>
  props.evidenceReference?.run === runId.value ? props.evidenceReference : undefined,
);
function locate(reference: TaskEvidenceReference): void {
  if (runId.value) emit("locateEvidence", runId.value, reference);
}

const active = shallowRef<Command | null>(null);
function belongsToPane(command: Command): boolean {
  return props.disposition ? command.section === "disposition" : command.section !== "disposition";
}

const visibleCommands = computed(() => commands.value.filter(belongsToPane));
const roleByPermission: Readonly<Record<string, string>> = {
  manage_incident: "工程师", plan_action: "工程师", request_approval: "工程师",
  decide_approval: "审批者", verify_action: "具有核验权限的工程师或执行者", execute_action: "执行者",
};
const nextRoles = computed(() => [...new Set(
  (panel.value?.commands ?? []).filter(belongsToPane)
    .map(command => roleByPermission[command.permission]).filter(Boolean),
)]);

const activeCommand = computed(() =>
  active.value && visibleCommands.value.includes(active.value) ? active.value : null,
);
const reason = ref("");
const confirmed = ref(false);
const answers = ref<ConditionAnswer[]>([]);

function select(command: Command): void {
  active.value = command;
  reason.value = "";
  confirmed.value = false;
  answers.value = (command.catalog ?? []).map((item) => ({
    condition_id: item.condition_id, status: "unresolved", explanation: "",
  }));
}

async function confirmCommand(): Promise<void> {
  if (activeCommand.value && await submit(activeCommand.value, reason.value.trim(), answers.value, confirmed.value)) {
    active.value = null;
    reason.value = "";
  }
}
</script>

<template>
  <section class="trusted-collaboration" aria-label="多 Agent 可信协作台">
    <header>
      <h2>{{ disposition ? "处置与验证" : "多 Agent 可信协作台" }}</h2>
      <button type="button" :disabled="loading || sending" @click="refresh">刷新协作状态</button>
    </header>
    <p v-if="loading" role="status">正在读取持久协作状态…</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!panel && !loading">当前事故暂无现场动态调查。</p>
    <template v-if="panel">
      <div class="current-actions">
        <h3>当前操作</h3>
        <p v-if="loading">正在确认最新状态。</p>
        <p v-else-if="error">状态读取失败，请刷新后再操作。</p>
        <p v-else-if="!visibleCommands.length">
          {{ nextRoles.length ? `当前等待${nextRoles.join("、")}操作。`
            : panel.pending ? "调查或处置任务仍在进行，请查看当前进度。"
              : "当前身份在本阶段没有可执行操作。" }}
        </p>
        <div class="collaboration-commands" aria-label="当前可用操作">
          <button v-for="item in visibleCommands" :key="item.label" type="button"
            :disabled="loading || sending" @click="select(item)">{{ item.label }}</button>
        </div>
        <details v-if="disposition && panel.approvalBasis?.length" class="approval-basis"
          :open="activeCommand?.input === 'confirm'">
          <summary>查看审批与派发依据</summary>
          <section v-for="basis in panel.approvalBasis" :key="basis.title">
            <h4>{{ basis.title }}</h4>
            <dl>
              <div v-for="item in basis.fields" :key="item.label">
                <dt>{{ item.label }}</dt><dd>{{ item.value }}</dd>
              </div>
            </dl>
          </section>
        </details>
        <form v-if="activeCommand" @submit.prevent="confirmCommand">
          <h3>{{ activeCommand.label }}</h3>
          <fieldset :disabled="loading || sending">
            <label>{{ activeCommand.input === "statement" ? "人工说明" : "操作理由" }}
              <textarea v-model="reason" required maxlength="500" />
            </label>
            <label v-if="activeCommand.input === 'confirm'">
              <input v-model="confirmed" type="checkbox" required /> 已阅读当前依据，确认此操作
            </label>
            <div v-for="(item, index) in answers" :key="item.condition_id">
              <label>{{ activeCommand.catalog?.[index]?.text }}
                <select v-model="item.status">
                  <option value="unresolved">尚未核实</option>
                  <option value="verified">已核实</option>
                  <option value="not_applicable">不适用</option>
                </select>
              </label>
              <label>核验说明或人工观察
                <input v-model.trim="item.explanation" required maxlength="500" />
              </label>
            </div>
            <button type="submit">确认提交</button>
          </fieldset>
        </form>
        <p v-if="notice" role="status">{{ notice }}</p>
      </div>
      <p v-if="disposition && !panel.dispositionFacts.length && !panel.execution && !panel.convergence && !loading && !error">尚无持久处置记录。</p>
      <dl>
        <div v-for="(fact, index) in (disposition ? panel.dispositionFacts : panel.facts)" :key="index">
          <dt>{{ fact.title }}</dt><dd>{{ fact.value }}</dd>
        </div>
      </dl>
      <DispositionReadback v-if="disposition"
        :execution="panel.execution" :recovery="panel.recovery" :convergence="panel.convergence" />
      <div v-show="!disposition">
        <p v-if="evidenceReference && !reference" role="status">此引用属于其他调查，当前调查无法定位。</p>
        <ReviewEvidenceReads v-if="panel.reviewId" :key="`${panel.runPath}/${panel.reviewId}`"
          :run-path="panel.runPath" :review-id="panel.reviewId" @locate-evidence="locate" />
        <CollaborationTasks :key="panel.runPath" :run-path="panel.runPath" :tasks="panel.tasks"
          :reference="reference" @clear-reference="emit('clearEvidenceReference')" />
      </div>
    </template>
  </section>
</template>

<style scoped>
header, .collaboration-commands { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; }
header { justify-content: space-between; }
.current-actions { padding: .9rem; margin-block: 1rem; background: var(--surface-raised); border: 1px solid var(--line); border-radius: 10px; }
.current-actions h3 { margin: 0; }
dl { display: grid; gap: .5rem; }
dt { font-weight: 600; }
dd { margin-inline-start: 0; overflow-wrap: anywhere; }
label { display: block; margin-block: .5rem; }
textarea { display: block; width: 100%; }
.approval-basis { margin-block: .75rem; }
.approval-basis summary { cursor: pointer; font-weight: 600; }
</style>
