<script setup lang="ts">
import { onMounted,ref } from 'vue'
import { get,post } from '../api'
const agents=ref<any[]>([]),result=ref<any>(null),execute=ref(false),busy=ref(false),error=ref('')
async function load(){agents.value=(await get<{agents:any[]}>('/agents')).agents}
async function probe(){busy.value=true;error.value='';try{result.value=await post(`/agents/doubao/probe?execute=${execute.value}`,{});await load()}catch(e){error.value=(e as Error).message}finally{busy.value=false}}onMounted(load)
</script>
<template><section><div class="page-head"><div><h3>Agent 配置</h3><p>首版默认仅豆包 CLI。诊断与真实最小任务分开，不静默切换引擎。</p></div></div><div v-if="error" class="banner danger">{{error}}</div><div v-for="agent in agents" :key="agent.provider" class="card"><div class="page-head"><div><h4>{{agent.provider==='doubao'?'豆包 CLI':'Codex（P1）'}}</h4><p>{{agent.version||'尚未检测版本'}} · 最近检查 {{agent.last_check||'—'}}</p></div><span class="tag" :class="agent.status==='ready'?'success':'warning'">{{agent.status}}</span></div><p class="small">认证：{{agent.auth_status}} · 默认引擎：豆包 · 自动回退：无</p><label class="small"><input v-model="execute" type="checkbox" /> 执行消耗额度的最小真实任务及证据草稿（请先完成官方登录）</label><div style="margin-top:14px"><button class="btn-primary" :disabled="busy" @click="probe">{{busy?'检测中…':execute?'执行真实联调':'仅诊断安装与帮助'}}</button></div></div><div v-if="result" class="card"><h4>最近检测结果</h4><p>状态：<b>{{result.status}}</b> · 耗时 {{result.elapsed_seconds}} 秒</p><p class="small">下一步：{{result.next_action}}</p><p class="small muted">证据记录：{{result.evidence_path}}</p><pre v-if="result.draft" class="result-json">{{JSON.stringify(result.draft,null,2)}}</pre></div></section></template>
<style scoped>.result-json{white-space:pre-wrap;background:#f5f7f8;padding:14px;border-radius:8px;font-size:12px}</style>
