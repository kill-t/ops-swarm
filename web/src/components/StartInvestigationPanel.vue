<script setup lang="ts">
import { ref } from "vue";
import { operatorIdentity } from "../services/operator-session";
import type { Incident } from "../types/incidents";

defineProps<{ incident: Incident; loading: boolean; error: string | null; notice: string | null }>();
const emit = defineEmits<{ start: [reason: string] }>();
const reason = ref("");
</script>

<template>
  <section class="start-investigation" aria-labelledby="start-investigation-title">
    <h2 id="start-investigation-title">启动 AI 调查</h2>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="inline-error" role="alert">{{ error }}</p>

    <template v-if="incident.status === 'open'">
      <p v-if="incident.service_name !== 'order-service'">当前演练仅支持订单服务调查。</p>
      <p v-else-if="!operatorIdentity">验证操作者身份后可发起调查。</p>
      <p v-else-if="!operatorIdentity.permissions.includes('manage_incident')">
        等待具有事故管理权限的工程师启动。
      </p>
      <form v-else @submit.prevent="emit('start', reason.trim())">
        <label for="investigation-reason">调查原因</label>
        <div>
          <input id="investigation-reason" v-model="reason" required maxlength="500"
            :disabled="loading" placeholder="记录触发调查的现象或背景" />
          <button type="submit" :disabled="loading || !reason.trim()">
            {{ loading ? "正在启动…" : "启动调查" }}
          </button>
        </div>
        <small>多 Agent 会从本地演练现场取证，预算采用部署配置。</small>
      </form>
    </template>
    <p v-else-if="!notice">事故状态已更新，请查看当前处置阶段。</p>
  </section>
</template>

<style scoped>
.start-investigation {
  padding: 16px 18px;
  margin-block: 16px;
  border: 1px solid #37696f;
  border-radius: 12px;
  background: #101f2b;
}
h2 { margin: 0 0 8px; font-size: 18px; }
p { margin: 8px 0 0; }
form { display: grid; gap: 6px; }
form div { display: flex; flex-wrap: wrap; gap: 8px; }
input { flex: 1 1 14rem; }
button { font-weight: 700; background: var(--cyan); color: #062523; }
small { color: var(--muted); }
</style>
