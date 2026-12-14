<script setup lang="ts">
import { computed, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NTag, useDialog, useMessage, type DataTableColumns } from 'naive-ui'
import {
  AddOutline,
  ArrowForwardOutline,
  ChatbubblesOutline,
  CodeSlashOutline,
  CubeOutline,
  FlashOutline,
  HardwareChipOutline,
  PeopleOutline,
  PlayOutline,
  PowerOutline,
  PulseOutline,
  RefreshOutline,
  RocketOutline,
  TimeOutline,
} from '@vicons/ionicons5'
import { api, type DashboardAnalytics, type ModelInstance, type RecentRequestItem } from '../api'
import {
  accounts,
  apiBaseUrl,
  apiKeys,
  applySnapshot,
  authenticatedAccounts,
  busy,
  fetchStatus,
  getAccountById,
  instances,
  isInstanceBusy,
  phaseMetaFor,
  runningInstances,
  state,
} from '../store'
import { locale, t } from '../i18n'
import ModelDistributionChart from '../components/charts/ModelDistributionChart.vue'
import TokenUsageTrend from '../components/charts/TokenUsageTrend.vue'
import LatencyAndKeyChart from '../components/charts/LatencyAndKeyChart.vue'

const router = useRouter()
const message = useMessage()
const dialog = useDialog()

const rangeKey = ref<'1h' | '24h' | '7d' | '30d'>('24h')
const granularity = ref<'auto' | 'hour' | 'day'>('auto')
const chartsLoading = ref(false)
const analytics = ref<DashboardAnalytics | null>(null)
const showSnippetModal = ref(false)
const snippetModelAlias = ref('')
const snippetApiKey = ref('')
let refreshTimer: number | null = null

const enabledKeys = computed(() => apiKeys.value.filter((k) => k.enabled))
const summary = computed(() => analytics.value?.summary)
const totalErrors = computed(
  () => (summary.value?.status_breakdown?.['4xx'] || 0) + (summary.value?.status_breakdown?.['5xx'] || 0)
)
const orphanedSessions = computed(() =>
  (state.value?.sessions_detail || []).filter((s) => Boolean(s.orphaned))
)
const releasingOrphans = ref(false)

async function releaseAllOrphans() {
  if (!orphanedSessions.value.length) return
  releasingOrphans.value = true
  try {
    let lastSnap: any = null
    for (const s of orphanedSessions.value) {
      const accId = s.account_id || accounts.value[0]?.id || 'default'
      lastSnap = await api.stopAccountSession(accId, {
        target: '',
        endpoint: s.endpoint || s.name,
      })
    }
    if (lastSnap) applySnapshot(lastSnap, false)
    message.success(
      locale.value === 'zh'
        ? '已释放所有孤儿云端 GPU 会话并停止计费'
        : 'Released all orphaned cloud GPU sessions'
    )
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '释放失败' : 'Release failed'))
  } finally {
    releasingOrphans.value = false
  }
}

const rangeOptions = computed(() =>
  locale.value === 'zh'
    ? [
        { label: '1 小时', value: '1h' as const },
        { label: '24 小时', value: '24h' as const },
        { label: '7 天', value: '7d' as const },
        { label: '30 天', value: '30d' as const },
      ]
    : [
        { label: '1H', value: '1h' as const },
        { label: '24H', value: '24h' as const },
        { label: '7D', value: '7d' as const },
        { label: '30D', value: '30d' as const },
      ]
)

function fmtCompact(n?: number | null): string {
  const v = Number(n || 0)
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}K`
  return String(v)
}

function fmtDuration(ms?: number | null): string {
  const v = Number(ms || 0)
  if (v <= 0) return '0 ms'
  if (v >= 1000) return `${(v / 1000).toFixed(2)} s`
  return `${Math.round(v)} ms`
}

function dotClassFor(phase?: string): string {
  if (phase === 'running') return 'online'
  if (phase === 'deploying' || phase === 'starting') return 'busy'
  if (phase === 'paused' || phase === 'stopping') return 'warn'
  if (phase === 'error') return 'error'
  return 'idle'
}

async function loadAnalytics(silent = false) {
  if (!silent) chartsLoading.value = true
  try {
    analytics.value = await api.dashboardAnalytics(rangeKey.value, granularity.value)
  } catch (err: any) {
    if (!silent) message.error(err.message || 'Load analytics failed')
  } finally {
    chartsLoading.value = false
  }
}

watch([rangeKey, granularity], () => {
  loadAnalytics(false)
})

onMounted(() => {
  loadAnalytics(false)
  refreshTimer = window.setInterval(() => {
    loadAnalytics(true)
  }, 10000)
})

onBeforeUnmount(() => {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
})

async function quickAction(inst: ModelInstance, action: 'deploy' | 'start' | 'stop') {
  if (action === 'stop') {
    dialog.warning({
      title: locale.value === 'zh' ? `释放「${inst.name}」GPU？` : `Release GPU for "${inst.name}"?`,
      content:
        locale.value === 'zh'
          ? `将终止 Colab 会话 ${inst.config.session} 并停止计费（0 CU/时）。`
          : `Stops Colab session ${inst.config.session} and halts billing.`,
      positiveText: t('common.confirm'),
      negativeText: t('common.cancel'),
      onPositiveClick: async () => {
        if (busy.value) return
        busy.value = true
        try {
          applySnapshot(await api.stopInstance(inst.id), false)
          message.success(locale.value === 'zh' ? '已释放云端 GPU' : 'GPU released')
        } catch (err: any) {
          message.error(err.message || 'Action failed')
        } finally {
          busy.value = false
        }
      },
    })
    return
  }

  busy.value = true
  try {
    if (action === 'deploy') {
      await api.deployInstance(inst.id, { recreate_vm: false })
      await fetchStatus(false, false)
      message.info(
        locale.value === 'zh' ? `已触发「${inst.name}」部署，可在实时终端查看进度` : `Deploying ${inst.name}...`
      )
    } else if (action === 'start') {
      await api.startInstance(inst.id)
      await fetchStatus(false, false)
      message.info(locale.value === 'zh' ? `正在启动「${inst.name}」...` : `Starting ${inst.name}...`)
    }
  } catch (err: any) {
    message.error(err.message || 'Action failed')
  } finally {
    busy.value = false
  }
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
const gatewayOrigin = computed(() => apiBaseUrl.value.replace(/\/v1\/?$/, ''))

const curlSnippet = computed(() => {
  const keyHeader = effectiveSnippetKey.value
    ? ` \\\n  -H "Authorization: Bearer ${effectiveSnippetKey.value}"`
    : ''
  return `curl ${apiBaseUrl.value}/chat/completions \\
  -H "Content-Type: application/json"${keyHeader} \\
  -d '{
    "model": "${effectiveSnippetModel.value}",
    "messages": [{"role": "user", "content": "Hello"}],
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

const anthropicSnippet = computed(() => {
  const key = effectiveSnippetKey.value || 'not-needed'
  return `# Claude Code / Anthropic SDK
export ANTHROPIC_BASE_URL="${gatewayOrigin.value}"
export ANTHROPIC_API_KEY="${key}"

from anthropic import Anthropic
client = Anthropic(base_url="${gatewayOrigin.value}", api_key="${key}")
msg = client.messages.create(
    model="${effectiveSnippetModel.value}",
    max_tokens=1024,
    messages=[{"role": "user", "content": "Hello"}],
)
print(msg.content[0].text)`
})

const geminiSnippet = computed(() => {
  const key = effectiveSnippetKey.value || 'not-needed'
  return `# Google Gemini v1beta REST
curl "${gatewayOrigin.value}/v1beta/models/${effectiveSnippetModel.value}:generateContent?key=${key}" \\
  -H "Content-Type: application/json" \\
  -d '{"contents": [{"role": "user", "parts": [{"text": "Hello"}]}]}'`
})

function openSnippets() {
  snippetModelAlias.value = runningInstances.value[0]?.model_alias || instances.value[0]?.model_alias || ''
  snippetApiKey.value = enabledKeys.value[0]?.key || ''
  showSnippetModal.value = true
}

async function copyText(val: string, label: string) {
  try {
    await navigator.clipboard.writeText(val)
    message.success(t('common.copied', { label }))
  } catch {
    message.info(val)
  }
}

const recentColumns = computed<DataTableColumns<RecentRequestItem>>(() => [
  {
    title: locale.value === 'zh' ? '时间' : 'Time',
    key: 'ts',
    width: 125,
    render: (row) => h('span', { class: 'mono tabular', style: 'font-size: 12px; color: var(--text-muted)' }, row.ts),
  },
  {
    title: locale.value === 'zh' ? '状态' : 'Status',
    key: 'status_code',
    width: 78,
    render: (row) => {
      const type =
        row.status_code >= 500
          ? 'error'
          : row.status_code >= 400
            ? 'warning'
            : 'success'
      return h(NTag, { type, size: 'small', bordered: false }, { default: () => String(row.status_code) })
    },
  },
  {
    title: locale.value === 'zh' ? '模型' : 'Model',
    key: 'model',
    minWidth: 180,
    ellipsis: { tooltip: true },
    render: (row) => h('code', { class: 'mono', style: 'font-size: 12px' }, row.model),
  },
  {
    title: locale.value === 'zh' ? 'API 密钥' : 'API Key',
    key: 'api_key_name',
    width: 135,
    ellipsis: { tooltip: true },
  },
  {
    title: locale.value === 'zh' ? '接口路径' : 'Endpoint',
    key: 'path',
    width: 165,
    render: (row) => h('span', { class: 'mono', style: 'font-size: 11.5px; color: var(--text-muted)' }, row.path),
  },
  {
    title: locale.value === 'zh' ? 'Token（入 / 出）' : 'Tokens (In / Out)',
    key: 'total_tokens',
    width: 145,
    render: (row) =>
      h(
        'span',
        { class: 'tabular', style: 'font-size: 12px' },
        row.total_tokens > 0 ? `${fmtCompact(row.prompt_tokens)} / ${fmtCompact(row.completion_tokens)}` : '--'
      ),
  },
  {
    title: locale.value === 'zh' ? '耗时 / 速率' : 'Latency / Speed',
    key: 'duration_ms',
    width: 140,
    render: (row) =>
      h(
        'span',
        { class: 'tabular', style: 'font-size: 12px' },
        row.tps > 0 ? `${fmtDuration(row.duration_ms)} · ${row.tps} t/s` : fmtDuration(row.duration_ms)
      ),
  },
  {
    title: locale.value === 'zh' ? '模式 / 错误' : 'Mode / Info',
    key: 'error',
    minWidth: 120,
    ellipsis: { tooltip: true },
    render: (row) =>
      row.error
        ? h('span', { style: 'color: var(--status-err); font-size: 12px' }, row.error)
        : h(
            'span',
            { style: 'font-size: 11.5px; color: var(--text-muted)' },
            row.stream ? (locale.value === 'zh' ? '流式 SSE' : 'Stream') : (locale.value === 'zh' ? '同步' : 'Sync')
          ),
  },
])
</script>

<template>
  <div v-if="state" class="ov-stack">
    <!-- Onboarding banner only when unauthenticated -->
    <div v-if="authenticatedAccounts.length === 0" class="v-surface onboard-banner">
      <div class="onboard-left">
        <span class="status-dot warn" />
        <div>
          <div class="onboard-title">{{ t('overview.needLoginTitle') }}</div>
          <div class="onboard-desc">{{ t('overview.needLoginDesc') }}</div>
        </div>
      </div>
      <n-button size="small" type="primary" @click="router.push({ name: 'accounts' })">
        <template #icon><n-icon><PeopleOutline /></n-icon></template>
        {{ t('overview.goAccounts') }}
      </n-button>
    </div>

    <!-- Orphaned / Unmanaged Cloud GPU Billing Warning -->
    <div v-if="orphanedSessions.length > 0" class="v-surface onboard-banner orphan-banner">
      <div class="onboard-left">
        <span class="status-dot error" />
        <div>
          <div class="onboard-title">
            {{
              locale === 'zh'
                ? `检测到 ${orphanedSessions.length} 个未托管的孤儿/网页端 Colab GPU 正在计费（${(state.cu_rate || 0).toFixed(2)} CU/时）`
                : `${orphanedSessions.length} orphaned/web Colab GPU session(s) still billing (${(state.cu_rate || 0).toFixed(2)} CU/hr)`
            }}
          </div>
          <div class="onboard-desc mono">
            {{ orphanedSessions.map((s) => `${s.endpoint || s.name} (${s.hardware || 'GPU'})`).join(' · ') }}
          </div>
        </div>
      </div>
      <n-button size="small" type="error" :loading="releasingOrphans" @click="releaseAllOrphans">
        <template #icon><n-icon><PowerOutline /></n-icon></template>
        {{ locale === 'zh' ? '一键释放孤儿 GPU' : 'Release Orphaned GPU' }}
      </n-button>
    </div>

    <!-- Top Inline Toolbar (No extra card wrapper) -->
    <div class="v-page-bar">
      <div class="toolbar-left">
        <div class="v-seg">
          <button
            v-for="opt in rangeOptions"
            :key="opt.value"
            class="v-seg-btn"
            :class="{ active: rangeKey === opt.value }"
            @click="rangeKey = opt.value"
          >
            {{ opt.label }}
          </button>
        </div>

        <n-select
          v-if="rangeKey !== '1h'"
          v-model:value="granularity"
          size="small"
          style="width: 98px"
          :options="[
            { label: locale === 'zh' ? '自动粒度' : 'Auto', value: 'auto' },
            { label: locale === 'zh' ? '按小时' : 'Hourly', value: 'hour' },
            { label: locale === 'zh' ? '按天' : 'Daily', value: 'day' },
          ]"
        />

        <n-button size="small" secondary :loading="chartsLoading" @click="loadAnalytics(false)">
          <template #icon><n-icon><RefreshOutline /></n-icon></template>
          {{ locale === 'zh' ? '刷新' : 'Refresh' }}
        </n-button>
      </div>

      <div class="toolbar-right">
        <n-button size="small" secondary @click="openSnippets">
          <template #icon><n-icon><CodeSlashOutline /></n-icon></template>
          {{ t('overview.snippets') }}
        </n-button>
        <n-button size="small" type="primary" @click="router.push({ name: 'deploy', query: { new: '1' } })">
          <template #icon><n-icon><AddOutline /></n-icon></template>
          {{ locale === 'zh' ? '新增模型' : 'New Model' }}
        </n-button>
      </div>
    </div>

    <!-- Row 1: 4 High-Density Precision KPI Cards -->
    <div class="kpi-grid">
      <!-- KPI 1: Requests & Success Rate -->
      <div class="v-kpi">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '今日请求量' : 'Today Requests' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><PulseOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtCompact(summary?.today_requests) }}</div>
          <span
            class="v-kpi-badge"
            :class="(summary?.today_success_rate ?? 100) >= 95 ? 'ok' : 'err'"
          >
            {{ summary?.today_success_rate ?? 100 }}% {{ locale === 'zh' ? '成功' : 'OK' }}
          </span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>{{ locale === 'zh' ? '累计' : 'Total' }} <strong>{{ fmtCompact(summary?.total_requests) }}</strong></span>
          <span>
            2xx:{{ summary?.status_breakdown?.['2xx'] ?? 0 }} ·
            {{ locale === 'zh' ? '异常' : 'Err' }}:{{ totalErrors }}
          </span>
        </div>
      </div>

      <!-- KPI 2: Token Throughput -->
      <div class="v-kpi">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '今日 Token 消耗' : 'Today Tokens' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><CubeOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtCompact(summary?.today_tokens) }}</div>
          <span class="v-kpi-badge neutral">{{ fmtCompact(summary?.tpm) }} TPM</span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>
            {{ locale === 'zh' ? '入' : 'In' }} <strong>{{ fmtCompact(summary?.today_prompt_tokens) }}</strong> /
            {{ locale === 'zh' ? '出' : 'Out' }} <strong>{{ fmtCompact(summary?.today_completion_tokens) }}</strong>
          </span>
          <span>{{ locale === 'zh' ? '累计' : 'All' }} {{ fmtCompact(summary?.total_tokens) }}</span>
        </div>
      </div>

      <!-- KPI 3: Latency & RPM -->
      <div class="v-kpi">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '平均响应延迟' : 'Avg Latency' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><TimeOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtDuration(summary?.avg_duration_ms) }}</div>
          <span class="v-kpi-badge neutral">P95 {{ fmtDuration(summary?.p95_duration_ms) }}</span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>{{ locale === 'zh' ? '实时速率' : 'Live Rate' }} <strong>{{ summary?.rpm ?? 0 }} RPM</strong></span>
          <span>{{ locale === 'zh' ? '近 5 分钟均值' : '5m window' }}</span>
        </div>
      </div>

      <!-- KPI 4: Compute Balance & Active GPUs -->
      <div class="v-kpi clickable" @click="router.push({ name: 'accounts' })">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '算力总额与节点' : 'Compute & Nodes' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><HardwareChipOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">
            <span>{{ state.cu_balance !== null && state.cu_balance !== undefined ? state.cu_balance.toFixed(1) : '--' }}</span>
            <span class="v-kpi-unit">CU</span>
          </div>
          <span class="v-kpi-badge" :class="runningInstances.length > 0 ? 'ok' : 'neutral'">
            {{ state.active_gpu || (locale === 'zh' ? '待机中' : 'Standby') }}
          </span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>
            {{ locale === 'zh' ? '模型' : 'Models' }} <strong>{{ runningInstances.length }}/{{ instances.length }}</strong> ·
            {{ locale === 'zh' ? '账号' : 'Acct' }} {{ authenticatedAccounts.length }}/{{ accounts.length }}
          </span>
          <span>{{ (state.cu_rate || 0).toFixed(2) }} {{ t('common.cuPerHr') }}</span>
        </div>
      </div>
    </div>

    <!-- Row 2: Asymmetric 2:1 Hero Analytics -->
    <div class="hero-charts-grid">
      <TokenUsageTrend
        :trend="analytics?.trend || []"
        :loading="chartsLoading"
        @open-chat="router.push({ name: 'chat' })"
        @open-snippets="openSnippets"
      />
      <ModelDistributionChart
        :items="analytics?.model_distribution || []"
        :loading="chartsLoading"
      />
    </div>

    <!-- Row 3: 1:1 Secondary Analytics + Quick Models Control -->
    <div class="secondary-grid">
      <LatencyAndKeyChart
        :trend="analytics?.trend || []"
        :key-dist="analytics?.key_distribution || []"
        :loading="chartsLoading"
      />

      <!-- Quick Models Status & Control Card -->
      <div class="v-surface models-quick-card">
        <div class="v-surface-head">
          <div>
            <div class="v-surface-title">
              {{ locale === 'zh' ? '云端模型实例速览' : 'Model Instances' }}
            </div>
            <div class="v-surface-sub">
              {{
                locale === 'zh'
                  ? `已配置 ${instances.length} 台 · 运行中 ${runningInstances.length} 台`
                  : `${runningInstances.length} running of ${instances.length} configured`
              }}
            </div>
          </div>
          <button class="text-link-btn" @click="router.push({ name: 'deploy' })">
            <span>{{ locale === 'zh' ? '管理全部' : 'Manage' }}</span>
            <n-icon :size="13"><ArrowForwardOutline /></n-icon>
          </button>
        </div>

        <div class="models-quick-list">
          <div v-if="!instances.length" class="models-quick-empty">
            {{ t('overview.emptyModels') }}
          </div>
          <div v-for="inst in instances" :key="inst.id" class="mq-row">
            <div class="mq-left" @click="router.push({ name: 'deploy', query: { instance: inst.id } })">
              <span class="status-dot" :class="dotClassFor(inst.runtime.phase)" />
              <div class="mq-info">
                <div class="mq-name-row">
                  <span class="mq-name">{{ inst.name }}</span>
                  <span class="mq-gpu mono">{{ inst.runtime.active_gpu || inst.config.gpu }}</span>
                </div>
                <div class="mq-meta mono">
                  <span>{{ inst.model_alias }}</span>
                  <span>·</span>
                  <span>{{ getAccountById(inst.config.account_id)?.name || inst.config.account_id }}</span>
                  <span>·</span>
                  <span>ctx {{ inst.config.ctx_size }}</span>
                </div>
              </div>
            </div>

            <div class="mq-actions">
              <n-button
                v-if="inst.runtime.phase === 'running'"
                size="tiny"
                secondary
                @click="router.push({ name: 'chat', query: { instance: inst.id } })"
              >
                <template #icon><n-icon><ChatbubblesOutline /></n-icon></template>
                {{ t('overview.btnChat') }}
              </n-button>

              <n-button
                v-else-if="inst.runtime.phase === 'paused'"
                size="tiny"
                type="primary"
                :disabled="busy || isInstanceBusy(inst)"
                @click="quickAction(inst, 'start')"
              >
                <template #icon><n-icon><PlayOutline /></n-icon></template>
                {{ locale === 'zh' ? '恢复' : 'Start' }}
              </n-button>

              <n-button
                v-else
                size="tiny"
                type="primary"
                :disabled="busy || isInstanceBusy(inst)"
                @click="quickAction(inst, 'deploy')"
              >
                <template #icon><n-icon><RocketOutline /></n-icon></template>
                {{ t('overview.btnDeploy') }}
              </n-button>

              <n-button
                v-if="inst.runtime.phase === 'running' || inst.runtime.phase === 'paused'"
                size="tiny"
                quaternary
                type="error"
                :disabled="busy || isInstanceBusy(inst)"
                :title="t('overview.btnStop')"
                @click="quickAction(inst, 'stop')"
              >
                <template #icon><n-icon><PowerOutline /></n-icon></template>
              </n-button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Row 4: Recent Requests Live Status Log -->
    <div class="v-surface">
      <div class="v-surface-head">
        <div>
          <div class="v-surface-title">
            {{ locale === 'zh' ? '最近请求状态流水' : 'Recent Request Log' }}
            <span class="count-chip tabular">{{ analytics?.recent_requests?.length || 0 }}</span>
          </div>
          <div class="v-surface-sub">
            {{ locale === 'zh' ? '实时记录 OpenAI 网关与对话工作台的每一次推理调用' : 'Every inference call across the OpenAI gateway & Playground' }}
          </div>
        </div>

        <button class="text-link-btn" @click="router.push({ name: 'usage' })">
          <span>{{ locale === 'zh' ? '查看全部使用记录' : 'All Usage Logs' }}</span>
          <n-icon :size="13"><ArrowForwardOutline /></n-icon>
        </button>
      </div>

      <div v-if="analytics?.recent_requests?.length" class="table-wrap">
        <n-data-table
          :columns="recentColumns"
          :data="analytics.recent_requests"
          size="small"
          :bordered="false"
          :scroll-x="960"
          :pagination="{ pageSize: 10 }"
        />
      </div>
      <div v-else class="table-empty">
        <div class="table-empty-title">
          {{ locale === 'zh' ? '暂无 API 请求流水' : 'No request logs yet' }}
        </div>
        <div class="table-empty-desc">
          {{
            locale === 'zh'
              ? '使用外部客户端调用 OpenAI 网关或在「对话工作台」发送测试消息后，将在此实时显示状态码、Token 与耗时。'
              : 'Calls via the OpenAI gateway or Playground will appear here with status codes, tokens, and latency.'
          }}
        </div>
      </div>
    </div>

    <!-- Integration Snippets Modal -->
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
          <n-tab-pane name="python" tab="OpenAI SDK">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ pythonSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(pythonSnippet, 'OpenAI Python')">
                {{ t('common.copy') }} OpenAI
              </n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="anthropic" tab="Anthropic / Claude Code">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ anthropicSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(anthropicSnippet, 'Anthropic')">
                {{ t('common.copy') }} Anthropic
              </n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="gemini" tab="Google Gemini">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ geminiSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(geminiSnippet, 'Gemini')">
                {{ t('common.copy') }} Gemini
              </n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="curl" tab="cURL">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ curlSnippet }}</pre>
              <n-button size="small" secondary @click="copyText(curlSnippet, 'cURL')">
                {{ t('common.copy') }} cURL
              </n-button>
            </n-space>
          </n-tab-pane>
        </n-tabs>
      </n-space>
    </n-modal>
  </div>
</template>

<style scoped>
.ov-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.onboard-banner {
  padding: 14px 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.orphan-banner {
  border-color: var(--status-err-soft);
  background: var(--status-err-soft);
}

.onboard-left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.onboard-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.onboard-desc {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 2px;
}

.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 4-column KPI grid */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

@media (max-width: 1120px) {
  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 600px) {
  .kpi-grid {
    grid-template-columns: 1fr;
  }
}

/* 2:1 Asymmetric Hero Charts */
.hero-charts-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.65fr) minmax(0, 1fr);
  gap: 14px;
}

/* 1:1 Secondary Row */
.secondary-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 14px;
}

@media (max-width: 1024px) {
  .hero-charts-grid,
  .secondary-grid {
    grid-template-columns: 1fr;
  }
}

.text-link-btn {
  border: none;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 6px;
  border-radius: 6px;
  cursor: pointer;
  transition: color 0.14s ease, background-color 0.14s ease;
}

.text-link-btn:hover {
  color: var(--text-primary);
  background: var(--bg-subtle);
}

/* Models Quick Control */
.models-quick-card {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.models-quick-list {
  display: flex;
  flex-direction: column;
  flex: 1;
}

.models-quick-empty {
  padding: 40px 18px;
  text-align: center;
  font-size: 12.5px;
  color: var(--text-muted);
}

.mq-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 18px;
  border-bottom: 1px solid var(--border-hairline);
  transition: background-color 0.14s ease;
}

.mq-row:last-child {
  border-bottom: none;
}

.mq-row:hover {
  background: var(--bg-subtle);
}

.mq-left {
  display: flex;
  align-items: center;
  gap: 11px;
  min-width: 0;
  flex: 1;
  cursor: pointer;
}

.mq-info {
  min-width: 0;
  flex: 1;
}

.mq-name-row {
  display: flex;
  align-items: center;
  gap: 7px;
}

.mq-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mq-gpu {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--bg-subtle);
  border: 1px solid var(--border-hairline);
  color: var(--text-secondary);
  flex-shrink: 0;
}

.mq-meta {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--text-muted);
  display: flex;
  align-items: center;
  gap: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mq-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.count-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border-hairline);
}

.table-wrap {
  padding: 4px 10px 12px;
}

.table-empty {
  padding: 36px 20px;
  text-align: center;
}

.table-empty-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.table-empty-desc {
  font-size: 12px;
  color: var(--text-muted);
  margin-top: 5px;
  max-width: 460px;
  margin-left: auto;
  margin-right: auto;
  line-height: 1.55;
}
</style>
