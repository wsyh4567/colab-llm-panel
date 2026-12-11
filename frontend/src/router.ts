import { createRouter, createWebHistory } from 'vue-router'
import OverviewView from './views/OverviewView.vue'
import DeployView from './views/DeployView.vue'
import LogsView from './views/LogsView.vue'
import ChatView from './views/ChatView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: OverviewView, meta: { title: '控制台总览' } },
    { path: '/deploy', name: 'deploy', component: DeployView, meta: { title: 'GPU 与模型部署' } },
    { path: '/logs', name: 'logs', component: LogsView, meta: { title: '实时日志终端' } },
    { path: '/chat', name: 'chat', component: ChatView, meta: { title: '独立对话工作台' } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
