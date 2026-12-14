<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { get } from '../api'
type Signal={security_name:string;ticker:string;version_id:string;as_of:string;evaluation_as_of?:string;quote_at?:string;rule:string;threshold:string;observed:string;result:string;reason:string}
const rows=ref<Signal[]>([]),error=ref(''),demo=ref(false)
const names:Record<string,string>={price_to_line:'价格触线',target_return:'目标年化',fundamental:'基本面',evidence:'证据质量',model:'模型适用',qualified:'综合资格'}
async function load(){try{rows.value=(await get<{signals:Signal[]}>(`/signals?include_demo=${demo.value}`)).signals}catch(e){error.value=(e as Error).message}}onMounted(load)
</script>
<template><section><div class="page-head"><div><h3>信号与风险阻断</h3><p>非投资建议。价格、基本面、证据、模型和目标回报分开判断。</p></div><label class="small"><input v-model="demo" type="checkbox" @change="load" /> 显示演示</label></div><div v-if="error" class="banner danger">{{error}}</div><div class="card table-wrap"><table class="data-table"><thead><tr><th>标的</th><th>研究日 / 评估日</th><th>规则</th><th>阈值</th><th>结果</th><th>解释</th><th>研究</th></tr></thead><tbody><tr v-for="(row,i) in rows" :key="i"><td><b>{{row.security_name}}</b><br><span class="muted small">{{row.ticker}}</span></td><td>{{row.as_of}}<br><span class="small muted">{{row.evaluation_as_of||row.as_of}}</span></td><td>{{names[row.rule]||row.rule}}</td><td class="small">{{row.threshold}}</td><td><span class="tag" :class="row.result==='pass'?'success':'danger'">{{row.result==='pass'?'通过':'阻断'}}</span></td><td class="small">{{row.reason}}</td><td><router-link class="link" :to="`/research/${row.version_id}`">查看</router-link></td></tr></tbody></table><div v-if="!rows.length" class="empty">暂无信号</div></div></section></template>
