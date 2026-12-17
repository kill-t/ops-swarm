<script setup lang="ts">
import ConsoleIcon from "../components/ConsoleIcon.vue";
import WorkbenchExperience from "../components/WorkbenchExperience.vue";
import { operatorIdentity } from "../services/operator-session";
import { formatWorkbenchTime, incidentReference, sourceIncident } from "../services/workbench";
import { useWorkbenchStore } from "../stores/workbench-store";

const metrics = [
  { key: "incidents_created", label: "新建事故", icon: "pulse" },
  { key: "recovery_events", label: "确认恢复", icon: "check" },
  { key: "closure_events", label: "关闭事故", icon: "queue" },
  { key: "reports_frozen", label: "冻结复盘", icon: "tasks" },
] as const;
const tabs = {
  overview: "进入事故", collaboration: "查看协作与证据",
  disposition: "查看处置依据", report: "进入关闭与复盘",
};
const {
  canRead, canHandle, days, before, snapshot, tasks, followUp,
  snapshotError, followUpError, queueLoading, ownActions, setPeriod, refresh,
} = useWorkbenchStore();
</script>

<template>
  <main class="workbench-view">
    <header class="workbench-hero">
      <div>
        <span class="workbench-context"><ConsoleIcon name="pulse" /> 本地演练 · 事故运营</span>
        <h1>跨事故工作台</h1>
        <p>查看当前角色的处置待办、个人改进行动，以及事故从恢复到复盘的记录。</p>
      </div>
      <div class="workbench-links">
        <RouterLink to="/follow-up">改进行动治理</RouterLink>
        <RouterLink to="/evaluations">查看场景评测</RouterLink>
        <button v-if="canRead" type="button" @click="refresh">
          <ConsoleIcon name="refresh" /> 刷新
        </button>
      </div>
    </header>

    <p v-if="!operatorIdentity" class="workbench-panel muted" role="status">
      在顶部验证操作者身份后可查看数据。
      <RouterLink to="/incidents">打开事故作战室</RouterLink>
    </p>
    <p v-else-if="!canRead" class="workbench-panel muted" role="status">当前身份无工作台读取权限。</p>

    <template v-else>
      <section class="workbench-section" aria-labelledby="period-title">
        <div class="workbench-heading">
          <div>
            <h2 id="period-title">周期概览</h2>
            <p v-if="snapshot">
              {{ formatWorkbenchTime(snapshot.start) }} 至 {{ formatWorkbenchTime(snapshot.as_of) }} UTC
            </p>
            <p v-else role="status">{{ snapshotError ? "统计暂不可用" : "正在读取统计…" }}</p>
          </div>
          <div class="period-buttons" role="group" aria-label="统计周期">
            <button v-for="period in [7, 30, 90]" :key="period" type="button"
              :aria-pressed="days === period" @click="setPeriod(period)">
              {{ period }} 天
            </button>
          </div>
        </div>
        <dl class="period-metrics">
          <div v-for="metric in metrics" :key="metric.key">
            <dt><ConsoleIcon :name="metric.icon" /> {{ metric.label }}</dt>
            <dd>{{ snapshot?.counts[metric.key] ?? "—" }}</dd>
          </div>
        </dl>
        <p class="muted">从所示开始时间计至读取前。恢复和关闭按状态变更事件计数。</p>
      </section>

      <div class="workbench-grid">
        <section class="workbench-panel" aria-labelledby="handling-title">
          <div class="workbench-heading">
            <h2 id="handling-title">处置待办</h2>
            <RouterLink to="/incidents">全部事故</RouterLink>
          </div>
          <p v-if="!canHandle" class="muted">当前角色可查看来源记录。</p>
          <template v-else>
            <p class="muted">按事故编号从新到旧逐页核对，不受统计周期影响。办理前请在来源事故确认最新状态。</p>
            <p v-if="snapshotError" role="alert" class="workbench-error">无法读取处置待办。</p>
            <p v-else-if="queueLoading" class="muted" role="status">正在核对可用操作…</p>
            <template v-else-if="tasks && snapshot">
              <p class="muted" role="status">
                本批 {{ snapshot.candidates.length }} 起候选，已核对 {{ tasks.checked }} 起。
              </p>
              <p v-if="tasks.failed.length" class="workbench-error" role="alert">
                {{ tasks.failed.length }} 起事故的操作状态读取失败。
              </p>
              <ul v-if="tasks.failed.length" class="compact-list" aria-label="读取失败的事故">
                <li v-for="incident in tasks.failed" :key="incident.id">
                  <RouterLink :to="sourceIncident(incident.id, 'overview')">
                    {{ incidentReference(incident) }} · {{ incident.title }}
                  </RouterLink>
                </li>
              </ul>
              <p v-if="!tasks.items.length && !tasks.failed.length" class="muted">本批没有可办理的处置待办。</p>
              <ul v-if="tasks.items.length" class="workbench-list">
                <li v-for="{ incident, destinations } in tasks.items" :key="incident.id">
                  <div class="workbench-row">
                    <strong>{{ incident.title }}</strong>
                    <span class="severity" :class="`severity-${incident.severity}`">{{ incident.severity.toUpperCase() }}</span>
                  </div>
                  <small>{{ incidentReference(incident) }} · {{ incident.service_name }}</small>
                  <div class="task-steps">
                    <RouterLink v-for="{ tab, actions } in destinations" :key="tab" :to="sourceIncident(incident.id, tab)">
                      <strong>{{ tabs[tab] }}</strong>
                      <small>{{ actions.join("、") }}</small>
                    </RouterLink>
                  </div>
                </li>
              </ul>
            </template>
            <div v-if="before !== null || snapshot?.next_before" class="queue-pagination">
              <button v-if="before !== null" type="button" @click="before = null">返回最新</button>
              <button v-if="snapshot?.next_before" type="button" :disabled="queueLoading"
                @click="before = snapshot.next_before">更早一批</button>
            </div>
          </template>
        </section>

        <section class="workbench-panel" aria-labelledby="personal-title">
          <div class="workbench-heading">
            <h2 id="personal-title">我的改进行动</h2>
            <RouterLink to="/follow-up">查看治理</RouterLink>
          </div>
          <p v-if="followUpError" role="alert" class="workbench-error">无法读取个人改进行动。</p>
          <p v-else-if="!followUp" class="muted" role="status">正在读取个人改进行动…</p>
          <template v-else>
            <p class="muted">
              {{ followUp.owner_id }} · 未完成 {{ followUp.total }} 项
              <template v-if="followUp.total > ownActions.length"> · 显示前 {{ ownActions.length }} 项</template>
            </p>
            <p v-if="!ownActions.length" class="muted">当前没有分配给你的未完成行动项。</p>
            <ul v-else class="workbench-list">
              <li v-for="{ action_item, incident, overdue } in ownActions" :key="action_item.id">
                <div class="workbench-row">
                  <strong>{{ action_item.title }}</strong>
                  <span v-if="overdue" class="overdue-label">已逾期</span>
                </div>
                <small>截止 {{ formatWorkbenchTime(action_item.due_at) }} UTC</small>
                <RouterLink :to="sourceIncident(incident.id, 'report')">
                  {{ incident.reference }} · 来源复盘
                </RouterLink>
              </li>
            </ul>
          </template>
        </section>

        <section class="workbench-panel" aria-labelledby="reports-title">
          <div class="workbench-heading">
            <h2 id="reports-title">冻结复盘</h2>
            <span class="muted">周期内最近 8 份</span>
          </div>
          <p v-if="snapshotError" class="workbench-error" role="alert">无法读取冻结复盘。</p>
          <p v-else-if="!snapshot" class="muted" role="status">正在读取冻结复盘…</p>
          <p v-else-if="!snapshot.reports.length" class="muted">本周期暂无冻结复盘。</p>
          <ul v-else class="workbench-list">
            <li v-for="report in snapshot.reports" :key="report.report_id" class="workbench-row">
              <div>
                <strong>{{ report.incident.title }}</strong>
                <small>{{ incidentReference(report.incident) }} · {{ formatWorkbenchTime(report.frozen_at) }} UTC</small>
              </div>
              <RouterLink :to="sourceIncident(report.incident.id, 'report')">打开复盘</RouterLink>
            </li>
          </ul>
        </section>

        <section class="workbench-panel" aria-labelledby="experience-title">
          <div class="workbench-heading">
            <h2 id="experience-title">已确认经验</h2>
            <span class="muted">周期内最近 8 条</span>
          </div>
          <p v-if="snapshotError" class="workbench-error" role="alert">无法读取已确认经验索引。</p>
          <p v-else-if="!snapshot" class="muted" role="status">正在读取经验索引…</p>
          <p v-else-if="!snapshot.experiences.length" class="muted">本周期暂无已确认经验。</p>
          <ul v-else class="workbench-list">
            <WorkbenchExperience v-for="entry in snapshot.experiences" :key="entry.entry_id" :entry="entry" />
          </ul>
        </section>
      </div>
    </template>
  </main>
</template>

<style scoped>
.workbench-view { width: min(1420px, 100% - 2 * var(--gutter)); margin: 24px auto 48px; display: grid; gap: 20px; }
.workbench-hero, .workbench-panel, .workbench-section { border: 1px solid var(--line); border-radius: 15px; }
.workbench-hero {
  padding: clamp(20px, 4vw, 38px);
  background: radial-gradient(ellipse at 84% 0%, #18354a, transparent 65%), #122030;
  display: flex; align-items: end; justify-content: space-between; gap: 18px; flex-wrap: wrap;
}
.workbench-context, .workbench-links, .workbench-links button { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.workbench-context { color: #98e5dc; font-weight: 650; }
h1 { margin: 7px 0; font-size: clamp(27px, 4vw, 40px); line-height: 1.18; letter-spacing: -.025em; }
h2 { margin: 0; font-size: 18px; }
p { margin: 8px 0 0; }
.workbench-hero p, .muted, small, .workbench-heading p { color: var(--muted); }
.workbench-links { gap: 10px 18px; }
a { color: #8be9df; text-underline-offset: .24em; }
a:hover { color: #e2fdf9; }
.workbench-panel, .workbench-section { background: var(--panel); padding: clamp(14px, 2vw, 22px); }
.workbench-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; align-items: start; }
.workbench-heading, .workbench-row { display: flex; justify-content: space-between; align-items: baseline; gap: 6px 14px; flex-wrap: wrap; }
.workbench-heading { margin-bottom: 12px; }
.workbench-heading p { margin-top: 2px; }
.period-buttons, .queue-pagination { display: flex; flex-wrap: wrap; gap: 6px; }
.period-buttons [aria-pressed="true"] { border-color: #66cbc3; background: #21494e; color: #e5fefb; }
.period-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 0; }
.period-metrics div { padding: 12px 16px; border-radius: 10px; background: #152538; border-top: 2px solid #6f9be0; }
.period-metrics div:nth-child(2) { border-color: #6cd5bd; }
.period-metrics div:nth-child(3) { border-color: #a7a2ee; }
.period-metrics div:nth-child(4) { border-color: #ecc184; }
.period-metrics dt { color: #c1d2e5; display: flex; align-items: center; gap: 6px; }
.period-metrics dd { margin: 2px 0 0; font-size: 28px; font-weight: 730; font-variant-numeric: tabular-nums; }
.workbench-list { padding: 0; margin: 10px 0 0; list-style: none; }
.workbench-list > li { padding: 12px 0; border-top: 1px solid var(--line); }
.workbench-list > li:last-child { padding-bottom: 0; }
.workbench-list small { display: block; }
.task-steps { display: grid; gap: 6px; margin-top: 8px; }
.task-steps a { display: block; padding: 7px 10px; border: 1px solid #344e62; border-radius: 8px; background: #142334; }
.task-steps a:hover { border-color: #72c8c3; }
.task-steps small { text-decoration: none; }
.queue-pagination { margin-top: 13px; }
.workbench-error, .overdue-label { color: #ffb7ad; }
.compact-list { margin: 5px 0 8px; padding-inline-start: 20px; }
@media (max-width: 760px) {
  .period-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .workbench-grid { grid-template-columns: 1fr; }
}
</style>
