<script setup lang="ts">
import { onScopeDispose, ref, shallowRef } from "vue";
import { getReviewEvidenceReads, type ReviewEvidenceReads } from "../services/collaboration";

import type { TaskEvidenceReference } from "../types/workroom";

const emit = defineEmits<{ locateEvidence: [reference: TaskEvidenceReference] }>();
const props = defineProps<{ runPath: string; reviewId: string }>();
const result = shallowRef<ReviewEvidenceReads | null>(null);
const loading = ref(false);
const error = ref("");
let reader: AbortController | undefined;

const specialists = { log: "日志", metric: "指标", change: "变更" } as const;
const statuses = { unread: "未读取", partial: "部分读取", complete: "完整读取" } as const;
const uses = { support: "支持", counter: "反证" } as const;
const citationStatuses = {
  covered: "摘录在专业已读范围内",
  outside_read: "摘录未被专业读取完整覆盖",
  excerpt_unverified: "摘录无法在原属性中唯一定位",
} as const;

async function load(): Promise<void> {
  if (loading.value || result.value) return;
  const controller = new AbortController();
  reader = controller;
  loading.value = true;
  error.value = "";
  try {
    const reads = await getReviewEvidenceReads(props.runPath, props.reviewId, controller.signal);
    if (!controller.signal.aborted) result.value = reads;
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause instanceof Error ? cause.message : "读取回执失败";
  } finally {
    if (!controller.signal.aborted) loading.value = false;
  }
}

function locate(item: ReviewEvidenceReads["evidence"][number]): void {
  if (result.value) {
    emit("locateEvidence", {
      round: result.value.round_number, role: item.specialist, evidenceId: item.evidence_id,
    });
  }
}

function open(event: Event): void {
  if ((event.currentTarget as HTMLDetailsElement).open) void load();
}

onScopeDispose(() => reader?.abort());
</script>

<template>
  <details class="review-reads" @toggle="open">
    <summary>查看专业读取回执</summary>
    <p v-if="loading" role="status">正在核验读取回执…</p>
    <template v-else-if="error">
      <p role="alert">{{ error }}</p>
      <button type="button" @click="load">重试读取</button>
    </template>
    <template v-else-if="result">
      <section v-if="result.claim_citations?.length" aria-label="审查句子出处">
        <h4>审查句子出处</h4>
        <ul>
          <li v-for="(citation, index) in result.claim_citations" :key="index">
            <div>{{ citation.statement }}</div>
            <div>{{ citation.evidence_id }} · 审查引用为{{ uses[citation.review_use] }} · {{ citationStatuses[citation.receipt_status] }}</div>
            <small v-if="citation.read_call_ids.length">读取调用 {{ citation.read_call_ids.join("、") }}</small>
            <template v-for="item in result.evidence.filter(row => row.evidence_id === citation.evidence_id)"
              :key="item.evidence_id">
              <button type="button" class="evidence-link" @click="locate(item)">定位证据</button>
            </template>
          </li>
        </ul>
      </section>
      <p v-if="!result.evidence.length">第 {{ result.round_number }} 轮暂无证据。</p>
      <div v-else class="table-scroll">
        <table>
          <caption>第 {{ result.round_number }} 轮证据读取回执</caption>
          <thead>
            <tr><th scope="col">证据 ID</th><th scope="col">专业读取</th><th scope="col">分页覆盖</th><th scope="col">审查引用</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in result.evidence" :key="item.evidence_id">
              <th scope="row">
                <button type="button" class="evidence-link" :aria-label="`定位证据 ${item.evidence_id}`"
                  @click="locate(item)">{{ item.evidence_id }}</button>
              </th>
              <td>{{ specialists[item.specialist] }} · {{ statuses[item.read_status] }}</td>
              <td v-if="item.page_coverage">
                <div>{{ item.page_coverage.ranges.reduce((sum, [start, end]) => sum + end - start, 0) }} / {{ item.page_coverage.total_bytes }} 字节</div>
                <div>{{ item.page_coverage.ranges.map(([start, end]) => `[${start}, ${end})`).join("、") }}</div>
              </td>
              <td v-else>—</td>
              <td>{{ item.review_use ? uses[item.review_use] : "未引用" }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </details>
</template>

<style scoped>
.review-reads { margin-block: .75rem; }
summary { cursor: pointer; font-weight: 600; }
.table-scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; margin-top: .5rem; text-align: start; }
caption { text-align: start; }
th, td { padding: .5rem; border-bottom: 1px solid currentColor; text-align: start; }
tbody th { overflow-wrap: anywhere; }
.evidence-link { padding: 0 4px; color: var(--cyan); background: transparent; border-color: transparent; text-decoration: underline; }
section { overflow-wrap: anywhere; }
li + li { margin-block-start: .5rem; }
</style>
