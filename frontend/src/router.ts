import { createRouter, createWebHistory } from 'vue-router'
import OverviewView from './views/OverviewView.vue'
import AccountsView from './views/AccountsView.vue'
import DeployView from './views/DeployView.vue'
import ApiKeysView from './views/ApiKeysView.vue'
import UsageView from './views/UsageView.vue'
import LogsView from './views/LogsView.vue'
import ChatView from './views/ChatView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: OverviewView, meta: { titleKey: 'nav.overview' } },
    { path: '/accounts', name: 'accounts', component: AccountsView, meta: { titleKey: 'nav.accounts' } },
    { path: '/deploy', name: 'deploy', component: DeployView, meta: { titleKey: 'nav.deploy' } },
    { path: '/keys', name: 'keys', component: ApiKeysView, meta: { titleKey: 'nav.keys' } },
    { path: '/usage', name: 'usage', component: UsageView, meta: { titleKey: 'nav.usage' } },
    { path: '/logs', name: 'logs', component: LogsView, meta: { titleKey: 'nav.logs' } },
    { path: '/chat', name: 'chat', component: ChatView, meta: { titleKey: 'nav.chat' } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
