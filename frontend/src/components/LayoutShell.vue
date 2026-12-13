<script setup lang="ts">
import { computed, h, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NIcon, useMessage, type MenuOption } from 'naive-ui'
import {
  ChatbubblesOutline,
  CloudUploadOutline,
  HardwareChipOutline,
  KeyOutline,
  LanguageOutline,
  MoonOutline,
  OpenOutline,
  PeopleOutline,
  RefreshOutline,
  SpeedometerOutline,
  SunnyOutline,
  TerminalOutline,
} from '@vicons/ionicons5'
import {
  accounts,
  authenticatedAccounts,
  busy,
  fetchStatus,
  initStore,
  isDark,
  loading,
  needsAdminToken,
  phaseMeta,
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

function renderIcon(icon: any) {
  return () => h(NIcon, null, { default: () => h(icon) })
}

const menuOptions = computed<MenuOption[]>(() => {
  if (collapsed.value) {
    return [
      { label: t('nav.overview'), key: 'overview', icon: renderIcon(SpeedometerOutline) },
      { label: t('nav.accounts'), key: 'accounts', icon: renderIcon(PeopleOutline) },
      { label: t('nav.deploy'), key: 'deploy', icon: renderIcon(CloudUploadOutline) },
      { label: t('nav.keys'), key: 'keys', icon: renderIcon(KeyOutline) },
      { label: t('nav.logs'), key: 'logs', icon: renderIcon(TerminalOutline) },
      { label: t('nav.chat'), key: 'chat', icon: renderIcon(ChatbubblesOutline) },
    ]
  }
  return [
    {
      type: 'group',
      label: t('nav.groupOverview'),
      key: 'g-overview',
      children: [
        { label: t('nav.overview'), key: 'overview', icon: renderIcon(SpeedometerOutline) },
      ],
    },
    {
      type: 'group',
      label: t('nav.groupCompute'),
      key: 'g-compute',
      children: [
        { label: t('nav.accounts'), key: 'accounts', icon: renderIcon(PeopleOutline) },
        { label: t('nav.deploy'), key: 'deploy', icon: renderIcon(CloudUploadOutline) },
      ],
    },
    {
      type: 'group',
      label: t('nav.groupGateway'),
      key: 'g-gateway',
      children: [
        { label: t('nav.keys'), key: 'keys', icon: renderIcon(KeyOutline) },
        { label: t('nav.logs'), key: 'logs', icon: renderIcon(TerminalOutline) },
        { label: t('nav.chat'), key: 'chat', icon: renderIcon(ChatbubblesOutline) },
      ],
    },
  ]
})

const pageTitle = computed(() => {
  const titleKey = route.meta?.titleKey as string | undefined
  return titleKey ? t(titleKey) : t('nav.overview')
})

const statusDotClass = computed(() => {
  const p = state.value?.phase || 'idle'
  if (p === 'running') return 'online'
  if (p === 'deploying' || p === 'starting') return 'busy'
  if (p === 'paused' || p === 'stopping') return 'warn'
  if (p === 'error') return 'error'
  return 'idle'
})

function handleMenuSelect(key: string) {
  router.push({ name: key })
}

function openStandaloneChat() {
  window.open('/chat?standalone=1', '_blank', 'noopener,noreferrer')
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
    <n-card :title="t('layout.lockTitle')" style="max-width: 420px; width: 100%">
      <n-space vertical :size="14">
        <n-text depth="3">{{ t('layout.lockDesc') }}</n-text>
        <n-input
          v-model:value="adminTokenInput"
          type="password"
          show-password-on="click"
          :placeholder="t('layout.lockPlaceholder')"
          @keyup.enter="handleUnlock"
        />
        <n-button type="primary" block @click="handleUnlock">{{ t('layout.lockSubmit') }}</n-button>
      </n-space>
    </n-card>
  </div>

  <!-- Standalone Fullscreen Chat Mode (/chat?standalone=1) -->
  <div v-else-if="isStandaloneChat" style="height: 100vh; display: flex; flex-direction: column">
    <router-view />
  </div>

  <!-- Main Admin Console Shell -->
  <n-layout v-else has-sider style="height: 100vh">
    <n-layout-sider
      bordered
      collapse-mode="width"
      :collapsed-width="64"
      :width="232"
      :collapsed="collapsed"
      show-trigger
      @collapse="collapsed = true"
      @expand="collapsed = false"
    >
      <div class="sider-brand" @click="router.push({ name: 'overview' })">
        <div class="brand-logo">
          <n-icon :size="19" color="#ffffff">
            <HardwareChipOutline />
          </n-icon>
        </div>
        <div v-if="!collapsed" class="sider-brand-text">
          <div class="sider-title">Colab LLM</div>
          <div class="sider-sub">{{ t('layout.subtitle') }}</div>
        </div>
      </div>

      <div class="sider-menu-wrap">
        <n-menu
          :collapsed="collapsed"
          :collapsed-width="64"
          :collapsed-icon-size="19"
          :options="menuOptions"
          :value="activeKey"
          @update:value="handleMenuSelect"
        />
      </div>

      <div v-if="!collapsed" class="sider-footer">
        <n-button secondary block size="small" @click="openStandaloneChat">
          <template #icon>
            <n-icon><OpenOutline /></n-icon>
          </template>
          {{ t('layout.openChat') }}
        </n-button>
        <div class="sider-ports mono">
          {{ t('layout.adminPort') }} :{{ snapshot?.ports.admin_port || 18091 }} ·
          {{ t('layout.apiPort') }} :{{ snapshot?.ports.api_port || 18092 }}
        </div>
      </div>
    </n-layout-sider>

    <n-layout>
      <n-layout-header bordered class="topbar">
        <div class="topbar-left">
          <span class="topbar-title">{{ pageTitle }}</span>
          <div v-if="state" class="topbar-status-pill">
            <span class="status-dot" :class="statusDotClass" />
            <span>{{ phaseMeta.label }}</span>
            <span v-if="runningInstances.length > 0" class="topbar-status-sep">·</span>
            <span v-if="runningInstances.length > 0">{{ state.active_gpu || `${runningInstances.length} GPU` }}</span>
          </div>
        </div>

        <n-space align="center" :size="8">
          <div
            v-if="state?.cu_balance !== null && state?.cu_balance !== undefined"
            class="topbar-quota-pill tabular"
            @click="router.push({ name: 'accounts' })"
            :title="t('nav.accounts')"
          >
            <span class="quota-dot" :class="authenticatedAccounts.length > 0 ? 'on' : 'off'" />
            <span>{{ t('layout.accountsCount', { auth: authenticatedAccounts.length, total: accounts.length }) }}</span>
            <span class="topbar-status-sep">·</span>
            <strong>{{ state.cu_balance.toFixed(1) }} CU</strong>
            <span class="quota-rate">{{ (state.cu_rate || 0).toFixed(2) }} {{ t('common.cuPerHr') }}</span>
          </div>

          <n-button
            size="small"
            quaternary
            @click="toggleLocale"
            :title="t('layout.langToggle')"
          >
            <template #icon>
              <n-icon><LanguageOutline /></n-icon>
            </template>
            {{ locale === 'zh' ? '中文' : 'EN' }}
          </n-button>

          <n-button
            size="small"
            quaternary
            circle
            @click="handleRefresh"
            :disabled="busy"
            :title="t('layout.refresh')"
          >
            <template #icon>
              <n-icon><RefreshOutline /></n-icon>
            </template>
          </n-button>

          <n-button
            size="small"
            quaternary
            circle
            @click="toggleTheme"
            :title="t('layout.themeToggle')"
          >
            <template #icon>
              <n-icon>
                <SunnyOutline v-if="isDark" />
                <MoonOutline v-else />
              </n-icon>
            </template>
          </n-button>
        </n-space>
      </n-layout-header>

      <n-layout-content
        :content-style="
          route.name === 'chat'
            ? 'padding: 0; height: calc(100vh - 58px); overflow: hidden;'
            : 'padding: 22px 24px 28px; min-height: calc(100vh - 58px); max-width: 1480px; margin: 0 auto;'
        "
        :native-scrollbar="false"
      >
        <n-spin v-if="loading" style="display: flex; justify-content: center; padding: 80px 0" />
        <router-view v-else />
      </n-layout-content>
    </n-layout>
  </n-layout>
</template>

<style scoped>
.lock-wrap {
  height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}

.sider-brand {
  height: 58px;
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 16px;
  cursor: pointer;
  border-bottom: 1px solid var(--n-border-color);
}

.brand-logo {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.3);
}

.sider-brand-text {
  line-height: 1.2;
  min-width: 0;
}

.sider-title {
  font-weight: 700;
  font-size: 14.5px;
  letter-spacing: -0.01em;
}

.sider-sub {
  font-size: 11px;
  opacity: 0.58;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sider-menu-wrap {
  padding: 8px 4px 86px;
}

.sider-footer {
  position: absolute;
  bottom: 14px;
  left: 14px;
  right: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sider-ports {
  font-size: 11px;
  opacity: 0.55;
  text-align: center;
}

.topbar {
  height: 58px;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.topbar-title {
  font-weight: 700;
  font-size: 15.5px;
  letter-spacing: -0.01em;
}

.topbar-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  background: rgba(128, 128, 128, 0.1);
}

.topbar-status-sep {
  opacity: 0.4;
}

.topbar-quota-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12px;
  background: rgba(16, 185, 129, 0.1);
  border: 1px solid rgba(16, 185, 129, 0.22);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.topbar-quota-pill:hover {
  border-color: rgba(16, 185, 129, 0.48);
}

.quota-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.quota-dot.on {
  background: #10b981;
}

.quota-dot.off {
  background: #94a3b8;
}

.quota-rate {
  opacity: 0.65;
}
</style>
