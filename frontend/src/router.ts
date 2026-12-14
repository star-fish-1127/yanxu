import { createRouter, createWebHistory } from 'vue-router'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: () => import('./views/PoolView.vue') },
    { path: '/signals', component: () => import('./views/SignalsView.vue') },
    { path: '/compare', component: () => import('./views/CompareView.vue') },
    { path: '/lab', component: () => import('./views/ValuationLab.vue') },
    { path: '/archives', component: () => import('./views/ArchivesView.vue') },
    { path: '/research/:id', component: () => import('./views/ResearchDetail.vue') },
    { path: '/model', component: () => import('./views/ModelWorkbench.vue') },
    { path: '/glossary', component: () => import('./views/GlossaryView.vue') },
    { path: '/finance', component: () => import('./views/FinanceView.vue') },
    { path: '/new', component: () => import('./views/NewResearch.vue') },
    { path: '/agents', component: () => import('./views/AgentsView.vue') },
    { path: '/tasks', component: () => import('./views/TasksView.vue') },
  ],
})
