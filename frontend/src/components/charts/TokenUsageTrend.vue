<script setup lang="ts">
import { computed, ref } from 'vue'
import { Line } from 'vue-chartjs'
import {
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
import type { AnalyticsTrendPoint } from '../../api'
import { isDark } from '../../store'
import { locale } from '../../i18n'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Filler, Tooltip, Legend)

const props = defineProps<{
  trend: AnalyticsTrendPoint[]
  loading?: boolean
}>()

const mode = ref<'tokens' | 'requests'>('tokens')

const chartData = computed(() => {
  const labels = props.trend.map((p) => p.label)
  if (mode.value === 'requests') {
    return {
      labels,
      datasets: [
        {
          label: locale.value === 'zh' ? '总请求数' : 'Requests',
          data: props.trend.map((p) => p.requests),
          borderColor: '#2563eb',
          backgroundColor: 'rgba(37, 99, 235, 0.14)',
          fill: true,
          tension: 0.35,
          pointRadius: 2,
          pointHoverRadius: 5,
          borderWidth: 2,
        },
        {
          label: locale.value === 'zh' ? '异常请求' : 'Errors',
          data: props.trend.map((p) => p.errors),
          borderColor: '#ef4444',
          backgroundColor: 'rgba(239, 68, 68, 0.12)',
          fill: true,
          tension: 0.35,
          pointRadius: 2,
          pointHoverRadius: 5,
          borderWidth: 2,
        },
      ],
    }
  }

  return {
    labels,
    datasets: [
      {
        label: locale.value === 'zh' ? '输入 Token' : 'Prompt Tokens',
        data: props.trend.map((p) => p.prompt_tokens),
        borderColor: '#3b82f6',
        backgroundColor: 'rgba(59, 130, 246, 0.16)',
        fill: true,
        tension: 0.35,
        pointRadius: 2,
        pointHoverRadius: 5,
        borderWidth: 2,
      },
      {
        label: locale.value === 'zh' ? '输出 Token' : 'Completion Tokens',
        data: props.trend.map((p) => p.completion_tokens),
        borderColor: '#10b981',
        backgroundColor: 'rgba(16, 185, 129, 0.16)',
        fill: true,
        tension: 0.35,
        pointRadius: 2,
        pointHoverRadius: 5,
        borderWidth: 2,
      },
    ],
  }
})

const chartOptions = computed<ChartOptions<'line'>>(() => {
  const gridColor = isDark.value ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.06)'
  const textColor = isDark.value ? '#94a3b8' : '#64748b'
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: {
        position: 'top',
        align: 'end',
        labels: { color: textColor, boxWidth: 10, boxHeight: 10, usePointStyle: true, font: { size: 11.5 } },
      },
      tooltip: {
        backgroundColor: isDark.value ? '#1e293b' : '#0f172a',
        padding: 10,
        cornerRadius: 8,
      },
    },
    scales: {
      x: {
        grid: { display: false },
        ticks: { color: textColor, maxTicksLimit: 8, font: { size: 11 } },
      },
      y: {
        beginAtZero: true,
        grid: { color: gridColor },
        ticks: { color: textColor, precision: 0, font: { size: 11 } },
      },
    },
  }
})
</script>

<template>
  <n-card size="medium" style="height: 100%">
    <template #header>
      <span style="font-weight: 600; font-size: 14.5px">
        {{ locale === 'zh' ? 'Token 与请求趋势' : 'Token & Request Trend' }}
      </span>
    </template>
    <template #header-extra>
      <n-radio-group v-model:value="mode" size="small">
        <n-radio-button value="tokens">{{ locale === 'zh' ? 'Token 趋势' : 'Tokens' }}</n-radio-button>
        <n-radio-button value="requests">{{ locale === 'zh' ? '请求趋势' : 'Requests' }}</n-radio-button>
      </n-radio-group>
    </template>

    <div style="height: 255px; position: relative">
      <n-spin v-if="loading" style="display: flex; justify-content: center; padding-top: 90px" />
      <Line v-else :data="chartData" :options="chartOptions" />
    </div>
  </n-card>
</template>
