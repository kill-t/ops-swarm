<script setup lang="ts">
import { shallowRef, watch } from "vue";
import {
  formatWorkbenchTime, incidentReference, readConfirmedExperience, sourceIncident,
  type ExperienceLink,
} from "../services/workbench";

const props = defineProps<{ entry: ExperienceLink }>();
const lifecycle = { active: "现行版本", disabled: "已停用", replaced: "已替换" };
const open = shallowRef(false);
const retry = shallowRef(0);
const detail = shallowRef<Awaited<ReturnType<typeof readConfirmedExperience>> | null>(null);
const unavailable = shallowRef(false);

watch([() => props.entry, open, retry], ([entry, expanded], _, onCleanup) => {
  const controller = new AbortController();
  onCleanup(() => controller.abort());
  detail.value = null;
  unavailable.value = false;
  if (!expanded) return;
  void readConfirmedExperience(entry, controller.signal).then((content) => {
    if (!controller.signal.aborted) detail.value = content;
  }).catch(() => {
    if (!controller.signal.aborted) unavailable.value = true;
  });
});
</script>

<template>
  <li>
    <div class="source-row">
      <div>
        <strong>{{ entry.incident.title }}</strong>
        <small>{{ incidentReference(entry.incident) }} · v{{ entry.version }} · {{ lifecycle[entry.status] }}</small>
        <small>确认于 {{ formatWorkbenchTime(entry.confirmed_at) }} UTC</small>
      </div>
      <div class="source-actions">
        <button type="button" :aria-expanded="open" @click="open = !open">
          {{ open ? "收起经验" : "查看经验" }}
        </button>
        <RouterLink :to="sourceIncident(entry.incident.id, 'report')">来源复盘</RouterLink>
      </div>
    </div>
    <div v-if="open" class="experience-summary">
      <template v-if="detail">
        <p>{{ detail.candidate_snapshot.historical_summary }}</p>
        <small>{{ detail.confirmation_notice }}</small>
      </template>
      <template v-else-if="unavailable">
        <p role="alert">无法读取已确认经验。</p>
        <button type="button" @click="retry += 1">重试</button>
      </template>
      <p v-else role="status">正在读取已确认经验…</p>
    </div>
  </li>
</template>

<style scoped>
.source-row, .source-actions { display: flex; justify-content: space-between; align-items: start; flex-wrap: wrap; gap: 8px 16px; }
.source-actions { align-items: center; }
.source-actions button { font-size: 12px; padding: 3px 8px; }
small { display: block; color: var(--muted); }
.experience-summary { margin-top: 10px; padding: 8px 12px; background: #0d1723; border-radius: 8px; }
p { margin: 0 0 5px; }
</style>
