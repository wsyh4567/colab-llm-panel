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
  instances,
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

const menuOptions = computed<MenuOption[]>(() => [
  { label: t('nav.overview'), key: 'overview', icon: renderIcon(SpeedometerOutline) },
  { label: t('nav.accounts'), key: 'accounts', icon: renderIcon(PeopleOutline) },
  { label: t('nav.deploy'), key: 'deploy', icon: renderIcon(CloudUploadOutline) },
  { label: t('nav.keys'), key: 'keys', icon: renderIcon(KeyOutline) },
  { label: t('nav.logs'), key: 'logs', icon: renderIcon(TerminalOutline) },
  { label: t('nav.chat'), key: 'chat', icon: renderIcon(ChatbubblesOutline) },
])

const pageTitle = computed(() => {
  const titleKey = route.meta?.titleKey as string | undefined
  return titleKey ? t(titleKey) : t('nav.overview')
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
      :width="226"
      :collapsed="collapsed"
      show-trigger
      @collapse="collapsed = true"
      @expand="collapsed = false"
    >
      <div class="sider-brand">
        <n-icon :size="24" color="#2563eb">
          <HardwareChipOutline />
        </n-icon>
        <div v-if="!collapsed" class="sider-brand-text">
          <div class="sider-title">Colab LLM Panel</div>
          <div class="sider-sub">{{ t('layout.subtitle') }}</div>
        </div>
      </div>

      <n-menu
        :collapsed="collapsed"
        :collapsed-width="64"
        :collapsed-icon-size="20"
        :options="menuOptions"
        :value="activeKey"
        @update:value="handleMenuSelect"
      />

      <div v-if="!collapsed" class="sider-footer">
        <n-button secondary block size="small" @click="openStandaloneChat">
          <template #icon>
            <n-icon><OpenOutline /></n-icon>
          </template>
          {{ t('layout.openChat') }}
        </n-button>
        <n-text depth="3" style="font-size: 11px; text-align: center">
          {{ t('layout.adminPort') }} {{ snapshot?.ports.admin_port || 18091 }} ·
          {{ t('layout.apiPort') }} {{ snapshot?.ports.api_port || 18092 }}
        </n-text>
      </div>
    </n-layout-sider>

    <n-layout>
      <n-layout-header bordered class="topbar">
        <n-space align="center" :size="10">
          <n-text strong style="font-size: 15px">{{ pageTitle }}</n-text>
          <n-tag v-if="state" :type="phaseMeta.type" size="small" round>
            {{ phaseMeta.label }}
          </n-tag>
          <n-tag
            v-if="instances.length"
            :type="runningInstances.length > 0 ? 'success' : 'default'"
            size="small"
            round
            :bordered="false"
          >
            {{ t('layout.activeModels', { running: runningInstances.length, total: instances.length }) }}
          </n-tag>
          <n-tag
            v-if="state?.active_gpu"
            type="info"
            size="small"
            round
            :bordered="false"
          >
            GPU: {{ state.active_gpu }}
          </n-tag>
          <n-tag
            v-else-if="state?.authenticated"
            size="small"
            round
            :bordered="false"
          >
            {{ t('layout.noRunningGpu') }}
          </n-tag>
        </n-space>

        <n-space align="center" :size="8">
          <n-tag
            v-if="accounts.length > 0"
            size="small"
            :type="authenticatedAccounts.length > 0 ? 'success' : 'default'"
            :bordered="false"
            style="cursor: pointer"
            @click="router.push({ name: 'accounts' })"
          >
            {{ t('layout.accountsCount', { auth: authenticatedAccounts.length, total: accounts.length }) }}
          </n-tag>
          <n-tag v-if="state?.cu_balance !== null && state?.cu_balance !== undefined" size="small" :bordered="false">
            {{ t('layout.balance', { bal: state.cu_balance.toFixed(1), rate: (state.cu_rate || 0).toFixed(2) }) }}
          </n-tag>
          <n-button
            size="small"
            secondary
            round
            @click="toggleLocale"
            :title="t('layout.langToggle')"
          >
            <template #icon>
              <n-icon><LanguageOutline /></n-icon>
            </template>
            {{ locale === 'zh' ? '中文' : 'EN' }}
          </n-button>
          <n-button size="small" quaternary circle @click="handleRefresh" :disabled="busy" :title="t('layout.refresh')">
            <template #icon>
              <n-icon><RefreshOutline /></n-icon>
            </template>
          </n-button>
          <n-button size="small" quaternary circle @click="toggleTheme" :title="t('layout.themeToggle')">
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
            ? 'padding: 0; height: calc(100vh - 56px); overflow: hidden;'
            : 'padding: 20px; min-height: calc(100vh - 56px);'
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
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: 0 14px;
  border-bottom: 1px solid var(--n-border-color);
}

.sider-brand-text {
  line-height: 1.2;
}

.sider-title {
  font-weight: 700;
  font-size: 14.5px;
}

.sider-sub {
  font-size: 11px;
  opacity: 0.6;
}

.sider-footer {
  position: absolute;
  bottom: 14px;
  left: 12px;
  right: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.topbar {
  height: 56px;
  padding: 0 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
</style>
