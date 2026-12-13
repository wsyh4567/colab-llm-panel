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

const PALETTE = ['#3b82f6', '#10b981', '#8b5cf6', '#f59e0b', '#ec4899', '#06b6d4', '#f97316', '#6366f1']
const metric = ref<'tokens' | 'requests'>('tokens')

const totalVal = computed(() =>
  props.items.reduce((acc, i) => acc + (metric.value === 'tokens' ? i.total_tokens : i.requests), 0)
)

const chartData = computed(() => {
  if (!props.items.length || totalVal.value <= 0) {
    return {
      labels: [locale.value === 'zh' ? '暂无请求数据' : 'No Data'],
      datasets: [
        {
          data: [1],
          backgroundColor: [isDark.value ? 'rgba(148,163,184,0.16)' : 'rgba(15,23,42,0.08)'],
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
        borderWidth: 0,
        hoverOffset: 6,
      },
    ],
  }
})

const chartOptions = computed<ChartOptions<'doughnut'>>(() => ({
  responsive: true,
  maintainAspectRatio: false,
  cutout: '68%',
  plugins: {
    legend: { display: false },
    tooltip: {
      enabled: props.items.length > 0 && totalVal.value > 0,
      backgroundColor: isDark.value ? '#1e293b' : '#0f172a',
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

function pctOf(item: ModelDistItem): string {
  if (totalVal.value <= 0) return '0%'
  const v = metric.value === 'tokens' ? item.total_tokens : item.requests
  return `${((v / totalVal.value) * 100).toFixed(1)}%`
}
</script>

<template>
  <n-card size="medium" style="height: 100%">
    <template #header>
      <span style="font-weight: 600; font-size: 14.5px">
        {{ locale === 'zh' ? '模型调用分布' : 'Model Distribution' }}
      </span>
    </template>
    <template #header-extra>
      <n-radio-group v-model:value="metric" size="small">
        <n-radio-button value="tokens">{{ locale === 'zh' ? '按 Token' : 'Tokens' }}</n-radio-button>
        <n-radio-button value="requests">{{ locale === 'zh' ? '按请求数' : 'Requests' }}</n-radio-button>
      </n-radio-group>
    </template>

    <div class="dist-wrap">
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
          {{ locale === 'zh' ? '当前时间范围内暂无调用记录，发起推理请求后将自动生成分布图' : 'No traffic in selected range yet.' }}
        </div>
        <div v-for="(item, idx) in items.slice(0, 6)" :key="item.model" class="rank-row">
          <div class="rank-left">
            <span class="rank-dot" :style="{ backgroundColor: PALETTE[idx % PALETTE.length] }" />
            <span class="rank-name mono" :title="item.model">{{ item.model }}</span>
          </div>
          <div class="rank-right tabular">
            <span class="rank-main">
              {{ metric === 'tokens' ? fmtCompact(item.total_tokens) : item.requests }}
            </span>
            <span class="rank-sub">{{ pctOf(item) }} · {{ item.avg_duration_ms >= 1000 ? `${(item.avg_duration_ms / 1000).toFixed(1)}s` : `${Math.round(item.avg_duration_ms)}ms` }}</span>
          </div>
        </div>
      </div>
    </div>
  </n-card>
</template>

<style scoped>
.dist-wrap {
  display: grid;
  grid-template-columns: 185px minmax(0, 1fr);
  gap: 18px;
  align-items: center;
  min-height: 255px;
}

@media (max-width: 640px) {
  .dist-wrap {
    grid-template-columns: 1fr;
  }
}

.donut-box {
  position: relative;
  height: 185px;
  width: 185px;
  margin: 0 auto;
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
}

.donut-lbl {
  font-size: 11px;
  opacity: 0.6;
}

.rank-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.rank-empty {
  font-size: 12.5px;
  opacity: 0.62;
  line-height: 1.6;
}

.rank-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 8px;
  border-radius: 8px;
  background: rgba(128, 128, 128, 0.06);
}

.rank-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.rank-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex-shrink: 0;
}

.rank-name {
  font-size: 12px;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.rank-right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  flex-shrink: 0;
}

.rank-main {
  font-size: 12.5px;
  font-weight: 700;
}

.rank-sub {
  font-size: 11px;
  opacity: 0.62;
}
</style>
