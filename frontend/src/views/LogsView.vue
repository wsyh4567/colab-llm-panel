<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useMessage } from 'naive-ui'
import { PulseOutline, TrashOutline } from '@vicons/ionicons5'
import { api, type RemoteTelemetry } from '../api'
import { instances, logs, phaseMeta, selectedInstanceId, state } from '../store'
import { locale, t, translateLogMessage } from '../i18n'

const route = useRoute()
const message = useMessage()

const activePane = ref<'control' | 'telemetry'>('control')
const keyword = ref('')
const levelFilter = ref<string>('all')
const instanceFilter = ref<string>('all')
const autoScroll = ref(true)
const termRef = ref<HTMLElement | null>(null)

const telemetryInstanceId = ref<string>('')
const telemetryLoading = ref(false)
const telemetry = ref<RemoteTelemetry | null>(null)

const levelOptions = computed(() => [
  { label: t('logs.levelAll'), value: 'all' },
  { label: t('logs.levelInfo'), value: 'info' },
  { label: t('logs.levelWarn'), value: 'warn' },
  { label: t('logs.levelError'), value: 'error' },
])

function levelLabel(lvl: string): string {
  if (lvl === 'info') return t('logs.levelInfo')
  if (lvl === 'warn') return t('logs.levelWarn')
  if (lvl === 'error') return t('logs.levelError')
  return lvl
}

const instanceFilterOptions = computed(() => [
  { label: t('logs.allInstances'), value: 'all' },
  ...instances.value.map((i) => ({
    label: `${i.name} (${i.config.session})`,
    value: i.id,
  })),
])

const telemetryInstanceOptions = computed(() =>
  instances.value.map((i) => ({
    label: `${i.name} · ${i.runtime.active_gpu || i.config.gpu} (${i.config.session})`,
    value: i.id,
  }))
)

const instanceNameMap = computed(() => {
  const m: Record<string, string> = {}
  for (const i of instances.value) {
    m[i.id] = i.name
  }
  return m
})

const filteredLogs = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  const lang = locale.value
  return logs.value
    .filter((item) => {
      if (levelFilter.value !== 'all' && item.level !== levelFilter.value) return false
      if (instanceFilter.value !== 'all' && item.instance_id && item.instance_id !== instanceFilter.value) {
        return false
      }
      if (instanceFilter.value !== 'all' && !item.instance_id) {
        // Keep global control-plane logs or filter strictly? Filter strictly when an instance is selected
        return false
      }
      const displayMsg = translateLogMessage(item.msg, lang)
      if (kw && !displayMsg.toLowerCase().includes(kw) && !item.msg.toLowerCase().includes(kw)) {
        return false
      }
      return true
    })
    .map((item) => ({
      ...item,
      displayMsg: translateLogMessage(item.msg, lang),
    }))
})

const vramPercent = computed(() => {
  const used = telemetry.value?.gpu?.vram_used_mb || 0
  const total = telemetry.value?.gpu?.vram_total_mb || 0
  if (!total) return 0
  return Math.min(100, Math.round((used / total) * 100))
})

async function handleFetchTelemetry() {
  const targetId = telemetryInstanceId.value || selectedInstanceId.value || instances.value[0]?.id
  if (!targetId) return
  telemetryLoading.value = true
  try {
    telemetry.value = await api.instanceTelemetry(targetId)
    message.success(locale.value === 'zh' ? '远端 GPU 遥测与 llama-server 日志已刷新' : 'Remote telemetry refreshed')
  } catch (err: any) {
    message.error(err.message || (locale.value === 'zh' ? '拉取远端遥测失败' : 'Telemetry fetch failed'))
  } finally {
    telemetryLoading.value = false
  }
}

onMounted(() => {
  if (typeof route.query.instance === 'string' && instances.value.some((i) => i.id === route.query.instance)) {
    instanceFilter.value = route.query.instance
    telemetryInstanceId.value = route.query.instance
  } else {
    telemetryInstanceId.value = selectedInstanceId.value || instances.value[0]?.id || ''
  }
})

watch(
  () => filteredLogs.value.length,
  async () => {
    if (!autoScroll.value) return
    await nextTick()
    if (termRef.value) {
      termRef.value.scrollTop = termRef.value.scrollHeight
    }
  }
)
</script>

<template>
  <div class="logs-stack">
    <!-- Clean Segmented Mode Bar -->
    <div class="v-page-bar">
      <div class="v-seg">
        <button class="v-seg-btn" :class="{ active: activePane === 'control' }" @click="activePane = 'control'">
          {{ t('logs.tabStream') }}
        </button>
        <button class="v-seg-btn" :class="{ active: activePane === 'telemetry' }" @click="activePane = 'telemetry'">
          {{ t('logs.tabTelemetry') }}
        </button>
      </div>

      <n-space v-if="activePane === 'control'" align="center" :size="8" wrap>
        <n-select
          v-model:value="instanceFilter"
          :options="instanceFilterOptions"
          size="small"
          style="width: 170px"
        />
        <n-input v-model:value="keyword" size="small" :placeholder="t('logs.keywordPh')" clearable style="width: 160px" />
        <n-select v-model:value="levelFilter" :options="levelOptions" size="small" style="width: 100px" />
        <n-space align="center" :size="6">
          <n-switch v-model:value="autoScroll" size="small" />
          <span style="font-size: 12px; color: var(--text-muted)">{{ t('logs.autoScroll') }}</span>
        </n-space>
        <n-button size="small" secondary @click="logs = []">
          <template #icon><n-icon><TrashOutline /></n-icon></template>
          {{ t('logs.clear') }}
        </n-button>
      </n-space>

      <n-space v-else align="center" :size="8" wrap>
        <n-select
          v-model:value="telemetryInstanceId"
          :options="telemetryInstanceOptions"
          size="small"
          style="width: 240px"
          :placeholder="t('logs.selectInstance')"
        />
        <n-button
          size="small"
          type="primary"
          :loading="telemetryLoading"
          :disabled="!state?.sessions?.length || !telemetryInstanceId"
          @click="handleFetchTelemetry"
        >
          <template #icon><n-icon><PulseOutline /></n-icon></template>
          {{ t('logs.fetchTelemetry') }}
        </n-button>
      </n-space>
    </div>

    <!-- Stream Pane -->
    <div v-if="activePane === 'control'" class="terminal-shell">
      <div class="terminal-chrome">
        <div class="terminal-dots">
          <span /><span /><span />
        </div>
        <span class="terminal-title mono">{{ t('logs.streamTitle') }}</span>
        <span v-if="state" class="terminal-phase">
          <span class="status-dot" :class="state.phase === 'running' ? 'online' : state.phase === 'error' ? 'error' : 'idle'" />
          <span>{{ phaseMeta.label }}</span>
        </span>
      </div>

      <div ref="termRef" class="log-terminal mono">
        <div v-if="!filteredLogs.length" class="log-empty">{{ t('logs.empty') }}</div>
        <div
          v-for="(entry, idx) in filteredLogs"
          :key="idx"
          class="log-row"
          :class="`lv-${entry.level}`"
        >
          <span class="log-ts">{{ entry.ts }}</span>
          <span class="log-badge">[{{ levelLabel(entry.level) }}]</span>
          <span v-if="entry.instance_id" class="log-inst">[{{ instanceNameMap[entry.instance_id] || entry.instance_id }}]</span>
          <span class="log-msg">{{ entry.displayMsg }}</span>
        </div>
      </div>
    </div>

    <!-- Telemetry Pane -->
    <div v-else class="v-surface">
      <div class="v-surface-head">
        <div class="v-surface-title">{{ t('logs.telemetryTitle') }}</div>
        <span v-if="telemetry" class="v-surface-sub mono">{{ telemetry.fetched_at }}</span>
      </div>

      <div class="v-surface-body">
        <div v-if="!telemetry" class="telemetry-empty">
          {{ t('logs.telemetryEmpty') }}
        </div>

        <n-space v-else vertical :size="14">
          <div class="tele-grid">
            <div class="v-kpi">
              <div class="v-kpi-label">{{ t('logs.statGpu') }}</div>
              <div class="v-kpi-value" style="font-size: 18px">{{ telemetry.gpu?.name || '--' }}</div>
            </div>
            <div class="v-kpi">
              <div class="v-kpi-label">{{ t('logs.statVram') }}</div>
              <div class="v-kpi-value" style="font-size: 18px">
                {{ telemetry.gpu?.vram_used_mb || 0 }} / {{ telemetry.gpu?.vram_total_mb || 0 }}
                <span class="v-kpi-unit">MiB</span>
              </div>
              <n-progress type="line" :percentage="vramPercent" :show-indicator="false" :height="5" />
            </div>
            <div class="v-kpi">
              <div class="v-kpi-label">{{ t('logs.statUtilTemp') }}</div>
              <div class="v-kpi-value" style="font-size: 18px">
                {{ telemetry.gpu?.util_pct ?? '--' }}% · {{ telemetry.gpu?.temp_c ?? '--' }}°C
              </div>
            </div>
          </div>

          <n-descriptions bordered :column="1" label-placement="left" size="small">
            <n-descriptions-item :label="t('logs.diskLabel')">
              <span class="mono">{{ telemetry.disk || '--' }}</span>
            </n-descriptions-item>
            <n-descriptions-item :label="t('logs.cachedLabel')">
              <div v-if="telemetry.cached_models?.length" class="mono" style="white-space: pre-wrap; font-size: 12px">
                {{ telemetry.cached_models.join('\n') }}
              </div>
              <span v-else>--</span>
            </n-descriptions-item>
          </n-descriptions>

          <div class="terminal-shell">
            <div class="terminal-chrome">
              <div class="terminal-dots"><span /><span /><span /></div>
              <span class="terminal-title mono">llama-server.log</span>
              <span />
            </div>
            <div class="log-terminal mono" style="height: 340px; min-height: 260px">
              {{ telemetry.llama_log_tail }}
            </div>
          </div>
        </n-space>
      </div>
    </div>
  </div>
</template>

<style scoped>
.logs-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.terminal-shell {
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--code-border);
  background: #09090b;
  box-shadow: var(--shadow-card);
}

.terminal-chrome {
  height: 36px;
  padding: 0 14px;
  background: #111114;
  border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.terminal-dots {
  display: flex;
  gap: 6px;
}

.terminal-dots span {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: rgba(255, 255, 255, 0.14);
}

.terminal-title {
  font-size: 11.5px;
  color: #a1a1aa;
}

.terminal-phase {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: #a1a1aa;
}

.log-terminal {
  background: #09090b;
  color: #e4e4e7;
  padding: 14px 16px;
  height: calc(100vh - 200px);
  min-height: 380px;
  overflow-y: auto;
  font-size: 12px;
  line-height: 1.62;
  white-space: pre-wrap;
  word-break: break-all;
}

.log-empty {
  color: #71717a;
  padding: 12px 0;
}

.log-row {
  white-space: pre-wrap;
  word-break: break-all;
}

.log-ts {
  color: #52525b;
  margin-right: 8px;
}

.log-badge {
  color: #818cf8;
  margin-right: 6px;
}

.log-inst {
  color: #34d399;
  margin-right: 6px;
}

.lv-warn .log-badge,
.lv-warn .log-msg {
  color: #fbbf24;
}

.lv-error .log-badge,
.lv-error .log-msg {
  color: #f87171;
}

.telemetry-empty {
  padding: 44px 16px;
  text-align: center;
  font-size: 12.5px;
  color: var(--text-muted);
}

.tele-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 760px) {
  .tele-grid {
    grid-template-columns: 1fr;
  }
}
</style>
