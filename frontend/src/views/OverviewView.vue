<script setup lang="ts">
import { computed, h, ref } from 'vue'
import { useRouter } from 'vue-router'
import { NTag, useDialog, useMessage, type DataTableColumns } from 'naive-ui'
import {
  AddOutline,
  ChatbubblesOutline,
  CodeSlashOutline,
  CopyOutline,
  KeyOutline,
  LinkOutline,
  LogInOutline,
  LogOutOutline,
  PauseOutline,
  PeopleOutline,
  PlayOutline,
  PowerOutline,
  RocketOutline,
  SettingsOutline,
  TimeOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { api, type ModelInstance, type SessionDetail } from '../api'
import {
  accounts,
  apiBaseUrl,
  apiKeys,
  applySnapshot,
  authenticatedAccounts,
  busy,
  fetchStatus,
  getAccountById,
  gpuPresets,
  instances,
  isInstanceBusy,
  oauthUrl,
  phaseMetaFor,
  requireApiKey,
  runningInstances,
  selectedInstanceId,
  state,
} from '../store'
import { locale, t } from '../i18n'

const router = useRouter()
const message = useMessage()
const dialog = useDialog()

const oauthCode = ref('')
const oauthLoading = ref(false)
const actionBusyId = ref<string | null>(null)
const showSnippetModal = ref(false)
const snippetModelAlias = ref<string>('')
const snippetApiKey = ref<string>('')

const enabledKeys = computed(() => apiKeys.value.filter((k) => k.enabled))

const estDaysAt8h = computed(() => {
  const bal = state.value?.cu_balance
  const activeRate = state.value?.cu_rate
  const fallbackRate = instances.value[0]
    ? gpuPresets.value[instances.value[0].config.gpu]?.est_cu_hr
    : 2.73
  const rate = activeRate && activeRate > 0 ? activeRate : fallbackRate
  if (bal == null || !rate) return '--'
  return locale.value === 'zh' ? `${(bal / (rate * 8)).toFixed(1)} 天` : `${(bal / (rate * 8)).toFixed(1)} d`
})

const snippetModelOptions = computed(() =>
  instances.value.map((i) => ({
    label: `${i.name} (${i.model_alias}) · ${phaseMetaFor(i.runtime.phase).label}`,
    value: i.model_alias,
  }))
)

const snippetKeyOptions = computed(() =>
  enabledKeys.value.map((k) => ({
    label: `${k.name} (${k.key.slice(0, 12)}...)`,
    value: k.key,
  }))
)

const effectiveSnippetModel = computed(
  () => snippetModelAlias.value || runningInstances.value[0]?.model_alias || instances.value[0]?.model_alias || 'local-model'
)

const effectiveSnippetKey = computed(
  () => snippetApiKey.value || enabledKeys.value[0]?.key || ''
)

const curlSnippet = computed(() => {
  const keyHeader = effectiveSnippetKey.value
    ? ` \\\n  -H "Authorization: Bearer ${effectiveSnippetKey.value}"`
    : ''
  return `curl ${apiBaseUrl.value}/chat/completions \\
  -H "Content-Type: application/json"${keyHeader} \\
  -d '{
    "model": "${effectiveSnippetModel.value}",
    "messages": [{"role": "user", "content": "Hello, introduce yourself"}],
    "max_tokens": 1024
  }'`
})

const pythonSnippet = computed(() => {
  const key = effectiveSnippetKey.value || 'not-needed'
  return `from openai import OpenAI

client = OpenAI(
    base_url="${apiBaseUrl.value}",
    api_key="${key}",
)
resp = client.chat.completions.create(
    model="${effectiveSnippetModel.value}",
    messages=[{"role": "user", "content": "Hello"}],
    stream=True,
)
for chunk in resp:
    print(chunk.choices[0].delta.content or "", end="", flush=True)`
})

const sessionColumns = computed<DataTableColumns<SessionDetail>>(() => [
  {
    title: locale.value === 'zh' ? '所属账号' : 'Account',
    key: 'account_name',
    render: (row) =>
      h(
        NTag,
        { type: 'default', size: 'small', bordered: false },
        { default: () => row.account_name || row.account_id || '--' }
      ),
  },
  {
    title: locale.value === 'zh' ? '会话名' : 'Session',
    key: 'name',
    render: (row) => {
      const bound = instances.value.find(
        (i) => i.config.session === row.name && (!row.account_id || i.config.account_id === row.account_id)
      )
      return h(
        NTag,
        { type: bound ? 'primary' : 'default', size: 'small' },
        { default: () => (bound ? `${row.name} (${bound.name})` : row.name) }
      )
    },
  },
  {
    title: locale.value === 'zh' ? '实际运行显卡' : 'Active GPU',
    key: 'hardware',
    render: (row) =>
      h(NTag, { type: 'info', size: 'small', bordered: false }, { default: () => row.hardware || '--' }),
  },
  { title: locale.value === 'zh' ? '规格' : 'Shape', key: 'shape' },
  { title: locale.value === 'zh' ? '节点 ID' : 'Endpoint', key: 'endpoint', ellipsis: { tooltip: true } },
])

function isInstAccountAuthed(inst: ModelInstance): boolean {
  const acc = getAccountById(inst.config.account_id)
  return Boolean(acc ? acc.runtime.authenticated : state.value?.authenticated)
}

function formatIdle(sec: number | null): string {
  if (sec === null || sec === undefined) return locale.value === 'zh' ? '未启用' : 'Off'
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return locale.value === 'zh' ? `${m}分${s}秒` : `${m}m ${s}s`
}

function openSnippets(inst?: ModelInstance) {
  snippetModelAlias.value = inst?.model_alias || runningInstances.value[0]?.model_alias || instances.value[0]?.model_alias || ''
  snippetApiKey.value = enabledKeys.value[0]?.key || ''
  showSnippetModal.value = true
}

function goConfigure(inst: ModelInstance) {
  selectedInstanceId.value = inst.id
  router.push({ name: 'deploy', query: { instance: inst.id } })
}

function goChat(inst: ModelInstance) {
  router.push({ name: 'chat', query: { instance: inst.id } })
}

function goNewModel() {
  router.push({ name: 'deploy', query: { new: '1' } })
}

async function handleOAuthStart() {
  oauthLoading.value = true
  try {
    const res = await api.oauthStart()
    oauthUrl.value = res.oauth_url
    message.info(locale.value === 'zh' ? '已生成授权链接，请在浏览器授权后粘贴 Code' : 'OAuth URL generated')
  } catch (err: any) {
    message.error(err.message || 'OAuth start failed')
  } finally {
    oauthLoading.value = false
  }
}

async function handleOAuthSubmit() {
  if (!oauthCode.value.trim()) return
  oauthLoading.value = true
  try {
    const snap = await api.oauthSubmit(oauthCode.value.trim())
    applySnapshot(snap, false)
    oauthCode.value = ''
    oauthUrl.value = ''
    message.success(locale.value === 'zh' ? 'Google Colab 登录成功，已自动检测可用 GPU！' : 'Google Colab login succeeded!')
  } catch (err: any) {
    message.error(err.message || 'OAuth submit failed')
  } finally {
    oauthLoading.value = false
  }
}

function confirmLogout() {
  dialog.warning({
    title: locale.value === 'zh' ? '退出 Google Colab 登录？' : 'Logout from Google Colab?',
    content:
      locale.value === 'zh'
        ? '将清除容器内保存的 OAuth2 令牌并断开本地隧道（不会销毁云端已有 VM）。'
        : 'Clears cached OAuth2 credentials and closes local tunnels (cloud VMs remain running).',
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      busy.value = true
      try {
        applySnapshot(await api.logout(), false)
        message.success(locale.value === 'zh' ? '已退出 Colab 登录' : 'Logged out')
      } finally {
        busy.value = false
      }
    },
  })
}

async function handleInstanceDeploy(inst: ModelInstance) {
  actionBusyId.value = inst.id
  try {
    await api.deployInstance(inst.id, { recreate_vm: false })
    message.success(locale.value === 'zh' ? `已触发模型「${inst.name}」部署` : `Deploying ${inst.name}...`)
    await fetchStatus(false, false)
    router.push({ name: 'logs', query: { instance: inst.id } })
  } catch (err: any) {
    message.error(err.message || 'Deploy failed')
  } finally {
    actionBusyId.value = null
  }
}

async function handleInstanceStart(inst: ModelInstance) {
  actionBusyId.value = inst.id
  try {
    await api.startInstance(inst.id)
    message.success(locale.value === 'zh' ? `正在启动/恢复「${inst.name}」...` : `Starting ${inst.name}...`)
    await fetchStatus(false, false)
  } catch (err: any) {
    message.error(err.message || 'Start failed')
  } finally {
    actionBusyId.value = null
  }
}

async function handleInstancePause(inst: ModelInstance, stopRemoteServer: boolean) {
  actionBusyId.value = inst.id
  try {
    applySnapshot(await api.pauseInstance(inst.id, stopRemoteServer), false)
    message.warning(
      stopRemoteServer
        ? locale.value === 'zh'
          ? `「${inst.name}」已暂停并清空显存`
          : `${inst.name} paused & VRAM cleared`
        : locale.value === 'zh'
          ? `「${inst.name}」已暂停对外转发 (503)`
          : `${inst.name} traffic paused (503)`
    )
  } catch (err: any) {
    message.error(err.message || 'Pause failed')
  } finally {
    actionBusyId.value = null
  }
}

async function handleInstanceReconnect(inst: ModelInstance) {
  actionBusyId.value = inst.id
  try {
    const snap = await api.reconnectInstanceTunnel(inst.id)
    applySnapshot(snap, false)
    const updated = snap.instances.find((i) => i.id === inst.id)
    message.success(
      updated?.runtime.remote_healthy
        ? locale.value === 'zh'
          ? `「${inst.name}」隧道已重连，模型健康！`
          : `${inst.name} tunnel reconnected & healthy`
        : locale.value === 'zh'
          ? `「${inst.name}」隧道已重启，但远端模型未响应`
          : `${inst.name} tunnel restarted (upstream not healthy yet)`
    )
  } catch (err: any) {
    message.error(err.message || 'Reconnect failed')
  } finally {
    actionBusyId.value = null
  }
}

function confirmStopInstance(inst: ModelInstance) {
  dialog.error({
    title: locale.value === 'zh' ? `释放「${inst.name}」的 Colab GPU？` : `Release GPU for ${inst.name}?`,
    content:
      locale.value === 'zh'
        ? `将立即中止部署/断开隧道并销毁会话「${inst.config.session}」（显卡：${inst.runtime.active_gpu || inst.config.gpu}），停止该实例计费。`
        : `Stops tunnel/deploy and terminates Colab session "${inst.config.session}" immediately.`,
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      actionBusyId.value = inst.id
      try {
        applySnapshot(await api.stopInstance(inst.id), false)
        message.success(locale.value === 'zh' ? `已释放「${inst.name}」的 Colab GPU` : `Released ${inst.name}`)
      } catch (err: any) {
        message.error(err.message || 'Stop failed')
      } finally {
        actionBusyId.value = null
      }
    },
  })
}

function confirmStopAll() {
  dialog.error({
    title: locale.value === 'zh' ? '紧急清空全部 Colab 会话？' : 'Stop ALL Colab Sessions?',
    content:
      locale.value === 'zh'
        ? '将执行 colab stop --all 强制销毁当前账号下所有活跃与孤立 GPU/TPU 会话，确保账单费率彻底归零。'
        : 'Runs `colab stop --all` to terminate every active GPU/TPU assignment immediately.',
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      busy.value = true
      try {
        applySnapshot(await api.stopAllSessions(), false)
        message.success(locale.value === 'zh' ? '已清空所有 Colab 会话，费率归零！' : 'All sessions stopped!')
      } catch (err: any) {
        message.error(err.message || 'Stop all failed')
      } finally {
        busy.value = false
      }
    },
  })
}

async function copyText(val: string, label: string) {
  try {
    await navigator.clipboard.writeText(val)
    message.success(t('common.copied', { label }))
  } catch {
    message.info(val)
  }
}
</script>

<template>
  <n-space vertical :size="16" v-if="state">
    <n-alert v-if="state.last_error" type="error" :title="t('overview.lastError')" closable>
      {{ state.last_error }}
    </n-alert>

    <!-- KPI Row -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="14" :y-gap="14">
      <n-grid-item>
        <n-card size="small">
          <n-statistic :label="t('overview.kpiModels')">
            <template #default>
              <span style="font-weight: 700">{{ runningInstances.length }} / {{ instances.length }}</span>
            </template>
            <template #suffix>
              <n-tag :type="runningInstances.length > 0 ? 'success' : 'default'" size="tiny" round style="margin-left: 6px">
                {{ state.active_gpu || t('layout.noRunningGpu') }}
              </n-tag>
            </template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            {{ t('overview.kpiModelsSub', { running: runningInstances.length, total: instances.length }) }}
          </n-text>
        </n-card>
      </n-grid-item>

      <n-grid-item>
        <n-card size="small" style="cursor: pointer" @click="router.push({ name: 'accounts' })">
          <n-statistic :label="t('overview.kpiBalance')" :value="state.cu_balance ?? '--'">
            <template #suffix v-if="state.cu_balance !== null">CU</template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            {{ t('layout.accountsCount', { auth: authenticatedAccounts.length, total: accounts.length }) }} ·
            {{ t('overview.kpiAssignments', { n: state.active_assignments }) }}
          </n-text>
        </n-card>
      </n-grid-item>

      <n-grid-item>
        <n-card size="small">
          <n-statistic :label="t('overview.kpiRate')" :value="state.cu_rate !== null ? state.cu_rate.toFixed(2) : '--'">
            <template #suffix v-if="state.cu_rate !== null">CU/hr</template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            {{ t('overview.kpiEstDays', { days: estDaysAt8h }) }}
          </n-text>
        </n-card>
      </n-grid-item>

      <n-grid-item>
        <n-card size="small">
          <n-statistic :label="t('overview.kpiGateway')">
            <template #default>
              <n-space align="center" :size="6">
                <n-tag :type="runningInstances.length > 0 ? 'success' : 'warning'" size="small">
                  {{ runningInstances.length > 0 ? t('overview.gatewayReady', { n: runningInstances.length }) : t('overview.gatewayIdle') }}
                </n-tag>
                <n-tag
                  :type="requireApiKey ? 'info' : 'default'"
                  size="small"
                  :bordered="false"
                  style="cursor: pointer"
                  @click="router.push({ name: 'keys' })"
                >
                  {{ requireApiKey ? t('overview.kpiAuthOn', { n: enabledKeys.length }) : t('overview.kpiAuthOff') }}
                </n-tag>
              </n-space>
            </template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            {{ t('overview.kpiRequests', { n: state.total_api_requests || 0 }) }} · {{ apiBaseUrl }}
          </n-text>
        </n-card>
      </n-grid-item>
    </n-grid>

    <!-- Multi-Model Showcase Wall -->
    <n-card :title="t('overview.modelsTitle')" size="medium">
      <template #header-extra>
        <n-space :size="8" wrap>
          <n-button size="small" secondary @click="copyText(apiBaseUrl, 'OpenAI Base URL')">
            <template #icon><n-icon><CopyOutline /></n-icon></template>
            {{ apiBaseUrl }}
          </n-button>
          <n-button size="small" secondary @click="openSnippets()">
            <template #icon><n-icon><CodeSlashOutline /></n-icon></template>
            {{ t('overview.snippets') }}
          </n-button>
          <n-button size="small" secondary @click="router.push({ name: 'accounts' })">
            <template #icon><n-icon><PeopleOutline /></n-icon></template>
            {{ t('overview.manageAccounts') }}
          </n-button>
          <n-button size="small" secondary @click="router.push({ name: 'keys' })">
            <template #icon><n-icon><KeyOutline /></n-icon></template>
            {{ t('overview.manageKeys') }}
          </n-button>
          <n-button size="small" type="primary" @click="goNewModel">
            <template #icon><n-icon><AddOutline /></n-icon></template>
            {{ t('overview.newModel') }}
          </n-button>
        </n-space>
      </template>

      <n-empty v-if="!instances.length" :description="t('overview.emptyModels')" style="padding: 28px 0" />

      <n-grid v-else cols="1 m:2 xl:3" responsive="screen" :x-gap="14" :y-gap="14">
        <n-grid-item v-for="inst in instances" :key="inst.id">
          <div class="model-card" :class="{ live: inst.runtime.phase === 'running' }">
            <div class="model-card-head">
              <div class="model-card-title-wrap">
                <span class="model-card-title">{{ inst.name }}</span>
                <n-tag :type="phaseMetaFor(inst.runtime.phase).type" size="tiny" round>
                  {{ phaseMetaFor(inst.runtime.phase).label }}
                </n-tag>
              </div>
              <n-tag type="info" size="small" :bordered="false" round>
                {{ inst.runtime.active_gpu || inst.config.gpu }}
              </n-tag>
            </div>

            <div class="model-card-meta">
              <div class="meta-row">
                <span class="meta-label">Model ID:</span>
                <code class="meta-code" @click="copyText(inst.model_alias, 'Model ID')" title="Click to copy">
                  {{ inst.model_alias }}
                </code>
              </div>
              <div class="meta-row">
                <span class="meta-label">Repo:</span>
                <span class="meta-val" :title="inst.config.hf_repo">{{ inst.config.hf_repo }}</span>
              </div>
              <div class="meta-row">
                <span class="meta-label">Account / Session:</span>
                <span class="meta-val mono">
                  {{ inst.account_name || inst.config.account_id }} · {{ inst.config.session }} · :{{ inst.tunnel_port }}
                </span>
              </div>
              <div class="meta-row">
                <span class="meta-label">Spec / Calls:</span>
                <span class="meta-val">
                  {{ inst.runtime.deploy_summary?.quant || inst.config.quant }} ·
                  ctx {{ inst.runtime.deploy_summary?.ctx_size || inst.config.ctx_size }} ·
                  {{ inst.runtime.total_api_requests }} req ·
                  idle {{ formatIdle(inst.idle_remaining_seconds) }}
                </span>
              </div>
              <div v-if="inst.config.schedule_enabled" class="meta-row">
                <span class="meta-label">
                  <n-icon :size="12" style="vertical-align: -1px"><TimeOutline /></n-icon>
                  {{ locale === 'zh' ? '定时:' : 'Schedule:' }}
                </span>
                <n-tag
                  size="tiny"
                  round
                  :bordered="false"
                  :type="inst.schedule_status?.in_window ? 'success' : 'default'"
                >
                  {{ inst.config.schedule_start }}–{{ inst.config.schedule_end }}
                  ({{ inst.schedule_status?.in_window ? t('overview.scheduleInWindow') : t('overview.scheduleSleeping') }})
                </n-tag>
              </div>
            </div>

            <n-alert v-if="inst.runtime.last_error" type="error" :show-icon="false" style="padding: 6px 10px; font-size: 12px">
              {{ inst.runtime.last_error }}
            </n-alert>

            <div class="model-card-actions">
              <n-button
                v-if="['idle', 'stopped', 'error'].includes(inst.runtime.phase)"
                size="tiny"
                type="primary"
                :loading="actionBusyId === inst.id"
                :disabled="!isInstAccountAuthed(inst) || isInstanceBusy(inst)"
                @click="handleInstanceDeploy(inst)"
              >
                <template #icon><n-icon><RocketOutline /></n-icon></template>
                {{ t('overview.btnDeploy') }}
              </n-button>

              <n-button
                v-if="['paused', 'stopped', 'idle'].includes(inst.runtime.phase)"
                size="tiny"
                type="success"
                secondary
                :loading="actionBusyId === inst.id"
                :disabled="!isInstAccountAuthed(inst) || isInstanceBusy(inst)"
                @click="handleInstanceStart(inst)"
              >
                <template #icon><n-icon><PlayOutline /></n-icon></template>
                {{ t('overview.btnStart') }}
              </n-button>

              <n-button
                v-if="inst.runtime.phase === 'running'"
                size="tiny"
                type="warning"
                secondary
                :loading="actionBusyId === inst.id"
                @click="handleInstancePause(inst, false)"
              >
                <template #icon><n-icon><PauseOutline /></n-icon></template>
                {{ t('overview.btnPause') }}
              </n-button>

              <n-button
                v-if="['running', 'paused'].includes(inst.runtime.phase)"
                size="tiny"
                secondary
                :loading="actionBusyId === inst.id"
                @click="handleInstancePause(inst, true)"
              >
                {{ t('overview.btnPauseVram') }}
              </n-button>

              <n-button
                v-if="inst.runtime.phase === 'running'"
                size="tiny"
                type="primary"
                ghost
                @click="goChat(inst)"
              >
                <template #icon><n-icon><ChatbubblesOutline /></n-icon></template>
                {{ t('overview.btnChat') }}
              </n-button>

              <n-button
                size="tiny"
                secondary
                :loading="actionBusyId === inst.id"
                :disabled="!isInstAccountAuthed(inst)"
                @click="handleInstanceReconnect(inst)"
              >
                <template #icon><n-icon><LinkOutline /></n-icon></template>
                {{ t('overview.btnReconnect') }}
              </n-button>

              <n-button size="tiny" secondary @click="goConfigure(inst)">
                <template #icon><n-icon><SettingsOutline /></n-icon></template>
                {{ t('overview.btnConfig') }}
              </n-button>

              <n-button size="tiny" secondary @click="openSnippets(inst)">
                <template #icon><n-icon><CodeSlashOutline /></n-icon></template>
                API
              </n-button>

              <n-button
                size="tiny"
                type="error"
                secondary
                :loading="actionBusyId === inst.id"
                :disabled="!isInstAccountAuthed(inst)"
                @click="confirmStopInstance(inst)"
              >
                <template #icon><n-icon><PowerOutline /></n-icon></template>
                {{ t('overview.btnStop') }}
              </n-button>
            </div>
          </div>
        </n-grid-item>
      </n-grid>
    </n-card>

    <!-- Colab Account & Cloud Sessions -->
    <n-card :title="t('overview.accountTitle')" size="medium">
      <template #header-extra>
        <n-space :size="8" wrap>
          <n-button size="small" secondary @click="router.push({ name: 'accounts' })">
            <template #icon><n-icon><PeopleOutline /></n-icon></template>
            {{ t('overview.manageAccounts') }} ({{ authenticatedAccounts.length }}/{{ accounts.length }})
          </n-button>
          <n-button
            v-if="state.authenticated && state.active_assignments > 0"
            size="small"
            type="error"
            secondary
            :disabled="busy"
            @click="confirmStopAll"
          >
            <template #icon><n-icon><WarningOutline /></n-icon></template>
            {{ t('overview.stopAll') }}
          </n-button>
          <n-button v-if="state.authenticated && accounts.length === 1" size="small" quaternary type="error" @click="confirmLogout">
            <template #icon><n-icon><LogOutOutline /></n-icon></template>
            {{ t('overview.logout') }}
          </n-button>
          <n-button v-else-if="!state.authenticated" size="small" type="primary" :loading="oauthLoading" @click="handleOAuthStart">
            <template #icon><n-icon><LogInOutline /></n-icon></template>
            {{ t('overview.oauthLogin') }}
          </n-button>
        </n-space>
      </template>

      <n-space vertical :size="14">
        <div v-if="accounts.length > 0" class="acct-strip">
          <div
            v-for="acc in accounts"
            :key="acc.id"
            class="acct-pill"
            @click="router.push({ name: 'accounts' })"
          >
            <n-tag :type="acc.runtime.authenticated ? 'success' : 'default'" size="tiny" round>
              {{ acc.runtime.authenticated ? t('accounts.authed') : t('accounts.unauthed') }}
            </n-tag>
            <span class="acct-pill-name">{{ acc.name }}</span>
            <span v-if="acc.email" class="acct-pill-sub mono">{{ acc.email }}</span>
            <span class="acct-pill-bal">
              {{ acc.runtime.cu_balance !== null && acc.runtime.cu_balance !== undefined ? `${acc.runtime.cu_balance.toFixed(2)} CU` : '--' }}
            </span>
          </div>
        </div>

        <n-alert v-if="oauthUrl" type="info" :title="t('overview.oauthTitle')">
          <n-space vertical :size="8">
            <a :href="oauthUrl" target="_blank" rel="noopener noreferrer" style="word-break: break-all">
              {{ oauthUrl }}
            </a>
            <n-input-group>
              <n-input v-model:value="oauthCode" :placeholder="t('overview.oauthPlaceholder')" @keyup.enter="handleOAuthSubmit" />
              <n-button type="primary" :loading="oauthLoading" @click="handleOAuthSubmit">{{ t('overview.oauthSubmit') }}</n-button>
            </n-input-group>
          </n-space>
        </n-alert>

        <n-data-table
          v-if="state.sessions_detail?.length"
          :columns="sessionColumns"
          :data="state.sessions_detail"
          size="small"
          :bordered="false"
        />
        <n-empty v-else :description="t('overview.noSessions')" size="small" />
      </n-space>
    </n-card>

    <!-- Multi-Model Integration Snippets Modal -->
    <n-modal v-model:show="showSnippetModal" preset="card" :title="t('overview.snippetModalTitle')" style="max-width: 720px; width: 92vw">
      <n-space vertical :size="12">
        <n-grid cols="1 s:2" responsive="screen" :x-gap="12" :y-gap="8">
          <n-grid-item>
            <n-select v-model:value="snippetModelAlias" :options="snippetModelOptions" size="small" :placeholder="t('keys.selectModel')" />
          </n-grid-item>
          <n-grid-item>
            <n-select
              v-model:value="snippetApiKey"
              :options="snippetKeyOptions"
              size="small"
              clearable
              :placeholder="enabledKeys.length ? t('keys.selectKey') : t('overview.kpiAuthOff')"
            />
          </n-grid-item>
        </n-grid>

        <n-tabs type="line" animated>
          <n-tab-pane name="curl" tab="cURL">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ curlSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(curlSnippet, 'cURL')">{{ t('common.copy') }} cURL</n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="python" tab="Python OpenAI SDK">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ pythonSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(pythonSnippet, 'Python SDK')">{{ t('common.copy') }} Python</n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="client" tab="Cherry Studio / Chatbox / OneAPI">
            <n-descriptions bordered :column="1" label-placement="left" size="small">
              <n-descriptions-item label="Base URL">
                <span class="mono">{{ apiBaseUrl }}</span>
              </n-descriptions-item>
              <n-descriptions-item label="API Key">
                <span class="mono">{{ effectiveSnippetKey || (requireApiKey ? '请先在「API Key 鉴权」创建密钥' : '任意填写（当前未开启强制鉴权）') }}</span>
              </n-descriptions-item>
              <n-descriptions-item label="Model ID">
                <span class="mono">{{ effectiveSnippetModel }}（支持 /v1/models 自动发现全部已运行模型）</span>
              </n-descriptions-item>
            </n-descriptions>
          </n-tab-pane>
        </n-tabs>
      </n-space>
    </n-modal>
  </n-space>
</template>

<style scoped>
.model-card {
  border: 1px solid rgba(128, 128, 128, 0.24);
  border-radius: 12px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.model-card.live {
  border-color: rgba(24, 160, 88, 0.55);
  box-shadow: 0 0 0 1px rgba(24, 160, 88, 0.2);
}

.model-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.model-card-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.model-card-title {
  font-weight: 700;
  font-size: 14.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.model-card-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.meta-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.meta-label {
  opacity: 0.62;
  flex-shrink: 0;
}

.meta-val {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta-code {
  cursor: pointer;
  padding: 1px 6px;
  border-radius: 5px;
  background: rgba(37, 99, 235, 0.12);
  color: #3b82f6;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.model-card-actions {
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px solid rgba(128, 128, 128, 0.14);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.snippet-pre {
  background: #0d1117;
  color: #e6edf3;
  padding: 12px 14px;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 12.5px;
  line-height: 1.5;
  margin: 0;
}

.acct-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.acct-pill {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid rgba(128, 128, 128, 0.22);
  cursor: pointer;
  font-size: 12.5px;
  transition: border-color 0.15s ease;
}

.acct-pill:hover {
  border-color: #3b82f6;
}

.acct-pill-name {
  font-weight: 600;
}

.acct-pill-sub {
  opacity: 0.65;
  font-size: 11.5px;
}

.acct-pill-bal {
  font-weight: 700;
  color: #18a058;
}
</style>
