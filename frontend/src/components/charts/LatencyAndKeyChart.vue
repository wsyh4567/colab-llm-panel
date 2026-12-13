<script setup lang="ts">
import { computed, ref } from 'vue'
import { Bar, Line } from 'vue-chartjs'
import {
  BarElement,
  CategoryScale,
  Chart as ChartJS,
  Filler,
  Legend,
  LinearScale,
  LineElement,
  PointElement,
  Tooltip,
  type ChartOptions,
  type ScriptableContext,
} from 'chart.js'
import type { AnalyticsTrendPoint, KeyDistItem } from '../../api'
import { isDark } from '../../store'
import { locale } from '../../i18n'

ChartJS.register(CategoryScale, LinearScale, BarElement, PointElement, LineElement, Filler, Tooltip, Legend)

const props = defineProps<{
  trend: AnalyticsTrendPoint[]
  keyDist: KeyDistItem[]
  loading?: boolean
}>()

const activeTab = ref<'latency' | 'keys'>('latency')

const hasLatencyData = computed(() => props.trend.some((p) => p.avg_duration_ms > 0))
const hasKeyData = computed(() => props.keyDist.some((k) => k.requests > 0))

function makeAmberGrad(context: ScriptableContext<'line'>) {
  const { ctx, chartArea } = context.chart
  if (!chartArea) return 'rgba(245, 158, 11, 0.2)'
  const grad = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom)
  grad.addColorStop(0, 'rgba(245, 158, 11, 0.22)')
  grad.addColorStop(1, 'rgba(245, 158, 11, 0.0)')
  return grad
}

const latencyData = computed(() => ({
  labels: props.trend.map((p) => p.label),
  datasets: [
    {
      label: locale.value === 'zh' ? '平均耗时 (ms)' : 'Avg Latency (ms)',
      data: props.trend.map((p) => p.avg_duration_ms),
      borderColor: '#f59e0b',
      backgroundColor: makeAmberGrad,
      fill: true,
      tension: 0.38,
      pointRadius: 0,
      pointHoverRadius: 4,
      pointHoverBackgroundColor: '#f59e0b',
      borderWidth: 1.8,
    },
  ],
}))

const latencyOptions = computed<ChartOptions<'line'>>(() => {
  const dark = isDark.value
  const gridColor = dark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(9, 9, 11, 0.06)'
  const textColor = '#71717a'
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        enabled: hasLatencyData.value,
        backgroundColor: dark ? '#18181b' : '#09090b',
        borderColor: 'rgba(255,255,255,0.1)',
        borderWidth: 1,
        padding: 10,
        cornerRadius: 8,
      },
    },
    scales: {
      x: {
        border: { display: false },
        grid: { display: false },
        ticks: { color: textColor, maxTicksLimit: 8, font: { size: 11 } },
      },
      y: {
        beginAtZero: true,
        suggestedMax: hasLatencyData.value ? undefined : 1000,
        border: { display: false, dash: [3, 4] },
        grid: { color: gridColor },
        ticks: {
          color: textColor,
          maxTicksLimit: 5,
          font: { size: 11 },
          callback: (v) => `${v}ms`,
        },
      },
    },
  }
})

const keyBarData = computed(() => ({
  labels: props.keyDist.length ? props.keyDist.slice(0, 6).map((k) => k.key_name) : [''],
  datasets: [
    {
      label: locale.value === 'zh' ? '请求次数' : 'Requests',
      data: props.keyDist.length ? props.keyDist.slice(0, 6).map((k) => k.requests) : [0],
      backgroundColor: '#6366f1',
      borderRadius: 5,
      maxBarThickness: 22,
    },
  ],
}))

const keyBarOptions = computed<ChartOptions<'bar'>>(() => {
  const dark = isDark.value
  const gridColor = dark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(9, 9, 11, 0.06)'
  const textColor = '#71717a'
  return {
    responsive: true,
    maintainAspectRatio: false,
    indexAxis: 'y',
    plugins: {
      legend: { display: false },
      tooltip: {
        enabled: hasKeyData.value,
        backgroundColor: dark ? '#18181b' : '#09090b',
        borderColor: 'rgba(255,255,255,0.1)',
        borderWidth: 1,
        padding: 10,
        cornerRadius: 8,
      },
    },
    scales: {
      x: {
        beginAtZero: true,
        border: { display: false },
        grid: { color: gridColor },
        ticks: { color: textColor, precision: 0, maxTicksLimit: 5, font: { size: 11 } },
      },
      y: {
        border: { display: false },
        grid: { display: false },
        ticks: { color: dark ? '#d4d4d8' : '#3f3f46', font: { size: 11.5 } },
      },
    },
  }
})
</script>

<template>
  <div class="v-surface sub-chart-card">
    <div class="v-surface-head">
      <div>
        <div class="v-surface-title">
          {{
            activeTab === 'latency'
              ? locale === 'zh'
                ? '响应延迟趋势'
                : 'Response Latency'
              : locale === 'zh'
                ? 'API 密钥调用分布'
                : 'API Key Usage'
          }}
        </div>
        <div class="v-surface-sub">
          {{
            activeTab === 'latency'
              ? locale === 'zh'
                ? '端到端平均响应耗时波动 (ms)'
                : 'End-to-end average response latency'
              : locale === 'zh'
                ? '按密钥统计的网关请求次数排行'
                : 'Top API keys by request volume'
          }}
        </div>
      </div>

      <div class="v-seg">
        <button class="v-seg-btn" :class="{ active: activeTab === 'latency' }" @click="activeTab = 'latency'">
          {{ locale === 'zh' ? '响应延迟' : 'Latency' }}
        </button>
        <button class="v-seg-btn" :class="{ active: activeTab === 'keys' }" @click="activeTab = 'keys'">
          {{ locale === 'zh' ? '密钥分布' : 'API Keys' }}
        </button>
      </div>
    </div>

    <div class="v-surface-body chart-stage">
      <div v-if="loading" class="chart-center">
        <n-spin size="small" />
      </div>
      <template v-else-if="activeTab === 'latency'">
        <div class="chart-canvas" :class="{ dimmed: !hasLatencyData }">
          <Line :data="latencyData" :options="latencyOptions" />
        </div>
        <div v-if="!hasLatencyData" class="subtle-empty">
          {{ locale === 'zh' ? '暂无延迟采样数据' : 'No latency samples yet' }}
        </div>
      </template>
      <template v-else>
        <div v-if="hasKeyData" class="chart-canvas">
          <Bar :data="keyBarData" :options="keyBarOptions" />
        </div>
        <div v-else class="subtle-empty">
          {{ locale === 'zh' ? '暂无 API 密钥调用记录' : 'No API key traffic yet' }}
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.sub-chart-card {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.chart-stage {
  position: relative;
  flex: 1;
  min-height: 226px;
}

.chart-canvas {
  height: 200px;
  position: relative;
}

.chart-canvas.dimmed {
  opacity: 0.35;
}

.chart-center {
  height: 200px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.subtle-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 12.5px;
  color: var(--text-muted);
  pointer-events: none;
}
</style>
