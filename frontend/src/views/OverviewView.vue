<script setup lang="ts">
import { computed, h, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  NButton,
  NDropdown,
  NIcon,
  NSpace,
  NTag,
  useDialog,
  useMessage,
  type DataTableColumns,
  type DropdownOption,
} from 'naive-ui'
import {
  AddOutline,
  ChatbubblesOutline,
  CodeSlashOutline,
  CopyOutline,
  EllipsisHorizontalOutline,
  FlashOutline,
  HardwareChipOutline,
  KeyOutline,
  LinkOutline,
  PauseOutline,
  PeopleOutline,
  PlayOutline,
  PowerOutline,
  PulseOutline,
  RocketOutline,
  SettingsOutline,
  TimeOutline,
  WalletOutline,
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

const actionBusyId = ref<string | null>(null)
const showSnippetModal = ref(false)
const snippetModelAlias = ref<string>('')
const snippetApiKey = ref<string>('')

const enabledKeys = computed(() => apiKeys.value.filter((k) => k.enabled))
const scheduledCount = computed(() => instances.value.filter((i) => i.config.schedule_enabled).length)

const totalBalanceNum = computed(() => {
  const bals = authenticatedAccounts.value
    .map((a) => a.runtime.cu_balance)
    .filter((v): v is number => v !== null && v !== undefined)
  return bals.reduce((acc, v) => acc + v, 0)
})

const estDaysAt8h = computed(() => {
  const bal = state.value?.cu_balance
  const activeRate = state.value?.cu_rate
  const fallbackRate = instances.value[0]
    ? gpuPresets.value[instances.value[0].config.gpu]?.est_cu_hr
    : 2.73
  const rate = activeRate && activeRate > 0 ? activeRate : fallbackRate
  if (bal == null || !rate) return '--'
  return locale.value === 'zh' ? `${(bal / (rate * 8)).toFixed(1)} 天` : `${(bal / (rate * 8)).toFixed(1)}d`
})

function accountSharePct(bal: number | null | undefined): number {
  if (!bal || totalBalanceNum.value <= 0) return 0
  return Math.max(2, Math.min(100, Math.round((bal / totalBalanceNum.value) * 100)))
}

function isInstAccountAuthed(inst: ModelInstance): boolean {
  const acc = getAccountById(inst.config.account_id)
  return Boolean(acc ? acc.runtime.authenticated : state.value?.authenticated)
}

function formatIdle(sec: number | null): string {
  if (sec === null || sec === undefined) return t('common.idleOff')
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return locale.value === 'zh' ? `${m}分${s}秒` : `${m}m ${s}s`
}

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
  () =>
    snippetModelAlias.value ||
    runningInstances.value[0]?.model_alias ||
    instances.value[0]?.model_alias ||
    'local-model'
)

const effectiveSnippetKey = computed(() => snippetApiKey.value || enabledKeys.value[0]?.key || '')

const curlSnippet = computed(() => {
  const keyHeader = effectiveSnippetKey.value
    ? ` \\\n  -H "Authorization: Bearer ${effectiveSnippetKey.value}"`
    : ''
  return `curl ${apiBaseUrl.value}/chat/completions \\
  -H "Content-Type: application/json"${keyHeader} \\
  -d '{
    "model": "${effectiveSnippetModel.value}",
    "messages": [{"role": "user", "content": "你好，请介绍一下你自己"}],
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

function openSnippets(inst?: ModelInstance) {
  snippetModelAlias.value =
    inst?.model_alias || runningInstances.value[0]?.model_alias || instances.value[0]?.model_alias || ''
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

async function copyText(val: string, label: string) {
  try {
    await navigator.clipboard.writeText(val)
    message.success(t('common.copied', { label }))
  } catch {
    message.info(val)
  }
}

async function handleInstanceDeploy(inst: ModelInstance) {
  actionBusyId.value = inst.id
  try {
    await api.deployInstance(inst.id, { recreate_vm: false })
    message.success(locale.value === 'zh' ? `已触发模型「${inst.name}」部署` : `Deploying ${inst.name}...`)
    await fetchStatus(false, false)
    router.push({ name: 'logs', query: { instance: inst.id } })
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '部署失败' : 'Deploy failed'))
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
    message.error(err.message || (locale.value === 'zh' ? '启动失败' : 'Start failed'))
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
          ? `「${inst.name}」已暂停对外转发`
          : `${inst.name} traffic paused`
    )
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '暂停失败' : 'Pause failed'))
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
          ? `「${inst.name}」隧道已重连，服务健康`
          : `${inst.name} tunnel reconnected & healthy`
        : locale.value === 'zh'
          ? `「${inst.name}」隧道已重启，但远端服务尚未响应`
          : `${inst.name} tunnel restarted (upstream not ready)`
    )
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '重连失败' : 'Reconnect failed'))
  } finally {
    actionBusyId.value = null
  }
}

function confirmStopInstance(inst: ModelInstance) {
  dialog.error({
    title: locale.value === 'zh' ? `释放「${inst.name}」的云端 GPU？` : `Release GPU for ${inst.name}?`,
    content:
      locale.value === 'zh'
        ? `将立即断开隧道并销毁会话「${inst.config.session}」（显卡：${inst.runtime.active_gpu || inst.config.gpu}），停止该实例计费。`
        : `Stops tunnel/deploy and terminates Colab session "${inst.config.session}" immediately.`,
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      actionBusyId.value = inst.id
      try {
        applySnapshot(await api.stopInstance(inst.id), false)
        message.success(locale.value === 'zh' ? `已释放「${inst.name}」的云端 GPU` : `Released ${inst.name}`)
      } catch (err: any) {
        message.error(err.message || (locale.value === 'zh' ? '释放失败' : 'Stop failed'))
      } finally {
        actionBusyId.value = null
      }
    },
  })
}

function confirmStopAll() {
  dialog.error({
    title: locale.value === 'zh' ? '紧急清空全部云端会话？' : 'Stop ALL Colab Sessions?',
    content:
      locale.value === 'zh'
        ? '将销毁全部已登录账号下的活跃 GPU/TPU 会话，确保实时耗率彻底归零。'
        : 'Terminates every active GPU/TPU assignment across all signed-in accounts.',
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      busy.value = true
      try {
        applySnapshot(await api.stopAllSessions(), false)
        message.success(locale.value === 'zh' ? '已清空所有云端会话，耗率归零' : 'All sessions stopped')
      } catch (err: any) {
        message.error(err.message || 'Stop all failed')
      } finally {
        busy.value = false
      }
    },
  })
}

function buildMoreMenu(inst: ModelInstance): DropdownOption[] {
  const authed = isInstAccountAuthed(inst)
  const opts: DropdownOption[] = []
  if (['paused', 'stopped', 'idle'].includes(inst.runtime.phase)) {
    opts.push({
      label: t('overview.btnStart'),
      key: 'start',
      disabled: !authed || isInstanceBusy(inst),
      icon: () => h(NIcon, null, { default: () => h(PlayOutline) }),
    })
  }
  if (inst.runtime.phase === 'running') {
    opts.push({
      label: t('overview.btnPause'),
      key: 'pause',
      icon: () => h(NIcon, null, { default: () => h(PauseOutline) }),
    })
  }
  if (['running', 'paused'].includes(inst.runtime.phase)) {
    opts.push({
      label: t('overview.btnPauseVram'),
      key: 'pause_vram',
      icon: () => h(NIcon, null, { default: () => h(PauseOutline) }),
    })
  }
  opts.push(
    {
      label: t('overview.btnReconnect'),
      key: 'reconnect',
      disabled: !authed,
      icon: () => h(NIcon, null, { default: () => h(LinkOutline) }),
    },
    {
      label: t('overview.btnConfig'),
      key: 'config',
      icon: () => h(NIcon, null, { default: () => h(SettingsOutline) }),
    },
    {
      label: t('overview.btnApi'),
      key: 'api',
      icon: () => h(NIcon, null, { default: () => h(CodeSlashOutline) }),
    }
  )
  return opts
}

function handleMoreSelect(inst: ModelInstance, key: string) {
  if (key === 'start') handleInstanceStart(inst)
  else if (key === 'pause') handleInstancePause(inst, false)
  else if (key === 'pause_vram') handleInstancePause(inst, true)
  else if (key === 'reconnect') handleInstanceReconnect(inst)
  else if (key === 'config') goConfigure(inst)
  else if (key === 'api') openSnippets(inst)
}

const sessionColumns = computed<DataTableColumns<SessionDetail>>(() => [
  {
    title: locale.value === 'zh' ? '所属账号' : 'Account',
    key: 'account_name',
    width: 120,
    render: (row) =>
      h(
        NTag,
        { size: 'small', bordered: false },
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
        { type: bound ? 'primary' : 'default', size: 'small', bordered: false },
        { default: () => (bound ? `${row.name} · ${bound.name}` : row.name) }
      )
    },
  },
  {
    title: locale.value === 'zh' ? '显卡' : 'GPU',
    key: 'hardware',
    width: 90,
    render: (row) =>
      h(NTag, { type: 'info', size: 'small', bordered: false }, { default: () => row.hardware || '--' }),
  },
  {
    title: locale.value === 'zh' ? '内存规格' : 'Shape',
    key: 'shape',
    width: 100,
  },
])

const modelColumns = computed<DataTableColumns<ModelInstance>>(() => [
  {
    title: t('overview.colModel'),
    key: 'name',
    minWidth: 250,
    render: (inst) =>
      h('div', { class: 'tbl-model-cell' }, [
        h('div', { class: 'tbl-model-name' }, inst.name),
        h('div', { class: 'tbl-model-sub' }, [
          h(
            'code',
            {
              class: 'id-chip mono',
              title: locale.value === 'zh' ? '点击复制 Model ID' : 'Click to copy Model ID',
              onClick: () => copyText(inst.model_alias, 'Model ID'),
            },
            inst.model_alias
          ),
          h('span', { class: 'repo-sub', title: inst.config.hf_repo }, inst.config.hf_repo),
        ]),
      ]),
  },
  {
    title: t('overview.colAccountGpu'),
    key: 'account',
    width: 175,
    render: (inst) =>
      h('div', { class: 'tbl-stack' }, [
        h(NSpace, { size: 6, align: 'center' }, () => [
          h(
            NTag,
            { type: 'info', size: 'small', round: true, bordered: false },
            { default: () => inst.runtime.active_gpu || inst.config.gpu }
          ),
          h('span', { style: 'font-size: 12.5px; font-weight: 500' }, inst.account_name || inst.config.account_id),
        ]),
        h(
          'div',
          { class: 'tbl-muted mono' },
          `${inst.config.session} · :${inst.tunnel_port}`
        ),
      ]),
  },
  {
    title: t('overview.colStatus'),
    key: 'status',
    width: 175,
    render: (inst) => {
      const meta = phaseMetaFor(inst.runtime.phase)
      const nodes: any[] = [
        h(NTag, { type: meta.type, size: 'small', round: true }, { default: () => meta.label }),
      ]
      if (inst.config.schedule_enabled) {
        nodes.push(
          h(
            NTag,
            {
              size: 'tiny',
              round: true,
              bordered: false,
              type: inst.schedule_status?.in_window ? 'success' : 'default',
            },
            {
              icon: () => h(NIcon, { size: 12 }, { default: () => h(TimeOutline) }),
              default: () => `${inst.config.schedule_start}–${inst.config.schedule_end}`,
            }
          )
        )
      }
      return h('div', { class: 'tbl-stack' }, [
        h(NSpace, { size: 6, align: 'center', wrap: true }, () => nodes),
        inst.runtime.last_error
          ? h('div', { class: 'tbl-err', title: inst.runtime.last_error }, inst.runtime.last_error)
          : null,
      ])
    },
  },
  {
    title: t('overview.colSpec'),
    key: 'spec',
    width: 210,
    render: (inst) => {
      const quant = inst.runtime.deploy_summary?.quant || inst.config.quant
      const ctx = inst.runtime.deploy_summary?.ctx_size || inst.config.ctx_size
      return h('div', { class: 'tbl-stack' }, [
        h(
          'div',
          { style: 'font-size: 12.5px' },
          locale.value === 'zh' ? `量化 ${quant} · 上下文 ${ctx}` : `${quant} · ctx ${ctx}`
        ),
        h(
          'div',
          { class: 'tbl-muted tabular' },
          locale.value === 'zh'
            ? `${inst.runtime.total_api_requests} 次调用 · 空闲释放：${formatIdle(inst.idle_remaining_seconds)}`
            : `${inst.runtime.total_api_requests} calls · idle ${formatIdle(inst.idle_remaining_seconds)}`
        ),
      ])
    },
  },
  {
    title: t('overview.colActions'),
    key: 'actions',
    width: 210,
    fixed: 'right',
    render: (inst) => {
      const authed = isInstAccountAuthed(inst)
      const busyNow = actionBusyId.value === inst.id || isInstanceBusy(inst)
      const isRunning = inst.runtime.phase === 'running'
      const isPaused = inst.runtime.phase === 'paused'

      const primaryBtn = isRunning
        ? h(
            NButton,
            { size: 'tiny', type: 'primary', secondary: true, onClick: () => goChat(inst) },
            {
              icon: () => h(NIcon, null, { default: () => h(ChatbubblesOutline) }),
              default: () => t('overview.btnChat'),
            }
          )
        : isPaused
          ? h(
              NButton,
              {
                size: 'tiny',
                type: 'success',
                loading: actionBusyId.value === inst.id,
                disabled: !authed || busyNow,
                onClick: () => handleInstanceStart(inst),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(PlayOutline) }),
                default: () => t('overview.btnStart'),
              }
            )
          : h(
              NButton,
              {
                size: 'tiny',
                type: 'primary',
                loading: actionBusyId.value === inst.id,
                disabled: !authed || busyNow,
                onClick: () => handleInstanceDeploy(inst),
              },
              {
                icon: () => h(NIcon, null, { default: () => h(RocketOutline) }),
                default: () => t('overview.btnDeploy'),
              }
            )

      return h(NSpace, { size: 6, align: 'center', wrap: false }, () => [
        primaryBtn,
        h(
          NButton,
          {
            size: 'tiny',
            type: 'error',
            secondary: true,
            disabled: !authed,
            loading: actionBusyId.value === inst.id,
            onClick: () => confirmStopInstance(inst),
          },
          {
            icon: () => h(NIcon, null, { default: () => h(PowerOutline) }),
            default: () => t('overview.btnStop'),
          }
        ),
        h(
          NDropdown,
          {
            trigger: 'click',
            options: buildMoreMenu(inst),
            onSelect: (k: string) => handleMoreSelect(inst, k),
          },
          {
            default: () =>
              h(
                NButton,
                { size: 'tiny', secondary: true, title: t('common.more') },
                { icon: () => h(NIcon, null, { default: () => h(EllipsisHorizontalOutline) }) }
              ),
          }
        ),
      ])
    },
  },
])
</script>

<template>
  <n-space vertical :size="18" v-if="state">
    <!-- Compact Onboarding Callout when no account signed in -->
    <n-alert v-if="authenticatedAccounts.length === 0" type="info" :title="t('overview.needLoginTitle')">
      <n-space align="center" justify="space-between" wrap>
        <span>{{ t('overview.needLoginDesc') }}</span>
        <n-button size="small" type="primary" @click="router.push({ name: 'accounts' })">
          <template #icon><n-icon><PeopleOutline /></n-icon></template>
          {{ t('overview.goAccounts') }}
        </n-button>
      </n-space>
    </n-alert>

    <n-alert v-if="state.last_error" type="error" :title="t('overview.lastError')" closable>
      {{ state.last_error }}
    </n-alert>

    <!-- Row 1: 4 Signature Sub2API KPI Cards -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="16" :y-gap="16">
      <n-grid-item>
        <div class="dash-kpi clickable" @click="router.push({ name: 'accounts' })">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('overview.kpiBalance') }}</span>
            <div class="dash-kpi-icon emerald">
              <n-icon :size="18"><WalletOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ state.cu_balance !== null && state.cu_balance !== undefined ? state.cu_balance.toFixed(2) : '--' }}</span>
            <span v-if="state.cu_balance !== null" class="dash-kpi-unit">CU</span>
          </div>
          <div class="dash-kpi-sub">
            {{
              t('overview.kpiBalanceSub', {
                auth: authenticatedAccounts.length,
                total: accounts.length,
                days: estDaysAt8h,
              })
            }}
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('overview.kpiRate') }}</span>
            <div class="dash-kpi-icon amber">
              <n-icon :size="18"><FlashOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ state.cu_rate !== null && state.cu_rate !== undefined ? state.cu_rate.toFixed(2) : '--' }}</span>
            <span v-if="state.cu_rate !== null" class="dash-kpi-unit">{{ t('common.cuPerHr') }}</span>
          </div>
          <div class="dash-kpi-sub">
            {{ t('overview.kpiAssignments', { n: state.active_assignments }) }}
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi clickable" @click="router.push({ name: 'deploy' })">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('overview.kpiModels') }}</span>
            <div class="dash-kpi-icon blue">
              <n-icon :size="18"><HardwareChipOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ runningInstances.length }} / {{ instances.length }}</span>
            <n-tag
              v-if="state.active_gpu"
              type="success"
              size="tiny"
              round
              :bordered="false"
            >
              {{ state.active_gpu }}
            </n-tag>
          </div>
          <div class="dash-kpi-sub">
            {{ t('overview.kpiModelsSub', { running: runningInstances.length, total: instances.length }) }}
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi clickable" @click="router.push({ name: 'keys' })">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('overview.kpiCalls') }}</span>
            <div class="dash-kpi-icon violet">
              <n-icon :size="18"><PulseOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ state.total_api_requests || 0 }}</span>
            <span class="dash-kpi-unit">{{ locale === 'zh' ? '次' : 'reqs' }}</span>
          </div>
          <div class="dash-kpi-sub">
            <n-tag :type="requireApiKey ? 'info' : 'default'" size="tiny" :bordered="false" round>
              {{ requireApiKey ? t('overview.kpiAuthOn', { n: enabledKeys.length }) : t('overview.kpiAuthOff') }}
            </n-tag>
          </div>
        </div>
      </n-grid-item>
    </n-grid>

    <!-- Row 2: Sub2API 2-Column Visual Analytics (7 + 5) -->
    <n-grid cols="1 l:12" responsive="screen" :x-gap="16" :y-gap="16">
      <!-- Left: Account Quota Distribution & Active Cloud Sessions -->
      <n-grid-item :span="7">
        <n-card :title="t('overview.quotaCardTitle')" size="medium" style="height: 100%">
          <template #header-extra>
            <n-space :size="8">
              <n-button
                v-if="state.authenticated && state.active_assignments > 0"
                size="tiny"
                type="error"
                secondary
                :disabled="busy"
                @click="confirmStopAll"
              >
                <template #icon><n-icon><WarningOutline /></n-icon></template>
                {{ t('overview.stopAll') }}
              </n-button>
              <n-button size="tiny" secondary @click="router.push({ name: 'accounts' })">
                <template #icon><n-icon><PeopleOutline /></n-icon></template>
                {{ t('overview.manageAccounts') }}
              </n-button>
            </n-space>
          </template>

          <n-space vertical :size="14">
            <!-- Account Quota Progress Bars -->
            <div class="acct-dist-list">
              <div
                v-for="acc in accounts"
                :key="acc.id"
                class="acct-dist-row"
                @click="router.push({ name: 'accounts' })"
              >
                <div class="acct-dist-head">
                  <div class="acct-dist-left">
                    <span class="status-dot" :class="acc.runtime.authenticated ? 'online' : 'idle'" />
                    <span class="acct-dist-name">{{ acc.name }}</span>
                    <span v-if="acc.email" class="acct-dist-email mono">{{ acc.email }}</span>
                  </div>
                  <div class="acct-dist-right tabular">
                    <strong>
                      {{
                        acc.runtime.cu_balance !== null && acc.runtime.cu_balance !== undefined
                          ? `${acc.runtime.cu_balance.toFixed(2)} CU`
                          : t('accounts.unauthed')
                      }}
                    </strong>
                    <span v-if="acc.runtime.authenticated && totalBalanceNum > 0" class="acct-dist-pct">
                      {{ t('overview.quotaShare', { pct: accountSharePct(acc.runtime.cu_balance) }) }}
                    </span>
                  </div>
                </div>
                <div class="acct-bar-track">
                  <div
                    class="acct-bar-fill"
                    :style="{ width: acc.runtime.authenticated ? `${accountSharePct(acc.runtime.cu_balance)}%` : '0%' }"
                  />
                </div>
                <div class="acct-dist-foot">
                  <n-space :size="4" wrap>
                    <n-tag
                      v-for="(info, gk) in acc.runtime.gpu_availability"
                      :key="gk"
                      v-show="info.available"
                      size="tiny"
                      :bordered="false"
                      type="success"
                    >
                      {{ gk }}
                    </n-tag>
                  </n-space>
                  <span class="tbl-muted tabular">
                    {{ (acc.runtime.cu_rate || 0).toFixed(2) }} {{ t('common.cuPerHr') }} ·
                    {{ acc.runtime.active_assignments }} {{ locale === 'zh' ? '节点' : 'VM' }}
                  </span>
                </div>
              </div>
            </div>

            <!-- Active Sessions Compact Section -->
            <div class="sub-block">
              <div class="sub-block-title">{{ t('overview.activeSessionsSub') }}</div>
              <n-data-table
                v-if="state.sessions_detail?.length"
                :columns="sessionColumns"
                :data="state.sessions_detail"
                size="small"
                :bordered="false"
              />
              <div v-else class="compact-empty">
                <span class="status-dot idle" />
                <span>{{ t('overview.noSessionsCompact') }}</span>
              </div>
            </div>
          </n-space>
        </n-card>
      </n-grid-item>

      <!-- Right: Gateway Health & Quick Connect -->
      <n-grid-item :span="5">
        <n-card :title="t('overview.gatewayCardTitle')" size="medium" style="height: 100%">
          <template #header-extra>
            <n-button size="tiny" secondary @click="openSnippets()">
              <template #icon><n-icon><CodeSlashOutline /></n-icon></template>
              {{ t('overview.snippets') }}
            </n-button>
          </template>

          <n-space vertical :size="14">
            <div class="gateway-url-box">
              <div class="gateway-url-label">{{ t('overview.gatewayAddress') }}</div>
              <div class="gateway-url-row">
                <code class="mono gateway-url-text">{{ apiBaseUrl }}</code>
                <n-button size="tiny" secondary @click="copyText(apiBaseUrl, 'Base URL')">
                  <template #icon><n-icon><CopyOutline /></n-icon></template>
                  {{ t('common.copy') }}
                </n-button>
              </div>
            </div>

            <div class="health-list">
              <div class="health-row">
                <span class="health-label">{{ t('overview.healthGateway') }}</span>
                <n-tag :type="runningInstances.length > 0 ? 'success' : 'default'" size="small" round :bordered="false">
                  {{
                    runningInstances.length > 0
                      ? t('overview.gatewayReady', { n: runningInstances.length })
                      : t('overview.gatewayIdle')
                  }}
                </n-tag>
              </div>
              <div class="health-row">
                <span class="health-label">{{ t('overview.healthAuth') }}</span>
                <n-tag :type="requireApiKey ? 'info' : 'warning'" size="small" round :bordered="false">
                  {{ requireApiKey ? t('overview.kpiAuthOn', { n: enabledKeys.length }) : t('overview.kpiAuthOff') }}
                </n-tag>
              </div>
              <div class="health-row">
                <span class="health-label">{{ t('overview.healthSchedule') }}</span>
                <span class="health-val tabular">
                  {{ t('overview.healthScheduleVal', { on: scheduledCount, total: instances.length }) }}
                </span>
              </div>
              <div class="health-row">
                <span class="health-label">{{ t('overview.healthAccounts') }}</span>
                <span class="health-val tabular">{{ authenticatedAccounts.length }} / {{ accounts.length }}</span>
              </div>
            </div>

            <n-space :size="8" wrap>
              <n-button size="small" type="primary" @click="goNewModel">
                <template #icon><n-icon><AddOutline /></n-icon></template>
                {{ t('overview.newModel') }}
              </n-button>
              <n-button size="small" secondary @click="router.push({ name: 'keys' })">
                <template #icon><n-icon><KeyOutline /></n-icon></template>
                {{ t('overview.manageKeys') }}
              </n-button>
            </n-space>
          </n-space>
        </n-card>
      </n-grid-item>
    </n-grid>

    <!-- Row 3: Clean Structured Model Instances Table -->
    <n-card :title="t('overview.modelsTitle')" size="medium">
      <template #header-extra>
        <n-button size="small" type="primary" @click="goNewModel">
          <template #icon><n-icon><AddOutline /></n-icon></template>
          {{ t('overview.newModel') }}
        </n-button>
      </template>

      <n-data-table
        v-if="instances.length"
        :columns="modelColumns"
        :data="instances"
        :row-key="(r: ModelInstance) => r.id"
        size="small"
        :bordered="false"
        :scroll-x="960"
      />
      <n-empty v-else :description="t('overview.emptyModels')" style="padding: 28px 0" />
    </n-card>

    <!-- Multi-Model Integration Snippets Modal -->
    <n-modal
      v-model:show="showSnippetModal"
      preset="card"
      :title="t('overview.snippetModalTitle')"
      style="max-width: 720px; width: 92vw"
    >
      <n-space vertical :size="12">
        <n-grid cols="1 s:2" responsive="screen" :x-gap="12" :y-gap="8">
          <n-grid-item>
            <n-select
              v-model:value="snippetModelAlias"
              :options="snippetModelOptions"
              size="small"
              :placeholder="t('keys.selectModel')"
            />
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
              <n-button size="small" secondary @click="copyText(curlSnippet, 'cURL')">
                {{ t('common.copy') }} cURL
              </n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="python" tab="Python OpenAI SDK">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ pythonSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(pythonSnippet, 'Python SDK')">
                {{ t('common.copy') }} Python
              </n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="client" tab="Codex / Cherry Studio / Chatbox">
            <n-descriptions bordered :column="1" label-placement="left" size="small">
              <n-descriptions-item label="Base URL">
                <span class="mono">{{ apiBaseUrl }}</span>
              </n-descriptions-item>
              <n-descriptions-item label="API Key">
                <span class="mono">
                  {{
                    effectiveSnippetKey ||
                    (requireApiKey
                      ? locale === 'zh'
                        ? '请先在「API 密钥鉴权」创建密钥'
                        : 'Create an API key first'
                      : locale === 'zh'
                        ? '任意填写（当前未开启强制鉴权）'
                        : 'Any value (auth disabled)')
                  }}
                </span>
              </n-descriptions-item>
              <n-descriptions-item label="Model ID">
                <span class="mono">{{ effectiveSnippetModel }}</span>
              </n-descriptions-item>
            </n-descriptions>
          </n-tab-pane>
        </n-tabs>
      </n-space>
    </n-modal>
  </n-space>
</template>

<style scoped>
.acct-dist-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.acct-dist-row {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid rgba(128, 128, 128, 0.16);
  background: rgba(128, 128, 128, 0.04);
  display: flex;
  flex-direction: column;
  gap: 8px;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.acct-dist-row:hover {
  border-color: rgba(37, 99, 235, 0.45);
}

.acct-dist-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.acct-dist-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.acct-dist-name {
  font-weight: 600;
  font-size: 13.5px;
}

.acct-dist-email {
  font-size: 12px;
  opacity: 0.62;
}

.acct-dist-right {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 13.5px;
}

.acct-dist-pct {
  font-size: 11.5px;
  opacity: 0.6;
}

.acct-bar-track {
  height: 6px;
  border-radius: 999px;
  background: rgba(128, 128, 128, 0.14);
  overflow: hidden;
}

.acct-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #10b981 0%, #3b82f6 100%);
  transition: width 0.3s ease;
}

.acct-dist-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.sub-block {
  border-top: 1px solid rgba(128, 128, 128, 0.14);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sub-block-title {
  font-size: 12.5px;
  font-weight: 600;
  opacity: 0.72;
}

.compact-empty {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: rgba(128, 128, 128, 0.06);
  font-size: 12.5px;
  opacity: 0.72;
}

.gateway-url-box {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid rgba(37, 99, 235, 0.22);
  background: rgba(37, 99, 235, 0.06);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.gateway-url-label {
  font-size: 11.5px;
  opacity: 0.7;
}

.gateway-url-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.gateway-url-text {
  font-size: 12.5px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.health-list {
  display: flex;
  flex-direction: column;
}

.health-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 9px 2px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.12);
  font-size: 13px;
}

.health-row:last-child {
  border-bottom: none;
}

.health-label {
  opacity: 0.72;
}

.health-val {
  font-weight: 600;
}

:deep(.tbl-model-cell) {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

:deep(.tbl-model-name) {
  font-weight: 600;
  font-size: 13.5px;
}

:deep(.tbl-model-sub) {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

:deep(.id-chip) {
  cursor: pointer;
  padding: 1px 6px;
  border-radius: 5px;
  font-size: 11.5px;
  background: rgba(37, 99, 235, 0.12);
  color: #3b82f6;
  flex-shrink: 0;
}

:deep(.repo-sub) {
  font-size: 11.5px;
  opacity: 0.58;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 240px;
}

:deep(.tbl-stack) {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

:deep(.tbl-muted) {
  font-size: 11.5px;
  opacity: 0.62;
}

:deep(.tbl-err) {
  font-size: 11.5px;
  color: #ef4444;
  max-width: 170px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
