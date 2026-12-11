<script setup lang="ts">
import { computed, h, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NIcon, useMessage, type MenuOption } from 'naive-ui'
import {
  ChatbubblesOutline,
  CloudUploadOutline,
  HardwareChipOutline,
  MoonOutline,
  OpenOutline,
  RefreshOutline,
  SpeedometerOutline,
  SunnyOutline,
  TerminalOutline,
} from '@vicons/ionicons5'
import {
  busy,
  fetchStatus,
  initStore,
  isDark,
  loading,
  needsAdminToken,
  phaseMeta,
  snapshot,
  state,
  toggleTheme,
  unlockWithToken,
} from '../store'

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

const menuOptions: MenuOption[] = [
  { label: '控制台总览', key: 'overview', icon: renderIcon(SpeedometerOutline) },
  { label: 'GPU 与模型部署', key: 'deploy', icon: renderIcon(CloudUploadOutline) },
  { label: '实时日志终端', key: 'logs', icon: renderIcon(TerminalOutline) },
  { label: '独立对话工作台', key: 'chat', icon: renderIcon(ChatbubblesOutline) },
]

function handleMenuSelect(key: string) {
  router.push({ name: key })
}

function openStandaloneChat() {
  window.open('/chat?standalone=1', '_blank', 'noopener,noreferrer')
}

async function handleRefresh() {
  try {
    await fetchStatus(true, false)
    message.success('状态已刷新')
  } catch (err: any) {
    message.error(err.message || '刷新失败')
  }
}

async function handleUnlock() {
  try {
    await unlockWithToken(adminTokenInput.value)
    if (!needsAdminToken.value) {
      message.success('管理台已解锁')
    } else {
      message.error('Admin Token 无效')
    }
  } catch (err: any) {
    message.error(err.message || '验证失败')
  }
}

onMounted(() => {
  initStore()
})
</script>

<template>
  <!-- Admin Token Lock Screen -->
  <div v-if="needsAdminToken" class="lock-wrap">
    <n-card title="Colab LLM Panel 管理台鉴权" style="max-width: 420px; width: 100%">
      <n-space vertical :size="14">
        <n-text depth="3">
          当前容器启用了 <code>ADMIN_TOKEN</code> 保护，请输入管理令牌解锁控制台。
        </n-text>
        <n-input
          v-model:value="adminTokenInput"
          type="password"
          show-password-on="click"
          placeholder="输入 ADMIN_TOKEN"
          @keyup.enter="handleUnlock"
        />
        <n-button type="primary" block @click="handleUnlock">解锁管理台</n-button>
      </n-space>
    </n-card>
  </div>

  <!-- Standalone Fullscreen Chat Mode (/chat?standalone=1) -->
  <div v-else-if="isStandaloneChat" style="height: 100vh; display: flex; flex-direction: column">
    <router-view />
  </div>

  <!-- Main Admin Console Shell (Soybean / Naive Admin style) -->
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
          <div class="sider-sub">Headless GPU Control Plane</div>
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
          新标签页打开独立对话
        </n-button>
        <n-text depth="3" style="font-size: 11px; text-align: center">
          管理 {{ snapshot?.ports.admin_port || 18091 }} · API {{ snapshot?.ports.api_port || 18092 }}
        </n-text>
      </div>
    </n-layout-sider>

    <n-layout>
      <n-layout-header bordered class="topbar">
        <n-space align="center" :size="10">
          <n-text strong style="font-size: 15px">{{ route.meta.title || '控制台' }}</n-text>
          <n-tag v-if="state" :type="phaseMeta.type" size="small" round>
            {{ phaseMeta.label }}
          </n-tag>
          <n-tag
            v-if="state?.active_gpu"
            type="info"
            size="small"
            round
            :bordered="false"
          >
            云端实际 GPU: {{ state.active_gpu }}
          </n-tag>
          <n-tag
            v-else-if="state?.authenticated"
            size="small"
            round
            :bordered="false"
          >
            无运行中 GPU
          </n-tag>
        </n-space>

        <n-space align="center" :size="10">
          <n-tag v-if="state?.cu_balance !== null && state?.cu_balance !== undefined" size="small" :bordered="false">
            余额 {{ state.cu_balance.toFixed(1) }} CU · {{ (state.cu_rate || 0).toFixed(2) }}/hr
          </n-tag>
          <n-button size="small" quaternary circle @click="handleRefresh" :disabled="busy" title="刷新状态">
            <template #icon>
              <n-icon><RefreshOutline /></n-icon>
            </template>
          </n-button>
          <n-button size="small" quaternary circle @click="toggleTheme" title="切换深浅色主题">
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
