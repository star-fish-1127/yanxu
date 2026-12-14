<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { get } from '../api'
type Term={term:string;definition:string}
const terms=ref<Term[]>([]),q=ref(''),error=ref('')
async function load(){try{terms.value=(await get<{terms:Term[]}>(`/glossary?q=${encodeURIComponent(q.value)}`)).terms}catch(e){error.value=(e as Error).message}}onMounted(load)
</script>
<template><section><div class="page-head"><div><h3>研究术语</h3><p>先核对计算口径，再阅读估值与回报。全部定义由后端提供。</p></div><input v-model="q" class="input" placeholder="搜索术语或定义" @keyup.enter="load" /></div><div v-if="error" class="banner danger">{{error}}</div><div class="grid-2"><div v-for="item in terms" :key="item.term" class="card"><h4>{{item.term}}</h4><p class="small muted" style="line-height:1.8;margin:0">{{item.definition}}</p></div></div><div v-if="!terms.length" class="card empty">没有匹配术语</div></section></template>
