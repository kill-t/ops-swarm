<script setup lang="ts">
import { computed } from "vue";
import { statusLabels } from "../incident-labels";
import type { ConvergenceReadback, ExecutionReadback, RecoveryReadback, RecoverySample } from "../types/disposition";

const props = defineProps<{
  execution?: ExecutionReadback;
  recovery?: RecoveryReadback;
  convergence?: ConvergenceReadback;
}>();

const executionStates = { queued: "待执行", running: "执行中", succeeded: "任务已结算", failed: "执行失败", unknown: "执行结果未知" };
const executionOutcomes = {
  applied_current: "回滚已应用，观测时仍有效", applied_superseded: "曾应用，观测时已被后续变更替代",
  not_applied: "回滚未应用", unknown: "无法确认是否应用", blocked: "执行被阻止",
};
const recoveryStates = { queued: "待采样", running: "采样中", completed: "采样任务已结算" };
const recoveryOutcomes = {
  recovered: "客观验证通过", not_recovered: "客观验证未通过", source_failed: "采样来源失败，恢复情况未确认",
  execution_unknown: "执行结果未知，无法确认恢复", not_executed: "回滚未执行，无法验证恢复",
};
const convergenceOutcomes = {
  recovered: "本次收敛确认恢复", observed_failure: "确认未恢复", held_uncertain: "结果不确定，等待处理",
  held_stale: "依据已过期，等待处理", held_incident_changed: "事故版本已变化", held_new_alert: "收到新告警，暂缓收敛",
};
const attemptStates = { running: "进行中", succeeded: "尝试完成", failed: "尝试失败", lease_expired: "租约到期" };

const observation = computed(() => props.execution?.result?.observation);
const receipt = computed(() => observation.value?.view.receipt);
const recoveryGroups = computed(() => {
  const recovery = props.recovery;
  if (!recovery) return [];
  return recovery.attempts.map(attempt => ({
    attempt,
    samples: recovery.samples.filter(sample => sample.attempt_id === attempt.id)
      .sort((left, right) => left.sequence - right.sequence),
  }));
});

function sampleStatus(sample: RecoverySample): string {
  if (!sample.observation) return "采样失败";
  const { http_status: status, source, value } = sample.observation;
  if (status >= 500) return "业务请求失败";
  if (value === 0) return "本条业务样本通过";
  if (source === "local-order-probe-v2" && status >= 200 && status < 300) return "订单金额不符";
  return "本条业务样本未通过";
}
</script>

<template>
  <section v-if="execution" class="disposition-card" aria-label="执行回执">
    <header>
      <h3>执行回执</h3>
      <span v-if="execution.record" class="tag">{{ executionStates[execution.record.status] }}</span>
    </header>
    <p v-if="!execution.record">尚未派发回滚。</p>
    <template v-else>
      <dl>
        <div><dt>操作 ID</dt><dd>{{ execution.record.operation_id }}</dd></div>
        <div><dt>回滚准备 ID</dt><dd>{{ execution.record.request_id }}</dd></div>
        <div><dt>派发时间</dt><dd>{{ execution.record.dispatched_at ?? "尚无派发记录" }}</dd></div>
        <div>
          <dt>执行结果</dt>
          <dd>{{ execution.result ? executionOutcomes[execution.result.outcome] : "尚无执行结论" }}</dd>
        </div>
      </dl>
      <p v-if="execution.result?.reason_code || execution.record.last_error_code">
        结果代码 <code>{{ execution.result?.reason_code ?? execution.record.last_error_code }}</code>
      </p>
      <dl v-if="receipt">
        <div><dt>回执观测时间</dt><dd>{{ observation?.observed_at }}</dd></div>
        <div><dt>观测时发布版本与修订</dt><dd>{{ receipt.current.version }} · r{{ receipt.current.revision }}</dd></div>
        <div><dt>原回滚回执</dt><dd>{{ receipt.status === "recorded" ? "已读回" : "未找到记录" }}</dd></div>
        <div v-if="receipt.command">
          <dt>回滚应用版本与修订</dt><dd>{{ receipt.command.version }} · r{{ receipt.command.revision }}</dd>
        </div>
        <div v-if="receipt.command"><dt>回执 ID</dt><dd>{{ receipt.command.id }}</dd></div>
      </dl>
      <p v-else-if="execution.result">执行结论未附发布回执。</p>
      <details v-if="execution.attempts.length">
        <summary>查看 {{ execution.attempts.length }} 次执行尝试</summary>
        <ol>
          <li v-for="attempt in execution.attempts" :key="attempt.id">
            第 {{ attempt.number }} 次 · {{ attemptStates[attempt.status] }} · {{ attempt.started_at }}
            <span v-if="attempt.finished_at">至 {{ attempt.finished_at }}</span>
            <code v-if="attempt.error_code">{{ attempt.error_code }}</code>
          </li>
        </ol>
      </details>
    </template>
  </section>

  <section v-if="recovery" class="disposition-card" aria-label="恢复验证">
    <header>
      <h3>恢复验证</h3>
      <span v-if="recovery.result" class="tag">{{ recoveryOutcomes[recovery.result.outcome] }}</span>
      <span v-else-if="recovery.record" class="tag">{{ recoveryStates[recovery.record.status] }}</span>
    </header>
    <p v-if="recovery.record">采样窗口 {{ recovery.record.window_start }} 至 {{ recovery.record.window_end }}</p>
    <p v-if="recovery.result">
      结算于 {{ recovery.result.created_at }} · <code>{{ recovery.result.reason_code }}</code>
    </p>
    <p v-if="!recoveryGroups.length">暂无已保存的采样尝试。</p>
    <p v-else>每次尝试独立采样，结论采用服务端标记的尝试。</p>
    <section v-for="{ attempt, samples } in recoveryGroups" :key="attempt.id" class="sample-group">
      <header>
        <h4>第 {{ attempt.number }} 次采样尝试 · {{ attemptStates[attempt.status] }}</h4>
        <span v-if="attempt.id === recovery.result?.attempt_id" class="tag">结算依据</span>
      </header>
      <p>{{ attempt.started_at }}<span v-if="attempt.finished_at"> 至 {{ attempt.finished_at }}</span></p>
      <p v-if="!samples.length">本次尝试尚无持久样本。</p>
      <ul v-else>
        <li v-for="sample in samples" :key="sample.sequence">
          <strong>样本 {{ sample.sequence }} · {{ sampleStatus(sample) }}</strong>
          <span v-if="sample.observation">HTTP {{ sample.observation.http_status }}</span>
          <code v-else>{{ sample.error_code }}</code>
          <small v-if="sample.observation">
            请求于 {{ sample.observation.requested_at }} · 观测于 {{ sample.observation.observed_at }}
            · {{ sample.observation.order_id ?? "无订单标识" }}
            · {{ sample.observation.source }}
          </small>
          <small v-else>{{ sample.created_at }}</small>
        </li>
      </ul>
    </section>
  </section>

  <section v-if="convergence" class="disposition-card" aria-label="事故收敛">
    <header><h3>事故收敛</h3><span class="tag">{{ convergenceOutcomes[convergence.outcome] }}</span></header>
    <dl>
      <div>
        <dt>状态与版本</dt>
        <dd>{{ statusLabels[convergence.before_status] }} v{{ convergence.before_version }}
          → {{ statusLabels[convergence.after_status] }} v{{ convergence.after_version }}</dd>
      </div>
      <div><dt>调查槽位</dt><dd>{{ convergence.slot_released ? "已释放" : "已保留" }}</dd></div>
      <div><dt>收敛时刻</dt><dd>{{ convergence.created_at }}</dd></div>
      <div><dt>收敛原因</dt><dd><code>{{ convergence.reason_code }}</code></dd></div>
    </dl>
    <details><summary>收敛内容摘要</summary><code>{{ convergence.content_sha256 }}</code></details>
  </section>
</template>

<style scoped>
.disposition-card, .sample-group {
  margin-block: 14px;
  padding: 14px;
  border: 1px solid var(--line);
  border-radius: 10px;
}
header { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
h3, h4 { margin: 0; }
.tag { color: var(--cyan); padding: 2px 8px; border-radius: 6px; background: #143639; }
dl { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr)); }
dt, small, p { color: var(--muted); }
dd { margin-inline-start: 0; }
code, dd, li { overflow-wrap: anywhere; }
.sample-group ul { list-style: none; margin: 0; padding: 0; }
.sample-group li { display: flex; flex-wrap: wrap; gap: 8px; padding: 8px 0; border-top: 1px solid var(--line); }
.sample-group small { flex-basis: 100%; }
</style>
