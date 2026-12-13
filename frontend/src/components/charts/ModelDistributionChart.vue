<script setup lang="ts">
import { computed, ref } from 'vue'
import { Doughnut } from 'vue-chartjs'
import {
  ArcElement,
  Chart as ChartJS,
  Legend,
  Tooltip,
  type ChartOptions,
} from 'chart.js'
import type { ModelDistItem } from '../../api'
import { isDark } from '../../store'
import { locale } from '../../i18n'

ChartJS.register(ArcElement, Tooltip, Legend)

const props = defineProps<{
  items: ModelDistItem[]
  loading?: boolean
}>()

const PALETTE = ['#6366f1', '#10b981', '#0ea5e9', '#f59e0b', '#a855f7', '#71717a']
const metric = ref<'tokens' | 'requests'>('tokens')

const totalVal = computed(() =>
  props.items.reduce((acc, i) => acc + (metric.value === 'tokens' ? i.total_tokens : i.requests), 0)
)

const chartData = computed(() => {
  if (!props.items.length || totalVal.value <= 0) {
    return {
      labels: [locale.value === 'zh' ? '暂无数据' : 'No Data'],
      datasets: [
        {
          data: [1],
          backgroundColor: [isDark.value ? 'rgba(255,255,255,0.07)' : 'rgba(9,9,11,0.07)'],
          borderWidth: 0,
        },
      ],
    }
  }
  return {
    labels: props.items.map((i) => i.model),
    datasets: [
      {
        data: props.items.map((i) => (metric.value === 'tokens' ? i.total_tokens : i.requests)),
        backgroundColor: props.items.map((_, idx) => PALETTE[idx % PALETTE.length]),
        borderWidth: 2,
        borderColor: isDark.value ? '#111114' : '#ffffff',
        borderRadius: 4,
        hoverOffset: 4,
      },
    ],
  }
})

const chartOptions = computed<ChartOptions<'doughnut'>>(() => ({
  responsive: true,
  maintainAspectRatio: false,
  cutout: '76%',
  plugins: {
    legend: { display: false },
    tooltip: {
      enabled: props.items.length > 0 && totalVal.value > 0,
      backgroundColor: isDark.value ? '#18181b' : '#09090b',
      borderColor: 'rgba(255,255,255,0.1)',
      borderWidth: 1,
      padding: 10,
      cornerRadius: 8,
    },
  },
}))

function fmtCompact(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`
  return String(n)
}

function pctNum(item: ModelDistItem): number {
  if (totalVal.value <= 0) return 0
  const v = metric.value === 'tokens' ? item.total_tokens : item.requests
  return Math.min(100, (v / totalVal.value) * 100)
}
</script>

<template>
  <div class="v-surface dist-card">
    <div class="v-surface-head">
      <div>
        <div class="v-surface-title">
          {{ locale === 'zh' ? '模型调用分布' : 'Model Share' }}
        </div>
        <div class="v-surface-sub">
          {{ locale === 'zh' ? '各模型占比与平均响应耗时' : 'Share & average latency by model' }}
        </div>
      </div>

      <div class="v-seg">
        <button class="v-seg-btn" :class="{ active: metric === 'tokens' }" @click="metric = 'tokens'">
          Token
        </button>
        <button class="v-seg-btn" :class="{ active: metric === 'requests' }" @click="metric = 'requests'">
          {{ locale === 'zh' ? '请求' : 'Reqs' }}
        </button>
      </div>
    </div>

    <div class="v-surface-body dist-body">
      <div class="donut-box">
        <Doughnut :data="chartData" :options="chartOptions" />
        <div class="donut-center">
          <div class="donut-val tabular">{{ fmtCompact(totalVal) }}</div>
          <div class="donut-lbl">
            {{ metric === 'tokens' ? 'Tokens' : (locale === 'zh' ? '总请求' : 'Requests') }}
          </div>
        </div>
      </div>

      <div class="rank-list">
        <div v-if="!items.length" class="rank-empty">
          {{ locale === 'zh' ? '尚无模型调用分布记录' : 'No model traffic yet' }}
        </div>
        <div v-for="(item, idx) in items.slice(0, 5)" :key="item.model" class="rank-item">
          <div class="rank-top">
            <span class="rank-left">
              <span class="rank-dot" :style="{ backgroundColor: PALETTE[idx % PALETTE.length] }" />
              <span class="rank-name mono" :title="item.model">{{ item.model }}</span>
            </span>
            <span class="rank-meta tabular">
              <strong>{{ metric === 'tokens' ? fmtCompact(item.total_tokens) : item.requests }}</strong>
              <span class="rank-pct">{{ pctNum(item).toFixed(1) }}%</span>
            </span>
          </div>
          <div class="rank-bar-track">
            <div
              class="rank-bar-fill"
              :style="{ width: `${pctNum(item)}%`, backgroundColor: PALETTE[idx % PALETTE.length] }"
            />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dist-card {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.dist-body {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 16px;
  min-height: 268px;
}

.donut-box {
  position: relative;
  height: 148px;
  width: 148px;
  margin: 0 auto;
  flex-shrink: 0;
}

.donut-center {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}

.donut-val {
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.donut-lbl {
  font-size: 11px;
  color: var(--text-muted);
}

.rank-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rank-empty {
  text-align: center;
  font-size: 12px;
  color: var(--text-muted);
  padding: 6px 0;
}

.rank-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.rank-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.rank-left {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
}

.rank-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.rank-name {
  font-size: 12px;
  color: var(--text-primary);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rank-meta {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  font-size: 12px;
  flex-shrink: 0;
}

.rank-meta strong {
  color: var(--text-primary);
  font-weight: 600;
}

.rank-pct {
  font-size: 11px;
  color: var(--text-muted);
}

.rank-bar-track {
  height: 4px;
  width: 100%;
  border-radius: 999px;
  background: var(--bg-subtle);
  overflow: hidden;
}

.rank-bar-fill {
  height: 100%;
  border-radius: 999px;
  transition: width 0.25s ease;
}
</style>
