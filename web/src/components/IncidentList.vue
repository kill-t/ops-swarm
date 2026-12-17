<script setup lang="ts">
import type { Incident } from "../types/incidents";

import { computed, ref } from "vue";
import ConsoleIcon from "./ConsoleIcon.vue";
import { statusLabels } from "../incident-labels";

const query = ref("");
const props = defineProps<{
  filtered: boolean;
  hasMore: boolean;
  incidents: Incident[];
  selectedIncidentId: string | null;
  loading: boolean;
  error: string | null;
}>();

const emit = defineEmits<{
  select: [incidentId: string];
  refresh: [];
  loadMore: [];
}>();

const matches = computed(() => {
  const text = query.value.trim().toLowerCase();
  return props.incidents.filter(item => [
    item.reference, item.title, item.service_name, item.severity, item.fingerprint, item.status, statusLabels[item.status],
  ].some(value => value.toLowerCase().includes(text)));
});

function formatTime(value: string): string {
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(value));
}
</script>

<template>
  <section class="incident-list-panel" aria-labelledby="incident-list-title">
    <div class="panel-heading">
      <div>
        <p class="eyebrow">INCIDENT QUEUE</p>
        <h2 id="incident-list-title">事故列表 <small>{{ matches.length }}</small></h2>
      </div>
      <button class="icon-button" type="button" :disabled="loading" @click="emit('refresh')">
        <ConsoleIcon name="refresh" /> {{ loading ? "刷新中" : "刷新" }}
      </button>
    </div>

    <label class="search-box">
      <ConsoleIcon name="search" />
      <input v-model="query" type="search" placeholder="搜索编号、服务、等级或状态" aria-label="搜索已加载事故" />
    </label>
    <p v-if="error" class="inline-error" role="alert">{{ error }}</p>
    <p v-else-if="loading" class="empty-state">正在读取事故…</p>
    <p v-else-if="!matches.length" class="empty-state">
      {{ filtered || query ? "已加载事故中没有匹配项。" : "当前没有事故。" }}
    </p>

    <div class="incident-list" aria-live="polite">
      <button
        v-for="incident in matches"
        :key="incident.id"
        type="button"
        class="incident-card"
        :class="{ selected: incident.id === selectedIncidentId }"
        :aria-current="incident.id === selectedIncidentId ? 'true' : undefined"
        @click="emit('select', incident.id)"
      >
        <span class="incident-card-topline">
          <span class="reference">{{ incident.reference }}</span>
          <span class="severity" :class="`severity-${incident.severity}`">
            {{ incident.severity.toUpperCase() }}
          </span>
        </span>
        <strong>{{ incident.title }}</strong>
        <span class="incident-card-meta">
          <span>{{ incident.service_name }}</span>
          <time :datetime="incident.updated_at">{{ formatTime(incident.updated_at) }}</time>
        </span>
        <span class="status-label" :class="`status-${incident.status}`">
          {{ statusLabels[incident.status] }}
        </span>
      </button>
    </div>
    <button v-if="hasMore" class="load-more-button" :disabled="loading" @click="emit('loadMore')">
      加载更早事故
    </button>
  </section>
</template>
