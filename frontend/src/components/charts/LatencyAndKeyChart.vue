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

const latencyData = computed(() => ({
  labels: props.trend.map((p) => p.label),
  datasets: [
    {
      label: locale.value === 'zh' ? '平均响应耗时 (ms)' : 'Avg Latency (ms)',
      data: props.trend.map((p) => p.avg_duration_ms),
      borderColor: '#f59e0b',
      backgroundColor: 'rgba(245, 158, 11, 0.14)',
      fill: true,
      tension: 0.35,
      pointRadius: 2,
      borderWidth: 2,
    },
  ],
}))

const latencyOptions = computed<ChartOptions<'line'>>(() => {
  const gridColor = isDark.value ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.06)'
  const textColor = isDark.value ? '#94a3b8' : '#64748b'
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: { backgroundColor: isDark.value ? '#1e293b' : '#0f172a', padding: 10, cornerRadius: 8 },
    },
    scales: {
      x: { grid: { display: false }, ticks: { color: textColor, maxTicksLimit: 12, font: { size: 11 } } },
      y: { beginAtZero: true, grid: { color: gridColor }, ticks: { color: textColor, font: { size: 11 } } },
    },
  }
})

const keyBarData = computed(() => ({
  labels: props.keyDist.length ? props.keyDist.map((k) => k.key_name) : [locale.value === 'zh' ? '暂无数据' : 'No data'],
  datasets: [
    {
      label: locale.value === 'zh' ? '请求次数' : 'Requests',
      data: props.keyDist.length ? props.keyDist.map((k) => k.requests) : [0],
      backgroundColor: '#8b5cf6',
      borderRadius: 6,
      maxBarThickness: 26,
    },
  ],
}))

const keyBarOptions = computed<ChartOptions<'bar'>>(() => {
  const gridColor = isDark.value ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.06)'
  const textColor = isDark.value ? '#94a3b8' : '#64748b'
  return {
    responsive: true,
    maintainAspectRatio: false,
    indexAxis: 'y',
    plugins: {
      legend: { display: false },
      tooltip: { backgroundColor: isDark.value ? '#1e293b' : '#0f172a', padding: 10, cornerRadius: 8 },
    },
    scales: {
      x: { beginAtZero: true, grid: { color: gridColor }, ticks: { color: textColor, precision: 0, font: { size: 11 } } },
      y: { grid: { display: false }, ticks: { color: textColor, font: { size: 11.5 } } },
    },
  }
})
</script>

<template>
  <n-card size="medium">
    <template #header>
      <span style="font-weight: 600; font-size: 14.5px">
        {{
          activeTab === 'latency'
            ? locale === 'zh'
              ? '响应耗时趋势 (ms)'
              : 'Response Latency Trend (ms)'
            : locale === 'zh'
              ? 'API 密钥调用排行'
              : 'API Key Usage Ranking'
        }}
      </span>
    </template>
    <template #header-extra>
      <n-radio-group v-model:value="activeTab" size="small">
        <n-radio-button value="latency">{{ locale === 'zh' ? '响应耗时' : 'Latency' }}</n-radio-button>
        <n-radio-button value="keys">{{ locale === 'zh' ? '密钥用量' : 'By API Key' }}</n-radio-button>
      </n-radio-group>
    </template>

    <div style="height: 220px; position: relative">
      <n-spin v-if="loading" style="display: flex; justify-content: center; padding-top: 80px" />
      <Line v-else-if="activeTab === 'latency'" :data="latencyData" :options="latencyOptions" />
      <Bar v-else :data="keyBarData" :options="keyBarOptions" />
    </div>
  </n-card>
</template>
