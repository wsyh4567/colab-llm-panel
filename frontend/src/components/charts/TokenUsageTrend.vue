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
  type ScriptableContext,
} from 'chart.js'
import type { AnalyticsTrendPoint } from '../../api'
import { isDark } from '../../store'
import { locale } from '../../i18n'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Filler, Tooltip, Legend)

const props = defineProps<{
  trend: AnalyticsTrendPoint[]
  loading?: boolean
}>()

const emit = defineEmits<{
  (e: 'open-chat'): void
  (e: 'open-snippets'): void
}>()

const mode = ref<'tokens' | 'requests'>('tokens')

const hasTraffic = computed(() =>
  props.trend.some((p) => p.requests > 0 || p.total_tokens > 0 || p.errors > 0)
)

function makeGradient(rgbaTop: string, rgbaBottom: string) {
  return (context: ScriptableContext<'line'>) => {
    const chart = context.chart
    const { ctx, chartArea } = chart
    if (!chartArea) return rgbaTop
    const grad = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom)
    grad.addColorStop(0, rgbaTop)
    grad.addColorStop(1, rgbaBottom)
    return grad
  }
}

function fmtAxis(val: string | number): string {
  const n = Number(val)
  if (Number.isNaN(n)) return String(val)
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(0)}K`
  return String(n)
}

const chartData = computed(() => {
  const labels = props.trend.map((p) => p.label)
  if (mode.value === 'requests') {
    return {
      labels,
      datasets: [
        {
          label: locale.value === 'zh' ? '总请求' : 'Requests',
          data: props.trend.map((p) => p.requests),
          borderColor: '#6366f1',
          backgroundColor: makeGradient('rgba(99, 102, 241, 0.24)', 'rgba(99, 102, 241, 0.0)'),
          fill: true,
          tension: 0.38,
          pointRadius: 0,
          pointHoverRadius: 4,
          pointHoverBackgroundColor: '#6366f1',
          borderWidth: 1.8,
        },
        {
          label: locale.value === 'zh' ? '异常' : 'Errors',
          data: props.trend.map((p) => p.errors),
          borderColor: '#ef4444',
          backgroundColor: makeGradient('rgba(239, 68, 68, 0.16)', 'rgba(239, 68, 68, 0.0)'),
          fill: true,
          tension: 0.38,
          pointRadius: 0,
          pointHoverRadius: 4,
          pointHoverBackgroundColor: '#ef4444',
          borderWidth: 1.6,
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
        borderColor: '#6366f1',
        backgroundColor: makeGradient('rgba(99, 102, 241, 0.22)', 'rgba(99, 102, 241, 0.0)'),
        fill: true,
        tension: 0.38,
        pointRadius: 0,
        pointHoverRadius: 4,
        pointHoverBackgroundColor: '#6366f1',
        borderWidth: 1.8,
      },
      {
        label: locale.value === 'zh' ? '输出 Token' : 'Completion Tokens',
        data: props.trend.map((p) => p.completion_tokens),
        borderColor: '#10b981',
        backgroundColor: makeGradient('rgba(16, 185, 129, 0.18)', 'rgba(16, 185, 129, 0.0)'),
        fill: true,
        tension: 0.38,
        pointRadius: 0,
        pointHoverRadius: 4,
        pointHoverBackgroundColor: '#10b981',
        borderWidth: 1.8,
      },
    ],
  }
})

const chartOptions = computed<ChartOptions<'line'>>(() => {
  const dark = isDark.value
  const gridColor = dark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(9, 9, 11, 0.06)'
  const textColor = dark ? '#71717a' : '#71717a'
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: {
        position: 'top',
        align: 'end',
        labels: {
          color: dark ? '#a1a1aa' : '#52525b',
          boxWidth: 8,
          boxHeight: 8,
          usePointStyle: true,
          pointStyle: 'circle',
          padding: 14,
          font: { size: 11.5, weight: 500 },
        },
      },
      tooltip: {
        enabled: hasTraffic.value,
        backgroundColor: dark ? '#18181b' : '#09090b',
        titleColor: '#fafafa',
        bodyColor: '#d4d4d8',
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
        suggestedMax: hasTraffic.value ? undefined : 10,
        border: { display: false, dash: [3, 4] },
        grid: { color: gridColor },
        ticks: {
          color: textColor,
          precision: 0,
          maxTicksLimit: 5,
          font: { size: 11 },
          callback: (v) => fmtAxis(v),
        },
      },
    },
  }
})
</script>

<template>
  <div class="v-surface chart-card">
    <div class="v-surface-head">
      <div>
        <div class="v-surface-title">
          {{ locale === 'zh' ? 'Token 与请求流量趋势' : 'Token & Request Traffic' }}
        </div>
        <div class="v-surface-sub">
          {{ locale === 'zh' ? '按所选时间窗口聚合的输入/输出与请求波动' : 'Aggregated throughput & request volume' }}
        </div>
      </div>

      <div class="v-seg">
        <button class="v-seg-btn" :class="{ active: mode === 'tokens' }" @click="mode = 'tokens'">
          {{ locale === 'zh' ? 'Token 吞吐' : 'Tokens' }}
        </button>
        <button class="v-seg-btn" :class="{ active: mode === 'requests' }" @click="mode = 'requests'">
          {{ locale === 'zh' ? '请求量' : 'Requests' }}
        </button>
      </div>
    </div>

    <div class="v-surface-body chart-stage">
      <div v-if="loading" class="chart-overlay">
        <n-spin size="small" />
      </div>
      <div class="chart-canvas" :class="{ dimmed: !hasTraffic && !loading }">
        <Line :data="chartData" :options="chartOptions" />
      </div>

      <div v-if="!hasTraffic && !loading" class="empty-callout">
        <div class="empty-title">
          {{ locale === 'zh' ? '当前窗口尚无推理流量' : 'No traffic recorded in this range' }}
        </div>
        <div class="empty-desc">
          {{
            locale === 'zh'
              ? '通过 OpenAI 兼容网关或对话工作台发起首条请求后，曲线将实时绘制'
              : 'Send a request via the OpenAI gateway or Playground to populate live telemetry'
          }}
        </div>
        <div class="empty-actions">
          <n-button size="tiny" type="primary" @click="emit('open-chat')">
            {{ locale === 'zh' ? '去对话测试' : 'Open Playground' }}
          </n-button>
          <n-button size="tiny" secondary @click="emit('open-snippets')">
            {{ locale === 'zh' ? '复制接入代码' : 'API Snippets' }}
          </n-button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.chart-card {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.chart-stage {
  position: relative;
  flex: 1;
  min-height: 268px;
}

.chart-canvas {
  height: 244px;
  position: relative;
  transition: opacity 0.2s ease;
}

.chart-canvas.dimmed {
  opacity: 0.35;
}

.chart-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 2;
}

.empty-callout {
  position: absolute;
  inset: 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 6px;
  pointer-events: auto;
}

.empty-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-primary);
}

.empty-desc {
  font-size: 12px;
  color: var(--text-muted);
  max-width: 340px;
  line-height: 1.5;
}

.empty-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}
</style>
