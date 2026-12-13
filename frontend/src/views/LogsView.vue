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
  <n-tabs type="card" animated>
    <n-tab-pane name="control" :tab="t('logs.tabStream')">
      <n-card size="small">
        <template #header>
          <n-space align="center" :size="10">
            <span>{{ t('logs.streamTitle') }}</span>
            <n-tag v-if="state" :type="phaseMeta.type" size="small" round>
              {{ phaseMeta.label }}
            </n-tag>
          </n-space>
        </template>
        <template #header-extra>
          <n-space align="center" :size="8" wrap>
            <n-select
              v-model:value="instanceFilter"
              :options="instanceFilterOptions"
              size="small"
              style="width: 170px"
            />
            <n-input v-model:value="keyword" size="small" :placeholder="t('logs.keywordPh')" clearable style="width: 150px" />
            <n-select v-model:value="levelFilter" :options="levelOptions" size="small" style="width: 105px" />
            <n-space align="center" :size="6">
              <n-switch v-model:value="autoScroll" size="small" />
              <n-text depth="3" style="font-size: 12px">{{ t('logs.autoScroll') }}</n-text>
            </n-space>
            <n-button size="small" secondary @click="logs = []">
              <template #icon><n-icon><TrashOutline /></n-icon></template>
              {{ t('logs.clear') }}
            </n-button>
          </n-space>
        </template>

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
      </n-card>
    </n-tab-pane>

    <n-tab-pane name="telemetry" :tab="t('logs.tabTelemetry')">
      <n-space vertical :size="14">
        <n-card size="small" :title="t('logs.telemetryTitle')">
          <template #header-extra>
            <n-space align="center" :size="8">
              <n-select
                v-model:value="telemetryInstanceId"
                :options="telemetryInstanceOptions"
                size="small"
                style="width: 220px"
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
          </template>

          <n-empty v-if="!telemetry" :description="t('logs.telemetryEmpty')" />

          <n-space v-else vertical :size="14">
            <n-grid cols="1 s:3" responsive="screen" :x-gap="14" :y-gap="12">
              <n-grid-item>
                <n-statistic :label="t('logs.statGpu')" :value="telemetry.gpu?.name || '--'" />
              </n-grid-item>
              <n-grid-item>
                <n-statistic
                  :label="t('logs.statVram')"
                  :value="`${telemetry.gpu?.vram_used_mb || 0} / ${telemetry.gpu?.vram_total_mb || 0} MiB`"
                />
                <n-progress type="line" :percentage="vramPercent" :indicator-placement="'inside'" style="margin-top: 6px" />
              </n-grid-item>
              <n-grid-item>
                <n-statistic
                  :label="t('logs.statUtilTemp')"
                  :value="`${telemetry.gpu?.util_pct ?? '--'}% / ${telemetry.gpu?.temp_c ?? '--'}°C`"
                />
                <n-text depth="3" style="font-size: 12px">{{ telemetry.fetched_at }}</n-text>
              </n-grid-item>
            </n-grid>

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

            <div class="log-terminal mono" style="height: 360px">
              {{ telemetry.llama_log_tail }}
            </div>
          </n-space>
        </n-card>
      </n-space>
    </n-tab-pane>
  </n-tabs>
</template>

<style scoped>
.log-terminal {
  background: #0b0f14;
  color: #d6e2f0;
  border: 1px solid #243040;
  border-radius: 10px;
  padding: 14px;
  height: calc(100vh - 220px);
  min-height: 380px;
  overflow-y: auto;
  font-size: 12.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-all;
}

.log-empty {
  opacity: 0.55;
  padding: 12px 0;
}

.log-row {
  white-space: pre-wrap;
  word-break: break-all;
}

.log-ts {
  color: #64748b;
  margin-right: 8px;
}

.log-badge {
  color: #60a5fa;
  margin-right: 6px;
}

.log-inst {
  color: #a78bfa;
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
</style>
