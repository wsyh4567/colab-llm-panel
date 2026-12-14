<script setup lang="ts">
import { computed, h, onMounted, reactive, ref, watch } from 'vue'
import { NButton, NTag, useMessage } from 'naive-ui'
import type { DataTableColumns, PaginationProps } from 'naive-ui'
import {
  AlertCircleOutline,
  CubeOutline,
  DownloadOutline,
  PulseOutline,
  RefreshOutline,
  SearchOutline,
  TimeOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import {
  api,
  type UsageLogItem,
  type UsageLogsResponse,
  type UsageQueryParams,
  type UsageRankingItem,
} from '../api'
import { locale } from '../i18n'

type ActiveTab = 'all' | 'errors' | 'ranking'
type RankingDim = 'key' | 'model'

const message = useMessage()

const activeTab = ref<ActiveTab>('all')
const rankingDim = ref<RankingDim>('key')
const loading = ref(false)
const exporting = ref(false)
const clearing = ref(false)
const data = ref<UsageLogsResponse | null>(null)
const detailItem = ref<UsageLogItem | null>(null)

const filters = reactive({
  range: '7d',
  protocol: 'all',
  model: null as string | null,
  api_key: null as string | null,
  status: 'all',
  stream: 'all',
  q: '',
})

const page = ref(1)
const pageSize = ref(20)
let searchTimer: number | null = null

const rangeOptions = computed(() => [
  { key: '1h', label: locale.value === 'zh' ? '1 小时' : '1h' },
  { key: '24h', label: locale.value === 'zh' ? '24 小时' : '24h' },
  { key: '7d', label: locale.value === 'zh' ? '7 天' : '7d' },
  { key: '30d', label: locale.value === 'zh' ? '30 天' : '30d' },
  { key: 'all', label: locale.value === 'zh' ? '全部' : 'All' },
])

const protocolOptions = computed(() => [
  { label: locale.value === 'zh' ? '全部协议' : 'All Protocols', value: 'all' },
  { label: 'OpenAI', value: 'openai' },
  { label: 'Anthropic', value: 'anthropic' },
  { label: 'Gemini', value: 'gemini' },
  { label: locale.value === 'zh' ? '对话工作台' : 'Playground', value: 'chat' },
])

const statusOptions = computed(() => [
  { label: locale.value === 'zh' ? '全部状态' : 'All Status', value: 'all' },
  { label: locale.value === 'zh' ? '2xx 成功' : '2xx OK', value: '2xx' },
  { label: locale.value === 'zh' ? '仅异常 (4xx/5xx)' : 'Errors Only', value: 'errors' },
  { label: locale.value === 'zh' ? '4xx 客户端错误' : '4xx Client Err', value: '4xx' },
  { label: locale.value === 'zh' ? '5xx 服务端错误' : '5xx Server Err', value: '5xx' },
])

const streamOptions = computed(() => [
  { label: locale.value === 'zh' ? '全部方式' : 'All Modes', value: 'all' },
  { label: locale.value === 'zh' ? '流式 SSE' : 'Stream SSE', value: 'stream' },
  { label: locale.value === 'zh' ? '同步请求' : 'Sync', value: 'sync' },
])

const modelOptions = computed(() =>
  (data.value?.filter_options.models || []).map((m) => ({ label: m, value: m }))
)

const apiKeyOptions = computed(() =>
  (data.value?.filter_options.api_keys || []).map((k) => ({ label: k, value: k }))
)

const summary = computed(() => data.value?.summary || null)

const rankingRows = computed<UsageRankingItem[]>(() => {
  if (!data.value) return []
  return rankingDim.value === 'key' ? data.value.rankings.by_key : data.value.rankings.by_model
})

const hasActiveFilters = computed(
  () =>
    filters.protocol !== 'all' ||
    Boolean(filters.model) ||
    Boolean(filters.api_key) ||
    (activeTab.value !== 'errors' && filters.status !== 'all') ||
    filters.stream !== 'all' ||
    Boolean(filters.q.trim())
)

function buildQueryParams(includePage = true): UsageQueryParams {
  const effectiveStatus = activeTab.value === 'errors' ? 'errors' : filters.status
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'
  const params: UsageQueryParams = {
    range: filters.range,
    protocol: filters.protocol,
    model: filters.model || '',
    api_key: filters.api_key || '',
    status: effectiveStatus,
    stream: filters.stream,
    q: filters.q.trim(),
    tz,
  }
  if (includePage) {
    params.page = page.value
    params.page_size = pageSize.value
  }
  return params
}

async function fetchLogs() {
  loading.value = true
  try {
    data.value = await api.usageLogs(buildQueryParams(true))
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '加载使用记录失败' : 'Failed to load usage logs'))
  } finally {
    loading.value = false
  }
}

function resetAndFetch() {
  page.value = 1
  fetchLogs()
}

function resetFilters() {
  filters.protocol = 'all'
  filters.model = null
  filters.api_key = null
  filters.status = 'all'
  filters.stream = 'all'
  filters.q = ''
  page.value = 1
  fetchLogs()
}

function switchTab(next: ActiveTab) {
  if (activeTab.value === next) return
  activeTab.value = next
  page.value = 1
  fetchLogs()
}

function setRange(r: string) {
  if (filters.range === r) return
  filters.range = r
  resetAndFetch()
}

function onSearchInput() {
  if (searchTimer) window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    page.value = 1
    fetchLogs()
  }, 280)
}

async function handleExportCsv() {
  exporting.value = true
  try {
    const blob = await api.exportUsageCsv(buildQueryParams(false))
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
    a.download = `colab-llm-usage-${stamp}.csv`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
    message.success(locale.value === 'zh' ? 'CSV 导出成功' : 'CSV exported')
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '导出失败' : 'Export failed'))
  } finally {
    exporting.value = false
  }
}

async function handleClearLogs() {
  clearing.value = true
  try {
    const res = await api.clearUsageLogs()
    message.success(
      locale.value === 'zh'
        ? `已清空 ${res.cleared} 条历史使用记录`
        : `Cleared ${res.cleared} usage records`
    )
    page.value = 1
    await fetchLogs()
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '清空失败' : 'Clear failed'))
  } finally {
    clearing.value = false
  }
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success(locale.value === 'zh' ? '已复制' : 'Copied')
  } catch {
    message.error('Copy failed')
  }
}

function fmtCompact(n?: number | null): string {
  const v = Number(n || 0)
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`
  if (v >= 10_000) return `${(v / 1_000).toFixed(1)}K`
  return v.toLocaleString()
}

function fmtDuration(ms?: number | null): string {
  const v = Number(ms || 0)
  if (v <= 0) return '0 ms'
  if (v >= 1000) return `${(v / 1000).toFixed(2)} s`
  return `${Math.round(v)} ms`
}

function protocolBadge(proto: string): { label: string; cls: string } {
  const p = (proto || 'openai').toLowerCase()
  if (p === 'anthropic') return { label: 'Anthropic', cls: 'proto-anthropic' }
  if (p === 'gemini') return { label: 'Gemini', cls: 'proto-gemini' }
  if (p === 'chat') return { label: locale.value === 'zh' ? '对话工作台' : 'Playground', cls: 'proto-chat' }
  return { label: 'OpenAI', cls: 'proto-openai' }
}

const pagination = computed<PaginationProps>(() => ({
  page: page.value,
  pageSize: pageSize.value,
  itemCount: data.value?.total || 0,
  showSizePicker: true,
  pageSizes: [20, 50, 100],
  onChange: (p: number) => {
    page.value = p
    fetchLogs()
  },
  onUpdatePageSize: (ps: number) => {
    pageSize.value = ps
    page.value = 1
    fetchLogs()
  },
}))

const logColumns = computed<DataTableColumns<UsageLogItem>>(() => {
  const zh = locale.value === 'zh'
  return [
    {
      title: zh ? '时间' : 'Time',
      key: 'ts',
      width: 132,
      render: (row) =>
        h(
          'span',
          {
            class: 'mono tabular',
            style: 'font-size: 12px; color: var(--text-secondary)',
            title: row.ts,
          },
          row.ts_short
        ),
    },
    {
      title: zh ? '协议' : 'Protocol',
      key: 'protocol',
      width: 96,
      render: (row) => {
        const meta = protocolBadge(row.protocol)
        return h('span', { class: `proto-pill ${meta.cls}` }, meta.label)
      },
    },
    {
      title: zh ? '状态' : 'Status',
      key: 'status_code',
      width: 78,
      render: (row) => {
        const type = row.status_code < 400 ? 'success' : row.status_code < 500 ? 'warning' : 'error'
        return h(
          NTag,
          { size: 'tiny', type, bordered: false, round: true },
          { default: () => String(row.status_code) }
        )
      },
    },
    {
      title: zh ? '模型' : 'Model',
      key: 'model',
      minWidth: 168,
      ellipsis: { tooltip: true },
      render: (row) => h('span', { class: 'mono', style: 'font-size: 12px; font-weight: 500' }, row.model || '-'),
    },
    {
      title: zh ? 'API 密钥' : 'API Key',
      key: 'api_key_name',
      width: 126,
      ellipsis: { tooltip: true },
      render: (row) =>
        h(
          'span',
          { style: 'font-size: 12px; color: var(--text-secondary)' },
          row.api_key_name || (row.protocol === 'chat' ? (zh ? '控制台对话' : 'Console') : zh ? '免鉴权' : 'Open')
        ),
    },
    {
      title: 'Token (入 / 出)',
      key: 'total_tokens',
      width: 146,
      render: (row) =>
        h('div', { class: 'cell-stack tabular' }, [
          h('span', { class: 'cell-main' }, fmtCompact(row.total_tokens)),
          h(
            'span',
            { class: 'cell-sub' },
            `${fmtCompact(row.prompt_tokens)} / ${fmtCompact(row.completion_tokens)}`
          ),
        ]),
    },
    {
      title: zh ? '耗时 / 吞吐' : 'Latency / Speed',
      key: 'duration_ms',
      width: 128,
      render: (row) =>
        h('div', { class: 'cell-stack tabular' }, [
          h('span', { class: 'cell-main' }, fmtDuration(row.duration_ms)),
          h('span', { class: 'cell-sub' }, row.tps > 0 ? `${row.tps} t/s` : '-'),
        ]),
    },
    {
      title: zh ? '方式' : 'Mode',
      key: 'stream',
      width: 72,
      render: (row) =>
        h(
          'span',
          { class: 'mode-chip' },
          row.stream ? (zh ? '流式' : 'SSE') : zh ? '同步' : 'Sync'
        ),
    },
    {
      title: zh ? '接口 / 异常' : 'Path / Error',
      key: 'path',
      minWidth: 180,
      ellipsis: { tooltip: true },
      render: (row) =>
        row.error
          ? h('span', { style: 'font-size: 12px; color: var(--status-err)' }, row.error)
          : h('span', { class: 'mono', style: 'font-size: 11.5px; color: var(--text-muted)' }, row.path),
    },
    {
      title: zh ? '操作' : 'Detail',
      key: 'actions',
      width: 70,
      align: 'right',
      render: (row) =>
        h(
          NButton,
          {
            size: 'tiny',
            quaternary: true,
            onClick: (e: MouseEvent) => {
              e.stopPropagation()
              detailItem.value = row
            },
          },
          { default: () => (zh ? '详情' : 'View') }
        ),
    },
  ]
})

const rankingColumns = computed<DataTableColumns<UsageRankingItem>>(() => {
  const zh = locale.value === 'zh'
  return [
    {
      title: '#',
      key: 'rank',
      width: 52,
      render: (_row, idx) =>
        h('span', { class: 'rank-num tabular', style: idx < 3 ? 'color: var(--text-primary); font-weight: 700' : '' }, String(idx + 1)),
    },
    {
      title: rankingDim.value === 'key' ? (zh ? 'API 密钥名称' : 'API Key') : zh ? '模型名称' : 'Model',
      key: 'name',
      minWidth: 180,
      render: (row) => h('span', { class: rankingDim.value === 'model' ? 'mono' : '', style: 'font-weight: 600' }, row.name),
    },
    {
      title: zh ? 'Token 占比' : 'Token Share',
      key: 'token_share',
      width: 180,
      render: (row) =>
        h('div', { class: 'share-cell' }, [
          h('div', { class: 'share-track' }, [
            h('div', { class: 'share-fill', style: `width: ${Math.min(100, Math.max(row.token_share, 1))}%` }),
          ]),
          h('span', { class: 'share-pct tabular' }, `${row.token_share}%`),
        ]),
    },
    {
      title: zh ? '请求数' : 'Requests',
      key: 'requests',
      width: 100,
      render: (row) => h('span', { class: 'tabular' }, fmtCompact(row.requests)),
    },
    {
      title: zh ? '异常数' : 'Errors',
      key: 'errors',
      width: 88,
      render: (row) =>
        h(
          'span',
          {
            class: 'tabular',
            style: row.errors > 0 ? 'color: var(--status-err); font-weight: 600' : 'color: var(--text-muted)',
          },
          String(row.errors)
        ),
    },
    {
      title: zh ? '输入 Token' : 'Prompt',
      key: 'prompt_tokens',
      width: 112,
      render: (row) => h('span', { class: 'tabular' }, fmtCompact(row.prompt_tokens)),
    },
    {
      title: zh ? '输出 Token' : 'Completion',
      key: 'completion_tokens',
      width: 112,
      render: (row) => h('span', { class: 'tabular' }, fmtCompact(row.completion_tokens)),
    },
    {
      title: zh ? '总 Token' : 'Total Tokens',
      key: 'total_tokens',
      width: 118,
      render: (row) => h('span', { class: 'tabular', style: 'font-weight: 600' }, fmtCompact(row.total_tokens)),
    },
    {
      title: zh ? '平均耗时' : 'Avg Latency',
      key: 'avg_duration_ms',
      width: 110,
      render: (row) => h('span', { class: 'tabular' }, fmtDuration(row.avg_duration_ms)),
    },
  ]
})

function rowProps(row: UsageLogItem) {
  return {
    style: 'cursor: pointer',
    onClick: () => {
      detailItem.value = row
    },
  }
}

watch(
  () => [filters.protocol, filters.model, filters.api_key, filters.status, filters.stream],
  () => {
    resetAndFetch()
  }
)

onMounted(() => {
  fetchLogs()
})
</script>

<template>
  <div class="usage-page">
    <!-- Top 4 Precision KPI Cards (Sub2API Usage Overview) -->
    <div class="usage-kpi-grid">
      <!-- KPI 1: Requests & Success Rate -->
      <div class="v-kpi">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '筛选请求总数' : 'Filtered Requests' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><PulseOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtCompact(summary?.total_requests) }}</div>
          <span
            class="v-kpi-badge"
            :class="(summary?.success_rate ?? 100) >= 95 ? 'ok' : 'err'"
          >
            {{ summary?.success_rate ?? 100 }}% {{ locale === 'zh' ? '成功' : 'OK' }}
          </span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>
            {{ locale === 'zh' ? '成功' : 'OK' }} <strong>{{ fmtCompact(summary?.success_requests) }}</strong>
          </span>
          <span>
            {{ locale === 'zh' ? '异常' : 'Err' }} {{ fmtCompact(summary?.error_requests) }}
          </span>
        </div>
      </div>

      <!-- KPI 2: Token Consumption -->
      <div class="v-kpi">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? 'Token 总消耗' : 'Total Tokens' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><CubeOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtCompact(summary?.total_tokens) }}</div>
          <span class="v-kpi-badge neutral">
            {{ locale === 'zh' ? '入/出' : 'In/Out' }}
          </span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>
            {{ locale === 'zh' ? '输入' : 'In' }} <strong>{{ fmtCompact(summary?.prompt_tokens) }}</strong>
          </span>
          <span>
            {{ locale === 'zh' ? '输出' : 'Out' }} <strong>{{ fmtCompact(summary?.completion_tokens) }}</strong>
          </span>
        </div>
      </div>

      <!-- KPI 3: Avg Latency & Throughput -->
      <div class="v-kpi">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '平均响应耗时' : 'Avg Latency' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><TimeOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtDuration(summary?.avg_duration_ms) }}</div>
          <span class="v-kpi-badge neutral">{{ summary?.avg_tps ?? 0 }} t/s</span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>{{ locale === 'zh' ? '平均生成速度' : 'Avg Decode Speed' }}</span>
          <strong>{{ summary?.avg_tps ?? 0 }} tok/s</strong>
        </div>
      </div>

      <!-- KPI 4: Error Breakdown -->
      <div class="v-kpi clickable" @click="switchTab('errors')">
        <div class="v-kpi-head">
          <span class="v-kpi-label">{{ locale === 'zh' ? '异常请求统计' : 'Error Requests' }}</span>
          <span class="v-kpi-icon"><n-icon :size="15"><AlertCircleOutline /></n-icon></span>
        </div>
        <div class="v-kpi-value-row">
          <div class="v-kpi-value">{{ fmtCompact(summary?.error_requests) }}</div>
          <span
            class="v-kpi-badge"
            :class="(summary?.error_requests ?? 0) === 0 ? 'ok' : 'err'"
          >
            {{ (summary?.error_requests ?? 0) === 0 ? (locale === 'zh' ? '无异常' : 'Clean') : (locale === 'zh' ? '点击排查' : 'Inspect') }}
          </span>
        </div>
        <div class="v-kpi-foot tabular">
          <span>4xx: <strong>{{ summary?.err_4xx ?? 0 }}</strong></span>
          <span>5xx: <strong>{{ summary?.err_5xx ?? 0 }}</strong></span>
        </div>
      </div>
    </div>

    <!-- Unified Sub2API Detail Card: Tabs + Integrated Filters + Table / Ranking -->
    <div class="v-surface usage-card">
      <!-- Card Header: Sub-tabs + Global Actions -->
      <div class="usage-card-head">
        <div class="usage-tabs">
          <button
            type="button"
            class="usage-tab-btn"
            :class="{ active: activeTab === 'all' }"
            @click="switchTab('all')"
          >
            <span>{{ locale === 'zh' ? '全部明细' : 'All Logs' }}</span>
            <span v-if="activeTab === 'all'" class="tab-count tabular">{{ data?.total ?? 0 }}</span>
          </button>

          <button
            type="button"
            class="usage-tab-btn"
            :class="{ active: activeTab === 'errors' }"
            @click="switchTab('errors')"
          >
            <span>{{ locale === 'zh' ? '异常日志' : 'Errors' }}</span>
            <span
              v-if="(summary?.error_requests ?? 0) > 0"
              class="tab-count err tabular"
            >
              {{ summary?.error_requests }}
            </span>
          </button>

          <button
            type="button"
            class="usage-tab-btn"
            :class="{ active: activeTab === 'ranking' }"
            @click="switchTab('ranking')"
          >
            <span>{{ locale === 'zh' ? '密钥与模型排行' : 'Rankings' }}</span>
          </button>
        </div>

        <div class="usage-head-actions">
          <div class="v-seg">
            <button
              v-for="opt in rangeOptions"
              :key="opt.key"
              type="button"
              class="v-seg-btn"
              :class="{ active: filters.range === opt.key }"
              @click="setRange(opt.key)"
            >
              {{ opt.label }}
            </button>
          </div>

          <n-button size="small" secondary :loading="loading" @click="fetchLogs">
            <template #icon><n-icon><RefreshOutline /></n-icon></template>
            {{ locale === 'zh' ? '刷新' : 'Refresh' }}
          </n-button>

          <n-button size="small" secondary :loading="exporting" @click="handleExportCsv">
            <template #icon><n-icon><DownloadOutline /></n-icon></template>
            {{ locale === 'zh' ? '导出 CSV' : 'Export CSV' }}
          </n-button>

          <n-popconfirm @positive-click="handleClearLogs">
            <template #trigger>
              <n-button size="small" quaternary type="error" :loading="clearing">
                <template #icon><n-icon><TrashOutline /></n-icon></template>
                {{ locale === 'zh' ? '清空' : 'Clear' }}
              </n-button>
            </template>
            {{
              locale === 'zh'
                ? '确认清空所有已持久化的历史使用记录吗？此操作不可撤销。'
                : 'Clear all persisted usage records? This cannot be undone.'
            }}
          </n-popconfirm>
        </div>
      </div>

      <!-- Integrated Filter Bar -->
      <div class="usage-filter-bar">
        <n-select
          v-model:value="filters.protocol"
          :options="protocolOptions"
          size="small"
          style="width: 132px"
        />
        <n-select
          v-model:value="filters.model"
          :options="modelOptions"
          size="small"
          clearable
          filterable
          style="width: 210px"
          :placeholder="locale === 'zh' ? '按模型筛选' : 'Filter model'"
        />
        <n-select
          v-model:value="filters.api_key"
          :options="apiKeyOptions"
          size="small"
          clearable
          filterable
          style="width: 160px"
          :placeholder="locale === 'zh' ? '按 API 密钥筛选' : 'Filter API key'"
        />
        <n-select
          v-if="activeTab !== 'errors'"
          v-model:value="filters.status"
          :options="statusOptions"
          size="small"
          style="width: 146px"
        />
        <n-select
          v-model:value="filters.stream"
          :options="streamOptions"
          size="small"
          style="width: 118px"
        />
        <n-input
          v-model:value="filters.q"
          size="small"
          clearable
          style="flex: 1; min-width: 180px; max-width: 280px"
          :placeholder="locale === 'zh' ? '搜索路径、模型、密钥或报错...' : 'Search path, model, key, error...'"
          @update:value="onSearchInput"
        >
          <template #prefix>
            <n-icon :size="14"><SearchOutline /></n-icon>
          </template>
        </n-input>

        <n-button v-if="hasActiveFilters" size="small" quaternary @click="resetFilters">
          {{ locale === 'zh' ? '重置筛选' : 'Reset' }}
        </n-button>
      </div>

      <!-- Tab 1 & 2: Server-Side Paginated Logs Table -->
      <div v-if="activeTab === 'all' || activeTab === 'errors'" class="usage-table-wrap">
        <n-data-table
          :columns="logColumns"
          :data="data?.items || []"
          :loading="loading"
          :remote="true"
          :pagination="pagination"
          :row-props="rowProps"
          size="small"
          :bordered="false"
          :scroll-x="1100"
        />
        <div v-if="!loading && !(data?.items?.length)" class="usage-empty">
          <div class="usage-empty-title">
            {{
              activeTab === 'errors'
                ? locale === 'zh'
                  ? '当前时间范围内无异常请求'
                  : 'No error requests in this window'
                : locale === 'zh'
                  ? '暂无符合条件的使用记录'
                  : 'No matching usage logs'
            }}
          </div>
          <div class="usage-empty-desc">
            {{
              locale === 'zh'
                ? '通过 OpenAI / Anthropic / Gemini 网关或对话工作台发起调用后，每一次请求的协议、Token 与耗时将自动记录于此。'
                : 'Requests across OpenAI, Anthropic, Gemini gateways and Playground are recorded here automatically.'
            }}
          </div>
        </div>
      </div>

      <!-- Tab 3: Key & Model Rankings -->
      <div v-else class="usage-ranking-wrap">
        <div class="ranking-toolbar">
          <div class="v-seg">
            <button
              type="button"
              class="v-seg-btn"
              :class="{ active: rankingDim === 'key' }"
              @click="rankingDim = 'key'"
            >
              {{ locale === 'zh' ? '按 API 密钥排行' : 'By API Key' }}
            </button>
            <button
              type="button"
              class="v-seg-btn"
              :class="{ active: rankingDim === 'model' }"
              @click="rankingDim = 'model'"
            >
              {{ locale === 'zh' ? '按模型排行' : 'By Model' }}
            </button>
          </div>
          <span class="ranking-hint">
            {{
              locale === 'zh'
                ? `共 ${rankingRows.length} 项 · 按 Token 消耗降序排列`
                : `${rankingRows.length} entries · sorted by total tokens`
            }}
          </span>
        </div>

        <n-data-table
          :columns="rankingColumns"
          :data="rankingRows"
          :loading="loading"
          size="small"
          :bordered="false"
          :scroll-x="960"
        />
      </div>
    </div>

    <!-- Request Detail Modal -->
    <n-modal
      :show="Boolean(detailItem)"
      preset="card"
      :title="locale === 'zh' ? '请求调用详情' : 'Request Detail'"
      style="max-width: 640px; width: 92vw"
      @update:show="(v: boolean) => { if (!v) detailItem = null }"
    >
      <div v-if="detailItem" class="detail-grid">
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? '请求时间' : 'Timestamp' }}</span>
          <span class="detail-val mono tabular">{{ detailItem.ts }}</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? '调用协议 / 状态' : 'Protocol / Status' }}</span>
          <span class="detail-val">
            <span class="proto-pill" :class="protocolBadge(detailItem.protocol).cls">
              {{ protocolBadge(detailItem.protocol).label }}
            </span>
            <n-tag
              size="tiny"
              :type="detailItem.status_code < 400 ? 'success' : detailItem.status_code < 500 ? 'warning' : 'error'"
              :bordered="false"
              round
              style="margin-left: 8px"
            >
              HTTP {{ detailItem.status_code }}
            </n-tag>
          </span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? '目标模型' : 'Model' }}</span>
          <span class="detail-val mono">{{ detailItem.model || '-' }}</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? 'API 密钥' : 'API Key' }}</span>
          <span class="detail-val">
            {{
              detailItem.api_key_name ||
              (detailItem.protocol === 'chat'
                ? locale === 'zh'
                  ? '控制台对话工作台'
                  : 'Console Playground'
                : locale === 'zh'
                  ? '免鉴权访问'
                  : 'Open Access')
            }}
          </span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? '请求路径' : 'Endpoint' }}</span>
          <span class="detail-val mono">{{ detailItem.path }}</span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? '传输方式' : 'Mode' }}</span>
          <span class="detail-val">
            {{ detailItem.stream ? (locale === 'zh' ? '流式输出 (SSE)' : 'Streaming (SSE)') : (locale === 'zh' ? '同步返回' : 'Synchronous') }}
          </span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? 'Token 明细' : 'Token Usage' }}</span>
          <span class="detail-val tabular">
            {{ locale === 'zh' ? '输入' : 'In' }} <strong>{{ detailItem.prompt_tokens.toLocaleString() }}</strong> ·
            {{ locale === 'zh' ? '输出' : 'Out' }} <strong>{{ detailItem.completion_tokens.toLocaleString() }}</strong> ·
            {{ locale === 'zh' ? '总计' : 'Total' }} <strong>{{ detailItem.total_tokens.toLocaleString() }}</strong>
          </span>
        </div>
        <div class="detail-row">
          <span class="detail-label">{{ locale === 'zh' ? '耗时与生成速度' : 'Latency & Speed' }}</span>
          <span class="detail-val tabular">
            <strong>{{ fmtDuration(detailItem.duration_ms) }}</strong>
            <span v-if="detailItem.tps > 0" style="margin-left: 8px; color: var(--text-muted)">
              ({{ detailItem.tps }} t/s)
            </span>
          </span>
        </div>

        <div v-if="detailItem.error" class="detail-error-box">
          <div class="detail-error-head">
            <span>{{ locale === 'zh' ? '错误信息' : 'Error Message' }}</span>
            <n-button size="tiny" quaternary @click="copyText(detailItem.error)">
              {{ locale === 'zh' ? '复制' : 'Copy' }}
            </n-button>
          </div>
          <pre class="detail-error-pre mono">{{ detailItem.error }}</pre>
        </div>
      </div>
    </n-modal>
  </div>
</template>

<style scoped>
.usage-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.usage-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

@media (max-width: 1120px) {
  .usage-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 600px) {
  .usage-kpi-grid {
    grid-template-columns: 1fr;
  }
}

.usage-card {
  overflow: hidden;
}

.usage-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--border-hairline);
  flex-wrap: wrap;
}

.usage-tabs {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.usage-tab-btn {
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 13px;
  font-weight: 500;
  padding: 6px 12px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}

.usage-tab-btn:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.usage-tab-btn.active {
  background: var(--bg-subtle);
  border-color: var(--border-hairline);
  color: var(--text-primary);
  font-weight: 600;
}

.tab-count {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--bg-hover);
  color: var(--text-secondary);
}

.tab-count.err {
  background: var(--status-err-soft);
  color: var(--status-err);
}

.usage-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.usage-filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 18px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border-hairline);
  flex-wrap: wrap;
}

.usage-table-wrap,
.usage-ranking-wrap {
  padding: 6px 12px 14px;
}

.ranking-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 6px 12px;
  flex-wrap: wrap;
}

.ranking-hint {
  font-size: 12px;
  color: var(--text-muted);
}

.usage-empty {
  text-align: center;
  padding: 36px 20px;
}

.usage-empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-primary);
}

.usage-empty-desc {
  margin-top: 6px;
  font-size: 12.5px;
  color: var(--text-muted);
  max-width: 520px;
  margin-left: auto;
  margin-right: auto;
  line-height: 1.6;
}

/* Table Cell Primitives */
:deep(.cell-stack) {
  display: flex;
  flex-direction: column;
  line-height: 1.35;
}

:deep(.cell-main) {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
}

:deep(.cell-sub) {
  font-size: 11px;
  color: var(--text-muted);
}

:deep(.mode-chip) {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 5px;
  background: var(--bg-subtle);
  border: 1px solid var(--border-hairline);
  color: var(--text-secondary);
}

:deep(.proto-pill) {
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 5px;
  border: 1px solid var(--border-hairline);
}

:deep(.proto-openai) {
  background: var(--status-ok-soft);
  color: var(--status-ok);
  border-color: transparent;
}

:deep(.proto-anthropic) {
  background: var(--status-warn-soft);
  color: var(--status-warn);
  border-color: transparent;
}

:deep(.proto-gemini) {
  background: var(--accent-brand-soft);
  color: var(--accent-brand);
  border-color: transparent;
}

:deep(.proto-chat) {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

:deep(.rank-num) {
  font-size: 12px;
  color: var(--text-muted);
}

:deep(.share-cell) {
  display: flex;
  align-items: center;
  gap: 8px;
}

:deep(.share-track) {
  flex: 1;
  height: 6px;
  border-radius: 999px;
  background: var(--bg-subtle);
  overflow: hidden;
}

:deep(.share-fill) {
  height: 100%;
  border-radius: 999px;
  background: var(--accent-primary);
}

:deep(.share-pct) {
  width: 42px;
  text-align: right;
  font-size: 11.5px;
  color: var(--text-secondary);
}

/* Detail Modal */
.detail-grid {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.detail-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 14px;
  padding: 7px 0;
  border-bottom: 1px solid var(--border-hairline);
  font-size: 13px;
}

.detail-label {
  color: var(--text-muted);
  flex-shrink: 0;
}

.detail-val {
  color: var(--text-primary);
  text-align: right;
  word-break: break-all;
}

.detail-error-box {
  margin-top: 6px;
  border: 1px solid var(--status-err-soft);
  background: var(--status-err-soft);
  border-radius: 9px;
  padding: 10px 12px;
}

.detail-error-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
  font-weight: 600;
  color: var(--status-err);
  margin-bottom: 6px;
}

.detail-error-pre {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-all;
  color: var(--text-primary);
}
</style>
