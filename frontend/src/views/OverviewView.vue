<script setup lang="ts">
import { computed, h, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NTag, useMessage, type DataTableColumns } from 'naive-ui'
import {
  CodeSlashOutline,
  CopyOutline,
  CubeOutline,
  FlashOutline,
  HardwareChipOutline,
  KeyOutline,
  PeopleOutline,
  PulseOutline,
  RefreshOutline,
  ServerOutline,
  TimeOutline,
} from '@vicons/ionicons5'
import { api, type DashboardAnalytics, type RecentRequestItem } from '../api'
import {
  accounts,
  apiBaseUrl,
  apiKeys,
  authenticatedAccounts,
  instances,
  phaseMetaFor,
  requireApiKey,
  runningInstances,
  state,
} from '../store'
import { locale, t } from '../i18n'
import ModelDistributionChart from '../components/charts/ModelDistributionChart.vue'
import TokenUsageTrend from '../components/charts/TokenUsageTrend.vue'
import LatencyAndKeyChart from '../components/charts/LatencyAndKeyChart.vue'

const router = useRouter()
const message = useMessage()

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
    render: (row) => h('span', { class: 'mono tabular', style: 'font-size: 12px; opacity: 0.78' }, row.ts),
  },
  {
    title: locale.value === 'zh' ? '状态' : 'Status',
    key: 'status_code',
    width: 82,
    render: (row) => {
      const type =
        row.status_code >= 500
          ? 'error'
          : row.status_code >= 400
            ? 'warning'
            : 'success'
      return h(NTag, { type, size: 'small', round: true, bordered: false }, { default: () => String(row.status_code) })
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
    title: locale.value === 'zh' ? 'API 密钥 / 来源' : 'API Key / Source',
    key: 'api_key_name',
    width: 140,
    ellipsis: { tooltip: true },
  },
  {
    title: locale.value === 'zh' ? '接口' : 'Endpoint',
    key: 'path',
    width: 165,
    render: (row) => h('span', { class: 'mono', style: 'font-size: 11.5px; opacity: 0.72' }, row.path),
  },
  {
    title: locale.value === 'zh' ? 'Token（输入 / 输出）' : 'Tokens (In / Out)',
    key: 'total_tokens',
    width: 155,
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
    width: 145,
    render: (row) =>
      h(
        'span',
        { class: 'tabular', style: 'font-size: 12px' },
        row.tps > 0 ? `${fmtDuration(row.duration_ms)} · ${row.tps} t/s` : fmtDuration(row.duration_ms)
      ),
  },
  {
    title: locale.value === 'zh' ? '详情' : 'Info',
    key: 'error',
    minWidth: 140,
    ellipsis: { tooltip: true },
    render: (row) =>
      row.error
        ? h('span', { style: 'color: #ef4444; font-size: 12px' }, row.error)
        : h(
            NTag,
            { size: 'tiny', bordered: false },
            { default: () => (row.stream ? (locale.value === 'zh' ? '流式' : 'Stream') : (locale.value === 'zh' ? '同步' : 'Sync')) }
          ),
  },
])
</script>

<template>
  <n-space vertical :size="16" v-if="state">
    <!-- Onboarding prompt only if no account authenticated -->
    <n-alert v-if="authenticatedAccounts.length === 0" type="info" :title="t('overview.needLoginTitle')">
      <n-space align="center" justify="space-between" wrap>
        <span>{{ t('overview.needLoginDesc') }}</span>
        <n-button size="small" type="primary" @click="router.push({ name: 'accounts' })">
          <template #icon><n-icon><PeopleOutline /></n-icon></template>
          {{ t('overview.goAccounts') }}
        </n-button>
      </n-space>
    </n-alert>

    <!-- Row 1: Core Infrastructure & Traffic KPIs (Sub2API Style) -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="14" :y-gap="14">
      <n-grid-item>
        <div class="s2-card clickable" @click="router.push({ name: 'keys' })">
          <div class="s2-icon blue"><n-icon :size="20"><KeyOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? 'API 密钥' : 'API Keys' }}</div>
            <div class="s2-val tabular">{{ apiKeys.length }}</div>
            <div class="s2-sub ok">
              {{ enabledKeys.length }} {{ locale === 'zh' ? '个启用中' : 'active' }} ·
              {{ requireApiKey ? (locale === 'zh' ? '鉴权开启' : 'Auth ON') : (locale === 'zh' ? '未开启鉴权' : 'Auth OFF') }}
            </div>
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="s2-card clickable" @click="router.push({ name: 'accounts' })">
          <div class="s2-icon violet"><n-icon :size="20"><ServerOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? 'Colab 账号与余额' : 'Accounts & Balance' }}</div>
            <div class="s2-val tabular">
              {{ state.cu_balance !== null && state.cu_balance !== undefined ? `${state.cu_balance.toFixed(1)} CU` : '--' }}
            </div>
            <div class="s2-sub">
              <span class="ok">{{ authenticatedAccounts.length }}/{{ accounts.length }} {{ locale === 'zh' ? '在线' : 'signed in' }}</span>
              <span> · {{ (state.cu_rate || 0).toFixed(2) }} {{ t('common.cuPerHr') }}</span>
            </div>
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="s2-card">
          <div class="s2-icon emerald"><n-icon :size="20"><PulseOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? '今日请求数' : 'Today Requests' }}</div>
            <div class="s2-val tabular">{{ fmtCompact(summary?.today_requests) }}</div>
            <div class="s2-sub tabular">
              {{ locale === 'zh' ? '累计' : 'Total' }} {{ fmtCompact(summary?.total_requests) }} ·
              {{ locale === 'zh' ? '成功率' : 'OK' }} {{ summary?.today_success_rate ?? 100 }}%
            </div>
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="s2-card clickable" @click="router.push({ name: 'deploy' })">
          <div class="s2-icon sky"><n-icon :size="20"><HardwareChipOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? '在线模型与节点' : 'Online Models' }}</div>
            <div class="s2-val tabular">{{ runningInstances.length }} / {{ instances.length }}</div>
            <div class="s2-sub">
              {{ state.active_gpu || (locale === 'zh' ? '当前待机（0 计费节点）' : 'Standby (0 active VMs)') }}
            </div>
          </div>
        </div>
      </n-grid-item>
    </n-grid>

    <!-- Row 2: Token, RPM/TPM & Latency KPIs (Sub2API Row 2) -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="14" :y-gap="14">
      <n-grid-item>
        <div class="s2-card">
          <div class="s2-icon amber"><n-icon :size="20"><CubeOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? '今日 Token 消耗' : 'Today Tokens' }}</div>
            <div class="s2-val tabular">{{ fmtCompact(summary?.today_tokens) }}</div>
            <div class="s2-sub tabular">
              {{ locale === 'zh' ? '输入' : 'In' }} {{ fmtCompact(summary?.today_prompt_tokens) }} /
              {{ locale === 'zh' ? '输出' : 'Out' }} {{ fmtCompact(summary?.today_completion_tokens) }}
            </div>
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="s2-card">
          <div class="s2-icon indigo"><n-icon :size="20"><CubeOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? '累计 Token 消耗' : 'Total Tokens' }}</div>
            <div class="s2-val tabular">{{ fmtCompact(summary?.total_tokens) }}</div>
            <div class="s2-sub tabular">
              {{ locale === 'zh' ? '输入' : 'In' }} {{ fmtCompact(summary?.total_prompt_tokens) }} /
              {{ locale === 'zh' ? '输出' : 'Out' }} {{ fmtCompact(summary?.total_completion_tokens) }}
            </div>
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="s2-card">
          <div class="s2-icon violet"><n-icon :size="20"><FlashOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? '实时吞吐 (RPM / TPM)' : 'Performance (RPM / TPM)' }}</div>
            <div class="s2-val tabular">
              {{ summary?.rpm ?? 0 }} <span class="s2-unit">RPM</span>
            </div>
            <div class="s2-sub tabular">
              <strong style="color: #8b5cf6">{{ fmtCompact(summary?.tpm) }}</strong> TPM（{{ locale === 'zh' ? '近 5 分钟均值' : '5m avg' }}）
            </div>
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="s2-card">
          <div class="s2-icon rose"><n-icon :size="20"><TimeOutline /></n-icon></div>
          <div class="s2-body">
            <div class="s2-label">{{ locale === 'zh' ? '平均响应耗时' : 'Avg Response Time' }}</div>
            <div class="s2-val tabular">{{ fmtDuration(summary?.avg_duration_ms) }}</div>
            <div class="s2-sub tabular">
              P95 {{ fmtDuration(summary?.p95_duration_ms) }} ·
              <span class="ok">2xx:{{ summary?.status_breakdown?.['2xx'] ?? 0 }}</span> /
              <span :class="(summary?.status_breakdown?.['4xx'] || 0) + (summary?.status_breakdown?.['5xx'] || 0) > 0 ? 'err' : ''">
                {{ locale === 'zh' ? '异常' : 'Err' }}:{{ (summary?.status_breakdown?.['4xx'] || 0) + (summary?.status_breakdown?.['5xx'] || 0) }}
              </span>
            </div>
          </div>
        </div>
      </n-grid-item>
    </n-grid>

    <!-- Row 3: Time Range, Granularity & Gateway Quick Copy Bar -->
    <n-card size="small">
      <div class="filter-bar">
        <n-space align="center" :size="10" wrap>
          <span class="filter-label">{{ locale === 'zh' ? '时间范围' : 'Range' }}</span>
          <n-radio-group v-model:value="rangeKey" size="small">
            <n-radio-button value="1h">{{ locale === 'zh' ? '近 1 小时' : '1H' }}</n-radio-button>
            <n-radio-button value="24h">{{ locale === 'zh' ? '近 24 小时' : '24H' }}</n-radio-button>
            <n-radio-button value="7d">{{ locale === 'zh' ? '近 7 天' : '7D' }}</n-radio-button>
            <n-radio-button value="30d">{{ locale === 'zh' ? '近 30 天' : '30D' }}</n-radio-button>
          </n-radio-group>

          <n-select
            v-if="rangeKey !== '1h'"
            v-model:value="granularity"
            size="small"
            style="width: 105px"
            :options="[
              { label: locale === 'zh' ? '自动粒度' : 'Auto', value: 'auto' },
              { label: locale === 'zh' ? '按小时' : 'Hourly', value: 'hour' },
              { label: locale === 'zh' ? '按天' : 'Daily', value: 'day' },
            ]"
          />

          <n-button size="small" secondary :loading="chartsLoading" @click="loadAnalytics(false)">
            <template #icon><n-icon><RefreshOutline /></n-icon></template>
            {{ locale === 'zh' ? '刷新统计' : 'Refresh' }}
          </n-button>
        </n-space>

        <n-space align="center" :size="8" wrap>
          <n-button size="small" secondary @click="copyText(apiBaseUrl, 'Base URL')">
            <template #icon><n-icon><CopyOutline /></n-icon></template>
            <span class="mono">{{ apiBaseUrl }}</span>
          </n-button>
          <n-button size="small" secondary @click="openSnippets">
            <template #icon><n-icon><CodeSlashOutline /></n-icon></template>
            {{ t('overview.snippets') }}
          </n-button>
        </n-space>
      </div>
    </n-card>

    <!-- Row 4: 2-Column Charts Grid (Model Distribution Donut + Token/Request Trend) -->
    <n-grid cols="1 l:2" responsive="screen" :x-gap="16" :y-gap="16">
      <n-grid-item>
        <ModelDistributionChart
          :items="analytics?.model_distribution || []"
          :loading="chartsLoading"
        />
      </n-grid-item>
      <n-grid-item>
        <TokenUsageTrend
          :trend="analytics?.trend || []"
          :loading="chartsLoading"
        />
      </n-grid-item>
    </n-grid>

    <!-- Row 5: Full-Width Latency & API Key Usage Chart -->
    <LatencyAndKeyChart
      :trend="analytics?.trend || []"
      :key-dist="analytics?.key_distribution || []"
      :loading="chartsLoading"
    />

    <!-- Row 6: Recent Requests Live Status Log -->
    <n-card size="medium">
      <template #header>
        <n-space align="center" :size="10">
          <span style="font-weight: 600; font-size: 14.5px">
            {{ locale === 'zh' ? '最近请求状态流水' : 'Recent Request Status Log' }}
          </span>
          <n-tag size="tiny" round :bordered="false">
            {{ locale === 'zh' ? `共记录 ${analytics?.recent_requests?.length || 0} 条` : `${analytics?.recent_requests?.length || 0} recent` }}
          </n-tag>
        </n-space>
      </template>

      <n-data-table
        v-if="analytics?.recent_requests?.length"
        :columns="recentColumns"
        :data="analytics.recent_requests"
        size="small"
        :bordered="false"
        :scroll-x="960"
        :pagination="{ pageSize: 10 }"
      />
      <n-empty
        v-else
        :description="
          locale === 'zh'
            ? '暂无 API 请求流水，通过 OpenAI 网关或「在线对话测试」发起调用后将实时记录状态码、Token 与耗时'
            : 'No request logs yet. Calls via the OpenAI gateway or Chat Playground will appear here.'
        "
        style="padding: 26px 0"
      />
    </n-card>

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
        </n-tabs>
      </n-space>
    </n-modal>
  </n-space>
</template>

<style scoped>
.s2-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 18px;
  border-radius: 14px;
  border: 1px solid rgba(128, 128, 128, 0.16);
  background: var(--n-card-color, #ffffff);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  height: 100%;
  transition: transform 0.15s ease, border-color 0.15s ease;
}

.s2-card.clickable {
  cursor: pointer;
}

.s2-card.clickable:hover {
  transform: translateY(-1px);
  border-color: rgba(37, 99, 235, 0.42);
}

.s2-icon {
  width: 42px;
  height: 42px;
  border-radius: 11px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.s2-icon.blue { background: rgba(37, 99, 235, 0.13); color: #3b82f6; }
.s2-icon.violet { background: rgba(124, 58, 237, 0.13); color: #8b5cf6; }
.s2-icon.emerald { background: rgba(16, 185, 129, 0.13); color: #10b981; }
.s2-icon.sky { background: rgba(14, 165, 233, 0.13); color: #0ea5e9; }
.s2-icon.amber { background: rgba(245, 158, 11, 0.13); color: #f59e0b; }
.s2-icon.indigo { background: rgba(99, 102, 241, 0.13); color: #6366f1; }
.s2-icon.rose { background: rgba(244, 63, 94, 0.13); color: #f43f5e; }

.s2-body {
  min-width: 0;
  flex: 1;
}

.s2-label {
  font-size: 12px;
  opacity: 0.65;
  font-weight: 500;
}

.s2-val {
  font-size: 22px;
  font-weight: 700;
  line-height: 1.25;
  margin-top: 2px;
}

.s2-unit {
  font-size: 12px;
  font-weight: 500;
  opacity: 0.62;
}

.s2-sub {
  font-size: 11.5px;
  opacity: 0.68;
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.s2-sub .ok,
.s2-sub.ok {
  color: #10b981;
  opacity: 1;
}

.s2-sub .err {
  color: #ef4444;
  opacity: 1;
}

.filter-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.filter-label {
  font-size: 13px;
  font-weight: 600;
  opacity: 0.78;
}
</style>
