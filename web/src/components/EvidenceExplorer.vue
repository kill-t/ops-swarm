<script setup lang="ts">
import { computed, ref } from "vue";
import type { EvidenceBoardSnapshot, EvidenceKind } from "../types/evidence-board";
import ConsoleIcon from "./ConsoleIcon.vue";

const props = defineProps<{ board: EvidenceBoardSnapshot }>();
const labels = { log: "日志", metric: "指标", change: "变更" };
const kind = ref<EvidenceKind | "all">("all");
const query = ref("");
const rows = computed(() => {
  const text = query.value.trim().toLowerCase();
  return props.board.evidence_items.filter(item =>
    (kind.value === "all" || item.kind === kind.value) &&
    (!text || JSON.stringify(item).toLowerCase().includes(text)),
  );
});
</script>

<template>
  <section class="explorer" aria-label="调查证据明细">
    <header>
      <h2>调查证据</h2>
      <label class="search-box"><ConsoleIcon name="search" />
        <input v-model="query" type="search" placeholder="搜索来源、摘要或属性" aria-label="搜索证据" />
      </label>
    </header>
    <div class="kind-filter">
      <button type="button" :aria-pressed="kind === 'all'" @click="kind = 'all'">
        全部 {{ board.evidence_items.length }}
      </button>
      <button v-for="(label, key) in labels" :key="key" type="button"
        :aria-pressed="kind === key" @click="kind = key">
        {{ label }} {{ board.evidence_items.filter(item => item.kind === key).length }}
      </button>
    </div>
    <p v-if="!rows.length">{{ board.evidence_items.length ? "没有符合筛选条件的证据。" : "当前证据板尚无记录。可在 Agent 协作中核对各任务的采集状态。" }}</p>
    <details v-for="item in rows" :key="item.id">
      <summary>
        <b>{{ labels[item.kind] }}</b> {{ item.summary }}
        <small>{{ item.source }} · {{ item.observed_at }} · {{ item.evidence_id }}</small>
      </summary>
      <pre>{{ JSON.stringify(item, null, 2) }}</pre>
    </details>
  </section>
</template>
