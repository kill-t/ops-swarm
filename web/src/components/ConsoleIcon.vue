<script setup lang="ts">
const paths = {
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  tasks: "M9 5h12M9 12h12M9 19h12M2 5l1 1 2-2M2 12l1 1 2-2M2 19l1 1 2-2",
  chart: "M3 3v18h18M8 16v-5m5 5V5m5 11V8",
  queue: "M3 5h18v14H3zM3 13h5l2 3h4l2-3h5",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2",
  check: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M8 12l3 3 6-6",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
  refresh: "M21 4v6h-6M3 20v-6h6M4 9a9 9 0 0 1 17 1M3 14a9 9 0 0 0 17 1",
};
defineProps<{ name: keyof typeof paths }>();
</script>

<template>
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
    <path :d="paths[name]" />
  </svg>
</template>
