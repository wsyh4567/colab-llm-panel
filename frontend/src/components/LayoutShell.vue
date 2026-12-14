<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import {
  ChatbubblesOutline,
  ChevronBackOutline,
  ChevronForwardOutline,
  CopyOutline,
  CubeOutline,
  HardwareChipOutline,
  KeyOutline,
  LanguageOutline,
  MoonOutline,
  OpenOutline,
  PeopleOutline,
  ReceiptOutline,
  RefreshOutline,
  SpeedometerOutline,
  SunnyOutline,
  TerminalOutline,
} from '@vicons/ionicons5'
import {
  accounts,
  apiBaseUrl,
  apiKeys,
  authenticatedAccounts,
  busy,
  fetchStatus,
  initStore,
  instances,
  isDark,
  loading,
  needsAdminToken,
  phaseMeta,
  requireApiKey,
  runningInstances,
  snapshot,
  state,
  toggleTheme,
  unlockWithToken,
} from '../store'
import { locale, t, toggleLocale } from '../i18n'

const route = useRoute()
const router = useRouter()
const message = useMessage()

const collapsed = ref(false)
const adminTokenInput = ref('')

const isStandaloneChat = computed(
  () => route.name === 'chat' && route.query.standalone === '1'
)

const activeKey = computed(() => String(route.name || 'overview'))
const enabledKeysCount = computed(() => apiKeys.value.filter((k) => k.enabled).length)

interface NavItem {
  key: string
  label: string
  icon: any
  badge?: string
  badgeTone?: 'ok' | 'warn' | 'neutral'
}

const primaryNav = computed<NavItem[]>(() => {
  const zh = locale.value === 'zh'
  const cuText =
    state.value?.cu_balance !== null && state.value?.cu_balance !== undefined
      ? `${Math.round(state.value.cu_balance)} CU`
      : zh
        ? '未登录'
        : 'Sign in'

  return [
    {
      key: 'overview',
      label: zh ? '数据总览' : 'Overview',
      icon: SpeedometerOutline,
    },
    {
      key: 'deploy',
      label: zh ? '模型实例' : 'Models',
      icon: CubeOutline,
      badge: `${runningInstances.value.length}/${instances.value.length}`,
      badgeTone: runningInstances.value.length > 0 ? 'ok' : 'neutral',
    },
    {
      key: 'accounts',
      label: zh ? '算力账号' : 'Accounts',
      icon: PeopleOutline,
      badge: cuText,
      badgeTone: authenticatedAccounts.value.length > 0 ? 'neutral' : 'warn',
    },
    {
      key: 'keys',
      label: zh ? 'API 网关' : 'API Gateway',
      icon: KeyOutline,
      badge: requireApiKey.value ? `${enabledKeysCount.value} Key` : zh ? '开放' : 'Open',
      badgeTone: requireApiKey.value ? 'ok' : 'neutral',
    },
    {
      key: 'usage',
      label: zh ? '使用记录' : 'Usage Logs',
      icon: ReceiptOutline,
    },
  ]
})

const toolsNav = computed<NavItem[]>(() => {
  const zh = locale.value === 'zh'
  return [
    {
      key: 'logs',
      label: zh ? '实时终端' : 'Logs & GPU',
      icon: TerminalOutline,
    },
    {
      key: 'chat',
      label: zh ? '对话工作台' : 'Playground',
      icon: ChatbubblesOutline,
    },
  ]
})

const pageMeta = computed(() => {
  const zh = locale.value === 'zh'
  const map: Record<string, { title: string; subtitle: string }> = {
    overview: {
      title: zh ? '数据总览' : 'Overview',
      subtitle: zh
        ? '实时监控网关流量、Token 吞吐、响应延迟与云端节点健康度'
        : 'Real-time gateway traffic, token throughput, latency & GPU health',
    },
    deploy: {
      title: zh ? '模型实例' : 'Models & GPUs',
      subtitle: zh
        ? '管理多模型实例部署、云端 GPU 规格切换与定时启停计划'
        : 'Deploy multiple GGUF models, switch GPU tiers & configure schedules',
    },
    accounts: {
      title: zh ? '算力账号' : 'Colab Accounts',
      subtitle: zh
        ? '多账号 OAuth2 隔离登录、计算单元额度汇总与可用 GPU 检测'
        : 'Isolated multi-account OAuth2 credentials, CU quotas & GPU eligibility',
    },
    keys: {
      title: zh ? 'API 网关' : 'API Gateway & Keys',
      subtitle: zh
        ? 'OpenAI / Anthropic / Gemini 统一鉴权策略、API 密钥管理与接入示例'
        : 'OpenAI / Anthropic / Gemini auth policies, API keys & SDK integration',
    },
    usage: {
      title: zh ? '使用记录' : 'Usage Logs',
      subtitle: zh
        ? '按时间、协议、模型与 API 密钥筛选调用明细，支持异常排查、排行统计与 CSV 导出'
        : 'Filter request logs by time, protocol, model & API key with rankings and CSV export',
    },
    logs: {
      title: zh ? '实时终端' : 'Logs & Telemetry',
      subtitle: zh
        ? '实时 SSE 部署控制日志流与远端 GPU 显存 / llama-server 遥测'
        : 'Live SSE control logs & remote GPU VRAM / llama-server telemetry',
    },
    chat: {
      title: zh ? '对话工作台' : 'Chat Playground',
      subtitle: zh
        ? '多模型流式对话调试、深度思考折叠与采样参数实时微调'
        : 'Multi-model streaming playground with reasoning view & sampling controls',
    },
  }
  return map[activeKey.value] || map.overview
})

const statusDotClass = computed(() => {
  const p = state.value?.phase || 'idle'
  if (p === 'running') return 'online'
  if (p === 'deploying' || p === 'starting') return 'busy'
  if (p === 'paused' || p === 'stopping') return 'warn'
  if (p === 'error') return 'error'
  return 'idle'
})

function navigate(key: string) {
  router.push({ name: key })
}

function openStandaloneChat() {
  window.open('/chat?standalone=1', '_blank', 'noopener,noreferrer')
}

async function copyBaseUrl() {
  try {
    await navigator.clipboard.writeText(apiBaseUrl.value)
    message.success(t('common.copied', { label: 'Base URL' }))
  } catch {
    message.info(apiBaseUrl.value)
  }
}

async function handleRefresh() {
  try {
    await fetchStatus(true, false)
    message.success(t('layout.refreshed'))
  } catch (err: any) {
    message.error(err.message || t('layout.refreshFail'))
  }
}

async function handleUnlock() {
  try {
    await unlockWithToken(adminTokenInput.value)
    if (!needsAdminToken.value) {
      message.success(t('layout.unlocked'))
    } else {
      message.error(t('layout.invalidToken'))
    }
  } catch (err: any) {
    message.error(err.message || t('layout.invalidToken'))
  }
}

onMounted(() => {
  initStore()
})
</script>

<template>
  <!-- Admin Token Lock Screen -->
  <div v-if="needsAdminToken" class="lock-wrap">
    <div class="v-surface v-surface-pad lock-card">
      <div class="lock-brand">
        <div class="brand-emblem">
          <n-icon :size="17"><HardwareChipOutline /></n-icon>
        </div>
        <div>
          <div class="lock-title">{{ t('layout.lockTitle') }}</div>
          <div class="lock-desc">{{ t('layout.lockDesc') }}</div>
        </div>
      </div>
      <n-space vertical :size="12" style="margin-top: 18px">
        <n-input
          v-model:value="adminTokenInput"
          type="password"
          show-password-on="click"
          :placeholder="t('layout.lockPlaceholder')"
          @keyup.enter="handleUnlock"
        />
        <n-button type="primary" block @click="handleUnlock">{{ t('layout.lockSubmit') }}</n-button>
      </n-space>
    </div>
  </div>

  <!-- Standalone Fullscreen Chat Mode (/chat?standalone=1) -->
  <div v-else-if="isStandaloneChat" style="height: 100vh; display: flex; flex-direction: column">
    <router-view />
  </div>

  <!-- Main Vercel / Linear Precision Shell -->
  <div v-else class="app-shell">
    <!-- Left Navigation Rail -->
    <aside class="app-sider" :class="{ collapsed }">
      <div class="sider-header">
        <button class="brand-btn" @click="navigate('overview')">
          <span class="brand-emblem">
            <n-icon :size="16"><HardwareChipOutline /></n-icon>
          </span>
          <span v-if="!collapsed" class="brand-text">
            <span class="brand-name">Colab LLM</span>
            <span class="brand-ver mono">v2.1</span>
          </span>
        </button>

        <button
          class="icon-ghost-btn collapse-btn"
          :title="collapsed ? (locale === 'zh' ? '展开导航' : 'Expand') : (locale === 'zh' ? '收起导航' : 'Collapse')"
          @click="collapsed = !collapsed"
        >
          <n-icon :size="15">
            <ChevronForwardOutline v-if="collapsed" />
            <ChevronBackOutline v-else />
          </n-icon>
        </button>
      </div>

      <nav class="sider-nav">
        <div v-if="!collapsed" class="nav-section-label">
          {{ locale === 'zh' ? '核心控制' : 'WORKSPACE' }}
        </div>
        <button
          v-for="item in primaryNav"
          :key="item.key"
          class="nav-item"
          :class="{ active: activeKey === item.key }"
          :title="collapsed ? item.label : undefined"
          @click="navigate(item.key)"
        >
          <span class="nav-item-left">
            <n-icon :size="17" class="nav-icon"><component :is="item.icon" /></n-icon>
            <span v-if="!collapsed" class="nav-label">{{ item.label }}</span>
          </span>
          <span
            v-if="!collapsed && item.badge"
            class="nav-badge tabular"
            :class="item.badgeTone || 'neutral'"
          >
            {{ item.badge }}
          </span>
        </button>

        <div class="nav-divider" />

        <div v-if="!collapsed" class="nav-section-label">
          {{ locale === 'zh' ? '运维与调试' : 'OPERATIONS' }}
        </div>
        <button
          v-for="item in toolsNav"
          :key="item.key"
          class="nav-item"
          :class="{ active: activeKey === item.key }"
          :title="collapsed ? item.label : undefined"
          @click="navigate(item.key)"
        >
          <span class="nav-item-left">
            <n-icon :size="17" class="nav-icon"><component :is="item.icon" /></n-icon>
            <span v-if="!collapsed" class="nav-label">{{ item.label }}</span>
          </span>
        </button>
      </nav>

      <!-- Bottom Compute Status Widget -->
      <div class="sider-footer">
        <div v-if="!collapsed && state" class="compute-mini" @click="navigate('accounts')">
          <div class="compute-mini-top">
            <span class="compute-mini-status">
              <span class="status-dot" :class="statusDotClass" />
              <span>{{ state.active_gpu || phaseMeta.label }}</span>
            </span>
            <span class="compute-mini-acc tabular">
              {{ authenticatedAccounts.length }}/{{ accounts.length }}
            </span>
          </div>
          <div class="compute-mini-bal tabular">
            <strong>
              {{
                state.cu_balance !== null && state.cu_balance !== undefined
                  ? `${state.cu_balance.toFixed(1)} CU`
                  : '-- CU'
              }}
            </strong>
            <span>{{ (state.cu_rate || 0).toFixed(2) }} {{ t('common.cuPerHr') }}</span>
          </div>
        </div>

        <button
          class="standalone-btn"
          :title="t('layout.openChat')"
          @click="openStandaloneChat"
        >
          <n-icon :size="15"><OpenOutline /></n-icon>
          <span v-if="!collapsed">{{ t('layout.openChat') }}</span>
        </button>

        <div v-if="!collapsed" class="sider-ports mono">
          :{{ snapshot?.ports.admin_port || 18091 }} · API :{{ snapshot?.ports.api_port || 18092 }}
        </div>
      </div>
    </aside>

    <!-- Main Right Column -->
    <div class="app-main">
      <!-- Ultra-Clean 54px Topbar -->
      <header class="app-topbar">
        <div class="topbar-left">
          <h1 class="topbar-title">{{ pageMeta.title }}</h1>
          <span class="topbar-sep">/</span>
          <span class="topbar-sub">{{ pageMeta.subtitle }}</span>
        </div>

        <div class="topbar-right">
          <button
            class="gateway-pill mono"
            :title="locale === 'zh' ? '点击复制 OpenAI Base URL' : 'Copy OpenAI Base URL'"
            @click="copyBaseUrl"
          >
            <span class="status-dot" :class="runningInstances.length > 0 ? 'online' : 'idle'" />
            <span class="gateway-pill-url">{{ apiBaseUrl }}</span>
            <n-icon :size="13" style="opacity: 0.6"><CopyOutline /></n-icon>
          </button>

          <button
            class="icon-ghost-btn lang-btn"
            :title="t('layout.langToggle')"
            @click="toggleLocale"
          >
            <n-icon :size="15"><LanguageOutline /></n-icon>
            <span>{{ locale === 'zh' ? '中文' : 'EN' }}</span>
          </button>

          <button
            class="icon-ghost-btn"
            :disabled="busy"
            :title="t('layout.refresh')"
            @click="handleRefresh"
          >
            <n-icon :size="16"><RefreshOutline /></n-icon>
          </button>

          <button
            class="icon-ghost-btn"
            :title="t('layout.themeToggle')"
            @click="toggleTheme"
          >
            <n-icon :size="16">
              <SunnyOutline v-if="isDark" />
              <MoonOutline v-else />
            </n-icon>
          </button>
        </div>
      </header>

      <!-- Scrollable Viewport -->
      <main class="app-content" :class="{ 'is-chat': route.name === 'chat' }">
        <div v-if="loading" class="loading-center">
          <n-spin size="medium" />
        </div>
        <div v-else :class="route.name === 'chat' ? 'chat-viewport' : 'page-container'">
          <router-view />
        </div>
      </main>
    </div>
  </div>
</template>

<style scoped>
.lock-wrap {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: var(--bg-canvas);
}

.lock-card {
  width: 100%;
  max-width: 400px;
}

.lock-brand {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.lock-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.lock-desc {
  font-size: 12.5px;
  color: var(--text-secondary);
  margin-top: 3px;
  line-height: 1.5;
}

.app-shell {
  display: flex;
  height: 100vh;
  width: 100vw;
  overflow: hidden;
  background: var(--bg-canvas);
}

/* Sidebar */
.app-sider {
  width: 244px;
  flex-shrink: 0;
  background: var(--bg-sider);
  border-right: 1px solid var(--border-hairline);
  display: flex;
  flex-direction: column;
  transition: width 0.18s cubic-bezier(0.2, 0.8, 0.2, 1);
  user-select: none;
}

.app-sider.collapsed {
  width: 64px;
}

.sider-header {
  height: 54px;
  padding: 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  border-bottom: 1px solid var(--border-hairline);
  flex-shrink: 0;
}

.app-sider.collapsed .sider-header {
  justify-content: center;
  padding: 0 8px;
}

.brand-btn {
  display: flex;
  align-items: center;
  gap: 10px;
  border: none;
  background: transparent;
  padding: 4px;
  border-radius: 8px;
  cursor: pointer;
  color: var(--text-primary);
  min-width: 0;
}

.app-sider.collapsed .brand-btn {
  display: none;
}

.brand-emblem {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: var(--accent-primary);
  color: var(--accent-primary-text);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.brand-text {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.brand-name {
  font-size: 14px;
  font-weight: 700;
  letter-spacing: -0.02em;
  white-space: nowrap;
}

.brand-ver {
  font-size: 10.5px;
  font-weight: 500;
  padding: 1px 5px;
  border-radius: 5px;
  background: var(--bg-hover);
  color: var(--text-secondary);
  border: 1px solid var(--border-hairline);
}

/* Navigation items */
.sider-nav {
  flex: 1;
  padding: 12px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  overflow-y: auto;
}

.nav-section-label {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--text-muted);
  padding: 6px 10px 4px;
}

.nav-divider {
  height: 1px;
  background: var(--border-hairline);
  margin: 10px 6px;
}

.nav-item {
  width: 100%;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  padding: 8px 10px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}

.app-sider.collapsed .nav-item {
  justify-content: center;
  padding: 9px 0;
}

.nav-item:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.nav-item.active {
  background: var(--bg-surface);
  color: var(--text-primary);
  font-weight: 600;
  border-color: var(--border-hairline);
  box-shadow: var(--shadow-card);
}

.nav-item-left {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.nav-icon {
  opacity: 0.72;
  flex-shrink: 0;
}

.nav-item.active .nav-icon {
  opacity: 1;
  color: var(--text-primary);
}

.nav-label {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.nav-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 5px;
  flex-shrink: 0;
}

.nav-badge.neutral {
  background: var(--bg-hover);
  color: var(--text-secondary);
}

.nav-badge.ok {
  background: var(--status-ok-soft);
  color: var(--status-ok);
}

.nav-badge.warn {
  background: var(--status-warn-soft);
  color: var(--status-warn);
}

/* Sidebar footer */
.sider-footer {
  padding: 10px;
  border-top: 1px solid var(--border-hairline);
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex-shrink: 0;
}

.compute-mini {
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  border-radius: 9px;
  padding: 10px 11px;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.compute-mini:hover {
  border-color: var(--border-strong);
}

.compute-mini-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--text-secondary);
}

.compute-mini-status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
}

.compute-mini-acc {
  font-size: 11px;
  color: var(--text-muted);
}

.compute-mini-bal {
  margin-top: 6px;
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-muted);
}

.compute-mini-bal strong {
  font-size: 14px;
  font-weight: 700;
  color: var(--text-primary);
  letter-spacing: -0.02em;
}

.standalone-btn {
  width: 100%;
  border: 1px solid var(--border-hairline);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  padding: 7px 10px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}

.standalone-btn:hover {
  color: var(--text-primary);
  border-color: var(--border-strong);
}

.sider-ports {
  font-size: 10.5px;
  color: var(--text-muted);
  text-align: center;
  letter-spacing: 0.01em;
}

/* Right Column */
.app-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  height: 100vh;
  overflow: hidden;
}

.app-topbar {
  height: 54px;
  flex-shrink: 0;
  padding: 0 24px;
  background: var(--bg-canvas);
  border-bottom: 1px solid var(--border-hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.topbar-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.topbar-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--text-primary);
  white-space: nowrap;
}

.topbar-sep {
  color: var(--border-strong);
  font-size: 13px;
}

.topbar-sub {
  font-size: 12.5px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (max-width: 900px) {
  .topbar-sep,
  .topbar-sub {
    display: none;
  }
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.gateway-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 10px;
  border-radius: 7px;
  font-size: 11.5px;
  color: var(--text-secondary);
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  cursor: pointer;
  transition: border-color 0.14s ease, color 0.14s ease;
}

.gateway-pill:hover {
  border-color: var(--border-strong);
  color: var(--text-primary);
}

@media (max-width: 720px) {
  .gateway-pill {
    display: none;
  }
}

.icon-ghost-btn {
  height: 30px;
  min-width: 30px;
  padding: 0 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.icon-ghost-btn:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.icon-ghost-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

/* Content viewport */
.app-content {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
}

.app-content.is-chat {
  overflow: hidden;
}

.page-container {
  max-width: 1440px;
  margin: 0 auto;
  padding: 20px 24px 32px;
}

.chat-viewport {
  height: 100%;
  width: 100%;
}

.loading-center {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 96px 0;
}
</style>
