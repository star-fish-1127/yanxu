<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get, post } from '../api'
import { fmt, pct } from '../format'
import HeatmapChart from '../components/HeatmapChart.vue'

const route = useRoute()
const versions = ref<any[]>([]), versionId = ref(''), detail = ref<any>(null)
const driver = ref(''), parameter = ref(''), targetReturn = ref('0.10'), marginRequired = ref('0.20')
const fxRate = ref(''), evaluationDate = ref(''), scenario = ref('base'), heatmap = ref(false)
const result = ref<any>(null), busy = ref(false), loading = ref(false), error = ref('')
let loadSequence = 0, editSequence = 0, touchedFields = new Set<string>()
const model = computed(() => detail.value?.summary?.model || '')
const driverLabel = computed(() => model.value === 'growth' ? '净现金计入比例' : model.value === 'cyclical' ? '中周期正常化油价' : `${detail.value?.inputs?.deep?.years?.[1] || '2027E'} 派息率`)
const parameterLabel = computed(() => model.value === 'growth' ? '目标扣现金 PE' : '目标税后股息率')
function touch(field: string) { editSequence += 1; touchedFields.add(field) }

async function load() {
  versions.value = (await get<{ versions: any[] }>('/versions?status=published&limit=500')).versions
  const query = String(route.query.version || '')
  versionId.value = query || versions.value[0]?.id || ''
  if (versionId.value) await choose(false)
}

async function choose(resetEdits = true) {
  const selected = versionId.value, sequence = ++loadSequence
  if (resetEdits) touchedFields = new Set<string>()
  loading.value = true
  result.value = null
  error.value = ''
  try {
    const next = await get<any>(`/versions/${selected}`)
    if (sequence !== loadSequence || selected !== versionId.value) return
    detail.value = next
    const primary = next.inputs?.deep?.valuation?.primary || next.inputs?.valuation?.primary || {}
    if (!touchedFields.has('target')) targetReturn.value = String(next.summary?.target_return ?? 0.10)
    if (!touchedFields.has('margin')) marginRequired.value = String(next.summary?.margin_required ?? 0.20)
    if (!touchedFields.has('fx')) fxRate.value = String(next.inputs?.inputs?.fx?.value ?? '')
    if (!touchedFields.has('date')) evaluationDate.value = next.as_of
    if (next.summary?.model === 'growth') {
      if (!touchedFields.has('driver')) driver.value = String(next.inputs?.valuation?.growth?.cash_ratio ?? 1)
      if (!touchedFields.has('parameter')) parameter.value = String(primary.target_pe ?? 8)
    } else if (next.summary?.model === 'cyclical') {
      if (!touchedFields.has('driver')) driver.value = String(next.inputs?.deep?.mid_cycle?.oil_price ?? 65)
      if (!touchedFields.has('parameter')) parameter.value = String(primary.target_yield ?? 0.055)
    } else {
      const payout = (next.inputs?.deep?.drivers || []).find((row: any) => row.key === 'payout')
      if (!touchedFields.has('driver')) driver.value = String(payout?.base?.[1] ?? 0.5)
      if (!touchedFields.has('parameter')) parameter.value = String(primary.target_yield ?? 0.055)
    }
  } catch (cause) {
    if (sequence === loadSequence) error.value = (cause as Error).message
  } finally {
    if (sequence === loadSequence) loading.value = false
  }
}

async function run() {
  if (loading.value || busy.value) return
  if (!evaluationDate.value || !parameter.value || !driver.value || !targetReturn.value || !marginRequired.value) {
    error.value = '基线参数尚未完整加载，请补齐评估日和模型参数后再试算'
    return
  }
  const selected = versionId.value, sequence = loadSequence, editsAtStart = editSequence
  const payload: any = { version_id: selected, scenario: scenario.value, drivers: {}, primary: {}, mid_cycle: {},
    target_return: targetReturn.value, margin_required: marginRequired.value,
    evaluation_date: evaluationDate.value, include_heatmap: heatmap.value }
  if (fxRate.value !== '') payload.fx_rate = fxRate.value
  if (model.value === 'growth') {
    payload.primary.cash_ratio = driver.value
    payload.primary.target_pe = parameter.value
  } else if (model.value === 'cyclical') {
    payload.mid_cycle.oil_price = driver.value
    payload.primary.target_yield = parameter.value
  } else {
    payload.drivers.payout = { base: driver.value }
    payload.primary.target_yield = parameter.value
  }
  busy.value = true
  error.value = ''
  try {
    const response = await post('/simulations', payload)
    if (selected !== versionId.value || sequence !== loadSequence) return
    if (editsAtStart !== editSequence) {
      error.value = '参数已在试算期间修改；旧响应未覆盖当前表单，请使用新参数重新运行'
      return
    }
    result.value = response
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    busy.value = false
  }
}
onMounted(load)
</script>

<template>
<section>
  <div class="page-head"><div><h3>模型工作台</h3><p>后端调用原 Skill 逐格重建与 formulas 重算；试算不写回正式研究版本。</p></div></div>
  <div v-if="error" class="banner danger">{{ error }}</div>
  <div class="card"><div class="form-grid">
    <div class="form-field full"><label>正式基线版本</label><select v-model="versionId" @change="choose()"><option v-for="v in versions" :key="v.id" :value="v.id">{{ v.security_name }} · V{{ v.number }} · {{ v.as_of }} · {{ v.model_version }}</option></select></div>
    <div class="form-field"><label>{{ driverLabel }}</label><input v-model="driver" :aria-label="driverLabel" type="number" step="0.01" @input="touch('driver')" /></div>
    <div class="form-field"><label>{{ parameterLabel }}</label><input v-model="parameter" aria-label="估值参数" type="number" step="0.001" @input="touch('parameter')" /></div>
    <div class="form-field"><label>目标年化</label><input v-model="targetReturn" aria-label="试算目标年化" type="number" step="0.01" @input="touch('target')" /></div>
    <div class="form-field"><label>要求安全边际</label><input v-model="marginRequired" aria-label="试算安全边际" type="number" step="0.01" @input="touch('margin')" /></div>
    <div class="form-field"><label>HKD→CNY 汇率</label><input v-model="fxRate" aria-label="试算汇率" type="number" step="0.0001" @input="touch('fx')" /></div>
    <div class="form-field"><label>证据评估日</label><input v-model="evaluationDate" aria-label="试算评估日" type="date" @input="touch('date')" /></div>
    <div class="form-field"><label>当前试算情景</label><select v-model="scenario"><option value="bear">悲观</option><option value="base">基准</option><option value="bull">乐观</option></select></div>
    <div class="form-field"><label style="margin-top:24px"><input v-model="heatmap" type="checkbox" /> 同时计算 5×5 热力图（25 次真实重算，耗时较长）</label></div>
  </div><button class="btn-primary" :disabled="busy || loading || !versionId" @click="run">{{ busy ? '正在真实重算，请耐心等待…' : loading ? '正在读取基线参数…' : '运行三情景试算' }}</button></div>
  <template v-if="result">
    <div class="grid-3"><div v-for="s in ['bear','base','bull']" :key="s" class="card"><h4>{{ s === 'bear' ? '悲观' : s === 'base' ? '基准' : '乐观' }}</h4><div class="metric-label">主锚</div><div class="metric-value">{{ fmt(result.scenarios[s]?.anchor) }} HKD</div><p>基准年化 {{ pct(result.scenarios[s]?.irr) }}</p><p>最高买入价 {{ fmt(result.scenarios[s]?.max_price) }} HKD</p><p>悲观累计 {{ pct(result.scenarios[s]?.bear_return) }}</p><p class="small muted">{{ result.scenarios[s]?.blocking_reasons?.join('；') }}</p></div></div>
    <div v-if="result.heatmap?.values?.length" class="card"><h4>5×5 敏感性分析</h4><HeatmapChart :heatmap="result.heatmap"/><div class="table-wrap"><table class="data-table heatmap"><thead><tr><th>参数 \ 驱动</th><th v-for="x in result.heatmap.x" :key="x">{{ Number(x).toFixed(3) }}</th></tr></thead><tbody><tr v-for="(row,y) in result.heatmap.values" :key="y"><th>{{ Number(result.heatmap.y[y]).toFixed(4) }}</th><td v-for="(v,x) in row" :key="x">{{ fmt(v) }}</td></tr></tbody></table></div><p class="small muted">{{ result.heatmap.note }}</p></div>
    <div class="banner">试算 ID <span class="code">{{ result.id }}</span> 已保存，未覆盖正式版本。<br>实际生效：目标 {{ pct(result.effective_inputs?.target_return) }} · 安全边际 {{ pct(result.effective_inputs?.margin_required) }} · 评估日 {{ result.effective_inputs?.evaluation_date }} · 汇率 {{ result.effective_inputs?.fx_rate }}</div>
  </template>
</section>
</template>
