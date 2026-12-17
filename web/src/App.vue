<script setup lang="ts">
import { RouterLink, RouterView } from "vue-router";
import OperatorSession from "./components/OperatorSession.vue";
import ConsoleIcon from "./components/ConsoleIcon.vue";
import { operatorIdentity } from "./services/operator-session";
</script>

<template>
  <div class="app-shell">
    <header class="app-header">
      <div class="brand-block">
        <svg width="34" height="36" viewBox="0 0 34 36" fill="none" aria-hidden="true">
          <path d="M17 2 32 10.5v15L17 34 2 25.5v-15Z" stroke="currentColor" stroke-width="3" />
          <path d="M2 18h9l4-8 4 16 4-8h9" stroke="currentColor" stroke-width="3" />
        </svg>
        OpsSwarm
      </div>
      <nav class="app-nav" aria-label="主导航">
        <RouterLink to="/workbench"><ConsoleIcon name="queue" />工作台</RouterLink>
        <RouterLink :to="{name:'incidents',params:{incidentId:''}}" :class="{current:$route.name==='incidents'}">
          <ConsoleIcon name="pulse" />事故作战室
        </RouterLink>
        <RouterLink to="/follow-up"><ConsoleIcon name="tasks" />改进治理</RouterLink>
        <RouterLink to="/evaluations" :class="{current:$route.name==='evaluations'}">
          <ConsoleIcon name="chart" />评测面板
        </RouterLink>
      </nav>
      <span class="environment-badge">本地演练</span>
      <OperatorSession />
    </header>
    <RouterView :key="$route.name === 'incidents' ? 'incidents' : operatorIdentity?.credential_id" />
  </div>
</template>
