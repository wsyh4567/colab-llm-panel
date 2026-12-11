<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useMessage } from 'naive-ui'
import { PulseOutline, TrashOutline } from '@vicons/ionicons5'
import { api, type RemoteTelemetry } from '../api'
import { logs, phaseMeta, state } from '../store'

const message = useMessage()

const keyword = ref('')
const levelFilter = ref<string>('all')
const autoScroll = ref(true)
const termRef = ref<HTMLElement | null>(null)

const telemetryLoading = ref(false)
const telemetry = ref<RemoteTelemetry | null>(null)

const levelOptions = [
  { label: '全部级别', value: 'all' },
  { label: '仅 Info', value: 'info' },
  { label: '仅 Warn', value: 'warn' },
  { label: '仅 Error', value: 'error' },
]

const filteredLogs = computed(() => {
  const kw = keyword.value.trim().toLowerCase()
  return logs.value.filter((item) => {
    if (levelFilter.value !== 'all' && item.level !== levelFilter.value) return false
    if (kw && !item.msg.toLowerCase().includes(kw)) return false
    return true
  })
})

const vramPercent = computed(() => {
  const used = telemetry.value?.gpu?.vram_used_mb || 0
  const total = telemetry.value?.gpu?.vram_total_mb || 0
  if (!total) return 0
  return Math.min(100, Math.round((used / total) * 100))
})

async function handleFetchTelemetry() {
  telemetryLoading.value = true
  try {
    telemetry.value = await api.remoteTelemetry()
    message.success('远端 GPU 遥测与 llama-server 日志已刷新')
  } catch (err: any) {
    message.error(err.message || '拉取远端遥测失败（请确认存在活跃 Colab 会话）')
  } finally {
    telemetryLoading.value = false
  }
}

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
    <n-tab-pane name="control" tab="容器与部署实时日志 (SSE)">
      <n-card size="small">
        <template #header>
          <n-space align="center" :size="10">
            <span>SSE 实时日志流</span>
            <n-tag v-if="state" :type="phaseMeta.type" size="small" round>
              {{ phaseMeta.label }}
            </n-tag>
          </n-space>
        </template>
        <template #header-extra>
          <n-space align="center" :size="10">
            <n-input v-model:value="keyword" size="small" placeholder="过滤关键字..." clearable style="width: 180px" />
            <n-select v-model:value="levelFilter" :options="levelOptions" size="small" style="width: 115px" />
            <n-space align="center" :size="6">
              <n-switch v-model:value="autoScroll" size="small" />
              <n-text depth="3" style="font-size: 12px">自动滚动</n-text>
            </n-space>
            <n-button size="small" secondary @click="logs = []">
              <template #icon><n-icon><TrashOutline /></n-icon></template>
              清屏
            </n-button>
          </n-space>
        </template>

        <div ref="termRef" class="log-terminal mono">
          <div v-if="!filteredLogs.length" class="log-empty">暂无匹配的实时日志...</div>
          <div
            v-for="(entry, idx) in filteredLogs"
            :key="idx"
            class="log-row"
            :class="`lv-${entry.level}`"
          >
            <span class="log-ts">{{ entry.ts }}</span>
            <span class="log-badge">[{{ entry.level }}]</span>
            <span class="log-msg">{{ entry.msg }}</span>
          </div>
        </div>
      </n-card>
    </n-tab-pane>

    <n-tab-pane name="telemetry" tab="远端 GPU 显存与 llama-server.log">
      <n-space vertical :size="14">
        <n-card size="small" title="Colab VM 实时硬件遥测 (nvidia-smi)">
          <template #header-extra>
            <n-button
              size="small"
              type="primary"
              :loading="telemetryLoading"
              :disabled="!state?.sessions?.length"
              @click="handleFetchTelemetry"
            >
              <template #icon><n-icon><PulseOutline /></n-icon></template>
              拉取最新遥测与日志
            </n-button>
          </template>

          <n-empty v-if="!telemetry" description="点击右上角「拉取最新遥测与日志」查看远端 GPU 显存、温度、磁盘缓存与 llama-server 日志" />

          <n-space v-else vertical :size="14">
            <n-grid cols="1 s:3" responsive="screen" :x-gap="14" :y-gap="12">
              <n-grid-item>
                <n-statistic label="GPU 型号" :value="telemetry.gpu?.name || '未检测到'" />
              </n-grid-item>
              <n-grid-item>
                <n-statistic
                  label="显存占用"
                  :value="`${telemetry.gpu?.vram_used_mb || 0} / ${telemetry.gpu?.vram_total_mb || 0} MiB`"
                />
                <n-progress type="line" :percentage="vramPercent" :indicator-placement="'inside'" style="margin-top: 6px" />
              </n-grid-item>
              <n-grid-item>
                <n-statistic
                  label="利用率 / 温度"
                  :value="`${telemetry.gpu?.util_pct ?? '--'}% / ${telemetry.gpu?.temp_c ?? '--'}°C`"
                />
                <n-text depth="3" style="font-size: 12px">采集时间：{{ telemetry.fetched_at }}</n-text>
              </n-grid-item>
            </n-grid>

            <n-descriptions bordered :column="1" label-placement="left" size="small">
              <n-descriptions-item label="磁盘空间 (/content)">
                <span class="mono">{{ telemetry.disk || '--' }}</span>
              </n-descriptions-item>
              <n-descriptions-item label="已缓存 GGUF 文件">
                <div v-if="telemetry.cached_models?.length" class="mono" style="white-space: pre-wrap; font-size: 12px">
                  {{ telemetry.cached_models.join('\n') }}
                </div>
                <span v-else>暂无缓存</span>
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
  margin-right: 8px;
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
