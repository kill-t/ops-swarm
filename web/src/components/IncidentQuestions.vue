<script setup lang="ts">
import { computed, onMounted, onScopeDispose, ref, shallowRef } from "vue";
import { requestJson } from "../services/api";
import type { TaskEvidenceReference } from "../types/workroom";

type Turn = {
  id: string;
  question: string;
  status: "queued" | "running" | "answered" | "failed";
  answer: { status: "grounded" | "insufficient"; text: string; citations: Array<{
    round: number; role: TaskEvidenceReference["role"]; evidence_id: string;
  }> } | null;
  error_code: string | null;
};
const props = defineProps<{ incidentId: string; runId: string }>();
const emit = defineEmits<{ locateEvidence: [run: string, reference: TaskEvidenceReference] }>();
const turns = shallowRef<Turn[]>([]);
const question = ref("");
const loading = ref(true);
const sending = ref(false);
const readError = ref("");
const sendError = ref("");
const controller = new AbortController();
const path = `/api/v1/incidents/${encodeURIComponent(props.incidentId)}/investigations/${encodeURIComponent(props.runId)}/questions`;
const active = computed(() => turns.value.some(turn => turn.status === "queued" || turn.status === "running"));
const roles = { log: "日志", metric: "指标", change: "变更" };
let timer: ReturnType<typeof setTimeout> | undefined;
let pending: { request_id: string; question: string } | undefined;

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : "问答请求失败。";
}

async function refresh(): Promise<void> {
  clearTimeout(timer);
  loading.value = true;
  readError.value = "";
  try {
    const result = await requestJson<Turn[]>(path, { signal: controller.signal });
    if (!controller.signal.aborted) turns.value = result;
  } catch (cause) {
    if (!controller.signal.aborted) readError.value = message(cause);
  } finally {
    loading.value = false;
    if (!controller.signal.aborted && active.value && !readError.value) {
      timer = setTimeout(() => void refresh(), 1500);
    }
  }
}

async function send(): Promise<void> {
  const text = question.value.trim();
  if (sending.value || loading.value || active.value || readError.value || !text) return;
  if (pending?.question !== text) pending = { request_id: crypto.randomUUID(), question: text };
  sending.value = true;
  sendError.value = "";
  try {
    const turn = await requestJson<Turn>(path, {
      method: "POST", body: pending, signal: controller.signal,
    });
    if (controller.signal.aborted) return;
    turns.value = [...turns.value.filter(item => item.id !== turn.id), turn];
    question.value = "";
    pending = undefined;
    await refresh();
  } catch (cause) {
    if (!controller.signal.aborted) sendError.value = message(cause);
  } finally {
    sending.value = false;
  }
}

function failure(code: string | null): string {
  if (code === "expired") return "本轮已过期。可重新提交问题。";
  if (code === "invalid_answer") return "回答的格式或证据引用无法核验。";
  if (code === "timeout") return "处理超时。可重新提交问题。";
  return "本轮处理失败。可重新提交问题。";
}

onMounted(refresh);
onScopeDispose(() => { clearTimeout(timer); controller.abort(); });
</script>

<template>
  <section class="trusted-collaboration questions" aria-label="事故问答">
    <header>
      <div>
        <h2>事故问答</h2>
        <p>会话仅当前操作者可见，回答参考本次调查已保存的证据。</p>
      </div>
      <button type="button" :disabled="loading || sending" @click="refresh">刷新会话</button>
    </header>
    <p v-if="readError" class="inline-error" role="alert">{{ readError }}</p>
    <p v-else-if="loading && !turns.length" role="status">正在读取问答历史…</p>
    <p v-else-if="!turns.length" class="empty-state">可以询问异常现象、已有证据和调查缺口。</p>
    <ol v-if="turns.length" aria-label="问答历史">
      <li v-for="turn in turns" :key="turn.id">
        <p class="question">{{ turn.question }}</p>
        <div v-if="turn.answer" class="answer">
          <small v-if="turn.answer.status === 'insufficient'">证据不足</small>
          <p>{{ turn.answer.text }}</p>
          <div v-if="turn.answer.citations.length" class="citations">
            <button v-for="item in turn.answer.citations"
              :key="`${item.round}/${item.role}/${item.evidence_id}`"
              type="button" @click="emit('locateEvidence', runId, {
                round: item.round, role: item.role, evidenceId: item.evidence_id,
              })">
              第 {{ item.round }} 轮{{ roles[item.role] }} · {{ item.evidence_id }}
            </button>
          </div>
        </div>
        <p v-else-if="turn.status === 'failed'" class="inline-error">{{ failure(turn.error_code) }}</p>
        <p v-else role="status">{{ turn.status === "queued" ? "等待处理…" : "正在查阅调查证据…" }}</p>
      </li>
    </ol>
    <form v-if="!readError" @submit.prevent="send">
      <label for="incident-question">向 Agent 提问</label>
      <textarea id="incident-question" v-model="question" maxlength="600" required rows="3"
        placeholder="例如，当前有哪些证据支持发布回归？" />
      <p v-if="sendError" class="inline-error" role="alert">{{ sendError }}</p>
      <button type="submit" :disabled="sending || loading || active || !question.trim()">
        {{ sending ? "发送中…" : "发送问题" }}
      </button>
    </form>
  </section>
</template>

<style scoped>
header, .citations { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
header { justify-content: space-between; }
header p, small { color: var(--muted); }
p { margin-block: 5px; white-space: pre-wrap; overflow-wrap: anywhere; }
ol { display: grid; gap: 12px; padding: 0; list-style: none; }
li { padding: 12px; border: 1px solid var(--line); border-radius: 10px; }
.question { font-weight: 650; }
.answer { padding-inline-start: 10px; border-inline-start: 2px solid var(--cyan); }
form { display: grid; gap: 8px; margin-top: 12px; }
button[type=submit] { justify-self: start; background: var(--cyan); color: #062523; font-weight: 650; }
</style>
