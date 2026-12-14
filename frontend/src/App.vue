<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
const router = useRouter()
const query = ref('')
const nav = [
  ['/', '股票池', '▥'], ['/signals', '信号与对比', '⌁'], ['/lab', '估值实验室', '◒'],
  ['/model', '模型工作台', '⚙'], ['/archives', '研究档案', '▤'], ['/finance', '财务事实', '∑'], ['/glossary', '研究术语', '◇'],
]
function search() { if (query.value.trim()) router.push({ path: '/new', query: { q: query.value.trim() } }) }
</script>
<template>
  <div class="shell">
    <aside class="sidebar">
      <div class="brand"><span class="brand-mark">研</span><div><h1>研序</h1><p>港股研究工作台</p></div></div>
      <div class="section-label">投研中枢</div>
      <router-link v-for="item in nav" :key="item[0]" :to="item[0]" class="nav-item" :class="{active: item[0] === '/' ? $route.path === '/' : $route.path.startsWith(item[0])}"><span>{{ item[2] }}</span>{{ item[1] }}</router-link>
      <div class="section-label">工具与系统</div>
      <router-link to="/new" class="nav-item"><span>＋</span>新建研究</router-link>
      <router-link to="/agents" class="nav-item"><span>⚡</span>Agent 配置</router-link>
      <router-link to="/tasks" class="nav-item"><span>☷</span>任务中心</router-link>
      <div class="sidebar-foot"><p class="eyebrow">本地研究环境</p><p>FastAPI · PostgreSQL</p><p>Vue 3 · V1.0</p></div>
    </aside>
    <main class="main">
      <header class="topbar"><div><span class="brand-line">YANXU RESEARCH</span><h2>{{ $route.meta.title || '个人投资研究与决策系统' }}</h2></div><div class="top-actions"><div class="global-search"><span>⌕</span><input v-model="query" aria-label="全局证券搜索" placeholder="搜索代码 / 公司名称" @keyup.enter="search" /></div><button class="btn-primary" @click="router.push('/new')">＋ 新建研究</button></div></header>
      <div class="content"><router-view /></div>
    </main>
  </div>
</template>
