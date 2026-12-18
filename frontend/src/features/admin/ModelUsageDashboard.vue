<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import type { ModelUsageDashboard } from '../../api/contracts'

type UsageController = InstanceType<typeof globalThis.AbortController>

const props = defineProps<{
  load: (days: number, signal: UsageController['signal']) => Promise<ModelUsageDashboard>
}>()

const ranges = [7, 30, 90] as const
const days = ref<(typeof ranges)[number]>(7)
const report = ref<ModelUsageDashboard | null>(null)
const loading = ref(false)
const error = ref(false)
let active: UsageController | null = null

const number = new Intl.NumberFormat('zh-CN')
const dateTime = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
})
const format = (value: number | null | undefined) => value == null ? '—' : number.format(value)
const coverage = computed(() => {
  if (!report.value?.calls) return '—'
  return `${Math.round((1 - report.value.incomplete_calls / report.value.calls) * 100)}%`
})
const stats = computed(() => [
  { label: '输入 Token', value: format(report.value?.input_tokens), note: '已上报的提示与上下文', tone: 'blue' },
  { label: '输出 Token', value: format(report.value?.output_tokens), note: '已上报的模型输出', tone: 'teal' },
  { label: '总 Token', value: format(report.value?.total_tokens), note: '仅合计可确认的总用量', tone: 'violet' },
  { label: '用量上报覆盖率', value: coverage, note: report.value?.calls
    ? `${format(report.value.incomplete_calls)} 次调用未完整上报`
    : '暂无可计算覆盖率的调用', tone: 'amber' },
])
const maxTokens = computed(() => Math.max(1, ...(report.value?.models ?? []).map(row => row.total_tokens ?? 0)))

async function refresh() {
  active?.abort()
  const request = new globalThis.AbortController()
  active = request
  loading.value = true
  error.value = false
  report.value = null
  try {
    const data = await props.load(days.value, request.signal)
    if (!request.signal.aborted) report.value = data
  } catch {
    if (!request.signal.aborted) error.value = true
  } finally {
    if (active === request) loading.value = false
  }
}
watch(days, refresh, { immediate: true })
onBeforeUnmount(() => active?.abort())
</script>

<template>
  <section class="admin-stage model-usage" aria-labelledby="model-usage-heading">
    <div class="model-usage__intro">
      <div>
        <p class="eyebrow">MODEL OBSERVABILITY</p>
        <h1 id="model-usage-heading">模型 Token 用量</h1>
        <p>按模型查看客服调用及已上报的 Token 用量。</p>
      </div>
      <div class="model-usage__controls">
        <div class="model-usage__period" role="group" aria-label="统计时间范围">
          <button v-for="range in ranges" :key="range" type="button"
            :aria-pressed="days === range" @click="days = range">近 {{ range }} 天</button>
        </div>
        <button type="button" class="send send--secondary" :disabled="loading"
          @click="refresh">{{ loading ? '读取中…' : '刷新' }}</button>
      </div>
    </div>

    <p v-if="error" class="model-usage__status" role="alert">暂时无法读取模型用量。请重试。</p>
    <p v-if="loading" class="model-usage__status" role="status">正在读取模型用量…</p>
    <template v-if="report">
      <div class="model-usage__metrics" aria-label="Token 用量总览">
        <article v-for="stat in stats" :key="stat.label" class="model-usage__metric" :data-tone="stat.tone">
          <span>{{ stat.label }}</span><strong>{{ stat.value }}</strong><small>{{ stat.note }}</small>
        </article>
      </div>
      <section class="model-usage__card" aria-labelledby="model-usage-table-heading">
        <header class="model-usage__card-head">
          <div><h2 id="model-usage-table-heading">按模型拆分</h2><span>{{ format(report.calls) }} 次逻辑调用 · {{ report.models.length }} 个分组</span></div>
          <time :datetime="report.until">{{ dateTime.format(new Date(report.since)) }} 至 {{ dateTime.format(new Date(report.until)) }}</time>
        </header>
        <p v-if="!report.models.length" class="model-usage__empty">此时段暂无模型用量记录。历史数据不会自动补算。</p>
        <div v-else class="model-usage__table" tabindex="0" role="region" aria-label="按模型查看 Token 统计">
          <table>
            <thead><tr><th scope="col">模型</th><th scope="col">调用</th><th scope="col">输入 Token</th>
              <th scope="col">输出 Token</th><th scope="col">总 Token</th><th scope="col">未完整上报</th></tr></thead>
            <tbody>
              <tr v-for="row in report.models" :key="row.model ?? '__unknown__'">
                <th scope="row"><span>{{ row.model ?? '模型未知' }}</span>
                  <span v-if="row.total_tokens !== null" class="model-usage__track" aria-hidden="true">
                    <span :style="{ width: `${100 * row.total_tokens / maxTokens}%` }"></span>
                  </span>
                </th>
                <td>{{ format(row.calls) }}</td><td>{{ format(row.input_tokens) }}</td>
                <td>{{ format(row.output_tokens) }}</td><td>{{ format(row.total_tokens) }}</td>
                <td :class="{ 'model-usage__partial': row.incomplete_calls > 0 }">{{ format(row.incomplete_calls) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
    <p class="model-usage__footnote">“—”表示未上报，不是 0。调用数指系统发起的逻辑调用，不含无法观测的供应商重试。仅统计已接入的对话类模型，不含 Embedding、重排或费用。</p>
  </section>
</template>

<style scoped>
.model-usage { display: grid; gap: 22px; }
.model-usage__intro, .model-usage__card-head { display: flex; align-items: flex-end; justify-content: space-between; gap: 20px; flex-wrap: wrap; }
.model-usage__intro h1 { margin: 6px 0; }
.model-usage__intro p:not(.eyebrow) { margin-bottom: 0; color: var(--muted); }
.model-usage__controls, .model-usage__period { display: flex; gap: 5px; align-items: center; flex-wrap: wrap; }
.model-usage__controls { gap: 10px; }
.model-usage__period { padding: 4px; background: #edf3f8; border: 1px solid var(--line-strong); border-radius: 8px; }
.model-usage__period button { border: 0; border-radius: 5px; padding: 7px 10px; background: transparent; color: var(--slate-700); font: inherit; font-size: .8rem; cursor: pointer; }
.model-usage__period button[aria-pressed='true'] { background: #fff; color: var(--blue-700); font-weight: 700; box-shadow: 0 2px 4px #1f475e18; }
.model-usage button:focus-visible, .model-usage__table:focus-visible { outline: 2px solid var(--blue-700); outline-offset: 3px; }
.model-usage__metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.model-usage__metric, .model-usage__card { background: #fff; border: 1px solid var(--line-strong); border-radius: 10px; box-shadow: 0 12px 30px #1b3d550b; }
.model-usage__metric { display: grid; gap: 8px; border-top: 3px solid #3676aa; padding: 16px; min-width: 0; }
.model-usage__metric[data-tone=teal] { border-top-color: #14827b; }.model-usage__metric[data-tone=violet] { border-top-color: #6558a4; }.model-usage__metric[data-tone=amber] { border-top-color: #ae7118; }
.model-usage__metric span { font-size: .83rem; font-weight: 650; color: var(--slate-700); }
.model-usage__metric strong { color: var(--slate-950); font: 650 clamp(1.2rem, 3vw, 1.9rem) var(--font-mono); overflow-wrap: anywhere; }
.model-usage__metric small, .model-usage__card-head span, .model-usage__card-head time, .model-usage__footnote { color: var(--muted); font-size: .78rem; line-height: 1.5; }
.model-usage__card-head { padding: 18px; border-bottom: 1px solid var(--line-strong); }
.model-usage__card-head h2 { margin: 0 0 5px; font-size: 1rem; color: var(--slate-950); }
.model-usage__table { overflow: auto; }
.model-usage__table table { width: 100%; min-width: 620px; border-collapse: collapse; font-variant-numeric: tabular-nums; }
.model-usage__table th, .model-usage__table td { padding: 12px 16px; text-align: right; border-bottom: 1px solid #eef2f6; white-space: nowrap; }
.model-usage__table th:first-child { text-align: left; min-width: 155px; white-space: normal; overflow-wrap: anywhere; }
.model-usage__table thead { background: #f6f9fc; color: var(--muted); font-size: .77rem; }
.model-usage__table tbody { color: var(--slate-950); font-size: .87rem; }
.model-usage__track { display: block; width: min(8rem, 100%); height: 4px; margin-top: 5px; background: #edf3f8; border-radius: 3px; }
.model-usage__track > span { display: block; height: 100%; border-radius: inherit; background: #3676aa; }
.model-usage__partial { color: #8a5419; font-weight: 650; }
.model-usage__empty, .model-usage__status { margin: 0; padding: 20px; color: var(--slate-700); }
.model-usage__status[role=alert] { color: #8c2928; background: #fff3f2; }
.model-usage__footnote { margin: 0; }
@media (max-width: 760px) { .model-usage__metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
