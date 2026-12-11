<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage, type DataTableColumns, type SelectGroupOption, type SelectOption } from 'naive-ui'
import {
  RefreshOutline,
  RocketOutline,
  SaveOutline,
  SearchOutline,
  SwapHorizontalOutline,
} from '@vicons/ionicons5'
import { api, type HfInspectResult } from '../api'
import {
  busy,
  ctxPresets,
  fetchStatus,
  form,
  gpuPresets,
  isBusyPhase,
  modelPresets,
  quantOptions,
  snapshot,
  state,
} from '../store'

const router = useRouter()
const message = useMessage()

const checkingGpus = ref(false)
const inspectingRepo = ref(false)
const inspectModalOpen = ref(false)
const inspectData = ref<HfInspectResult | null>(null)

const gpuAvailability = computed(() => state.value?.gpu_availability || {})

function isGpuAvailable(key: string): boolean {
  const info = gpuAvailability.value[key]
  if (!info) return Boolean(state.value?.authenticated)
  return info.available
}

function gpuReason(key: string): string {
  const info = gpuAvailability.value[key]
  if (!info) return state.value?.authenticated ? '待检测' : '请先登录 Colab'
  return info.reason
}

function selectGpu(key: string) {
  if (!isGpuAvailable(key)) {
    message.warning(`${key} 当前不可用：${gpuReason(key)}`)
    return
  }
  form.gpu = key
}

const availableGpuCount = computed(() => {
  const keys = Object.keys(gpuPresets.value)
  const ok = keys.filter((k) => isGpuAvailable(k)).length
  return { ok, total: keys.length }
})

const gpuMismatch = computed(() => {
  const runningGpu = state.value?.active_gpu
  return Boolean(runningGpu && runningGpu.toUpperCase() !== form.gpu.toUpperCase())
})

const quantSelectOptions = computed(() =>
  quantOptions.value.map((q) => ({
    label: `${q.label} — ${q.size}`,
    value: q.id,
  }))
)

// Grouped model presets + supports typing any custom HF repo (tag + filterable)
const modelSelectOptions = computed<Array<SelectGroupOption | SelectOption>>(() => {
  const groups = new Map<string, SelectOption[]>()
  for (const m of modelPresets.value) {
    if (!groups.has(m.group)) groups.set(m.group, [])
    groups.get(m.group)!.push({
      label: `${m.label} [${m.min_gpu}] — ${m.repo}`,
      value: m.repo,
    })
  }
  const result: Array<SelectGroupOption | SelectOption> = []
  groups.forEach((children, name) => {
    result.push({ type: 'group', label: name, key: name, children })
  })
  return result
})

const ctxSelectOptions = computed<SelectOption[]>(() =>
  ctxPresets.value.map((c) => ({ label: c.label, value: c.value }))
)

const ngramOptions = [
  { label: 'auto（G4/80G 锁显存，L4/T4 放内存）', value: 'auto' },
  { label: '强制全进显存（推荐 G4 96GB）', value: '1' },
  { label: '强制卸载到 CPU/mmap（省显存）', value: '0' },
]

const thinkingOptions = [
  { label: 'off（关闭深度思考，响应更快）', value: 'off' },
  { label: 'on（开启深度思考链 <think>）', value: 'on' },
]

const inspectColumns: DataTableColumns<{ path: string; size_gb: number }> = [
  { title: 'GGUF 文件路径', key: 'path', ellipsis: { tooltip: true } },
  {
    title: '体积 (GB)',
    key: 'size_gb',
    width: 110,
    sorter: (a, b) => a.size_gb - b.size_gb,
  },
]

async function handleCheckGpus() {
  checkingGpus.value = true
  try {
    snapshot.value = await api.checkGpus()
    message.success(
      `可用 GPU 检测完成：${availableGpuCount.value.ok}/${availableGpuCount.value.total} 款显卡可用`
    )
  } catch (err: any) {
    message.error(err.message || '检测可用 GPU 失败')
  } finally {
    checkingGpus.value = false
  }
}

async function handleInspectRepo() {
  if (!form.hf_repo.trim()) return
  inspectingRepo.value = true
  try {
    inspectData.value = await api.inspectHfRepo(form.hf_repo.trim())
    inspectModalOpen.value = true
  } catch (err: any) {
    message.error(err.message || '探测仓库失败')
  } finally {
    inspectingRepo.value = false
  }
}

async function handleSave() {
  busy.value = true
  try {
    snapshot.value = await api.saveConfig({ ...form })
    message.success('配置已保存')
  } catch (err: any) {
    message.error(err.message || '保存失败')
  } finally {
    busy.value = false
  }
}

async function handleDeploy(recreateVm: boolean) {
  if (!isGpuAvailable(form.gpu)) {
    message.error(`目标显卡 ${form.gpu} 不可用：${gpuReason(form.gpu)}`)
    return
  }
  busy.value = true
  try {
    await api.deploy({ ...form }, recreateVm)
    message.success(
      recreateVm
        ? `已触发重建部署：正在销毁旧卡并申请 ${form.gpu}，请查看实时日志！`
        : '已触发部署任务，正在复用会话并加载模型...'
    )
    await fetchStatus(false, false)
    router.push({ name: 'logs' })
  } catch (err: any) {
    message.error(err.message || '触发部署失败')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <n-space vertical :size="16" v-if="state">
    <n-alert v-if="gpuMismatch" type="warning" title="检测到目标显卡与当前云端显卡不一致">
      当前云端正在运行的是 <strong>{{ state.active_gpu }}</strong>，你选择了 <strong>{{ form.gpu }}</strong>。
      要真正切换到 <strong>{{ form.gpu }}</strong>，请点击下方
      <strong>「切换 GPU 重建并部署」</strong>；直接点「复用会话部署」仍会留在 {{ state.active_gpu }} 上。
    </n-alert>

    <!-- 1. GPU Matrix with Auto-Detection & Unavailable Grayout -->
    <n-card size="medium">
      <template #header>
        <n-space align="center" :size="10">
          <span>1. 选择 Colab GPU 规格</span>
          <n-tag size="small" :type="availableGpuCount.ok > 0 ? 'success' : 'default'" :bordered="false" round>
            可用 {{ availableGpuCount.ok }} / {{ availableGpuCount.total }}
          </n-tag>
          <n-text v-if="state.gpu_checked_at" depth="3" style="font-size: 12px">
            检测于 {{ state.gpu_checked_at.split(' ')[1] || state.gpu_checked_at }}
          </n-text>
        </n-space>
      </template>

      <template #header-extra>
        <n-space :size="8">
          <n-button size="small" secondary :loading="checkingGpus" @click="handleCheckGpus">
            <template #icon><n-icon><RefreshOutline /></n-icon></template>
            自动检测可用 GPU
          </n-button>
          <n-button size="small" :disabled="busy" @click="handleSave">
            <template #icon><n-icon><SaveOutline /></n-icon></template>
            仅保存配置
          </n-button>
          <n-button
            size="small"
            type="primary"
            :disabled="busy || isBusyPhase || !state.authenticated"
            @click="handleDeploy(false)"
          >
            <template #icon><n-icon><RocketOutline /></n-icon></template>
            部署模型 (复用会话)
          </n-button>
          <n-button
            size="small"
            :type="gpuMismatch ? 'warning' : 'info'"
            :disabled="busy || isBusyPhase || !state.authenticated || !isGpuAvailable(form.gpu)"
            @click="handleDeploy(true)"
          >
            <template #icon><n-icon><SwapHorizontalOutline /></n-icon></template>
            切换 GPU 重建并部署
          </n-button>
        </n-space>
      </template>

      <n-grid cols="1 s:2 m:3 l:5" responsive="screen" :x-gap="12" :y-gap="12">
        <n-grid-item v-for="(preset, key) in gpuPresets" :key="key">
          <div
            class="gpu-tile"
            :class="{
              selected: form.gpu === key && isGpuAvailable(String(key)),
              disabled: !isGpuAvailable(String(key)),
            }"
            :title="!isGpuAvailable(String(key)) ? gpuReason(String(key)) : preset.note"
            @click="selectGpu(String(key))"
          >
            <div class="gpu-tile-head">
              <span class="gpu-tile-name">{{ key }} · {{ preset.vram_gb }}GB</span>
              <n-tag
                v-if="state.active_gpu && state.active_gpu.toUpperCase() === String(key).toUpperCase()"
                type="success"
                size="tiny"
                round
              >
                当前运行
              </n-tag>
              <n-tag
                v-else-if="!isGpuAvailable(String(key))"
                type="default"
                size="tiny"
                round
              >
                不可用
              </n-tag>
              <n-tag
                v-else
                type="info"
                size="tiny"
                :bordered="false"
                round
              >
                可用
              </n-tag>
            </div>
            <div class="gpu-tile-sub">
              ~{{ preset.est_cu_hr }} CU/hr · 8h 耗 {{ (preset.est_cu_hr * 8).toFixed(0) }} CU
            </div>
            <div class="gpu-tile-sub">推荐：{{ preset.recommended_quant }}</div>
            <div class="gpu-tile-note">
              {{ isGpuAvailable(String(key)) ? preset.note : gpuReason(String(key)) }}
            </div>
          </div>
        </n-grid-item>
      </n-grid>
    </n-card>

    <!-- 2. Model & Runtime Parameters -->
    <n-card title="2. 模型仓库（预置 + 手动输入）与参数配置" size="medium">
      <n-form label-placement="top" :model="form">
        <n-grid cols="1 m:2" responsive="screen" :x-gap="16">
          <n-form-item-gi :span="2" label="Hugging Face 模型仓库（支持下拉选预置主流模型，也可直接键入自定义 owner/repo 后回车）">
            <n-input-group>
              <n-select
                v-model:value="form.hf_repo"
                :options="modelSelectOptions"
                filterable
                tag
                placeholder="选择预置开源/量化模型，或直接输入 Hugging Face 仓库名"
              />
              <n-button secondary :loading="inspectingRepo" @click="handleInspectRepo">
                <template #icon><n-icon><SearchOutline /></n-icon></template>
                探测仓库 GGUF
              </n-button>
            </n-input-group>
          </n-form-item-gi>

          <n-form-item-gi label="Colab 会话名">
            <n-input v-model:value="form.session" placeholder="qwen4" />
          </n-form-item-gi>

          <n-form-item-gi label="量化档位（非 Qwen4 仓库自动回退匹配同位宽 GGUF）">
            <n-select v-model:value="form.quant" :options="quantSelectOptions" />
          </n-form-item-gi>

          <n-form-item-gi label="上下文窗口（支持选预设，也可直接键入自定义数值）">
            <n-select
              v-model:value="form.ctx_size"
              :options="ctxSelectOptions"
              filterable
              tag
              placeholder="选择预设上下文窗口或输入数值"
            />
          </n-form-item-gi>

          <n-form-item-gi label="CPU MoE 卸载层数 (auto / 0 / 2 / 14)">
            <n-input v-model:value="form.n_cpu_moe" />
          </n-form-item-gi>

          <n-form-item-gi label="n-gram 词表显存策略（仅 Qwen4 生效）">
            <n-select v-model:value="form.ngram_on_gpu" :options="ngramOptions" />
          </n-form-item-gi>

          <n-form-item-gi label="深度思考模式 (--reasoning)">
            <n-select v-model:value="form.thinking" :options="thinkingOptions" />
          </n-form-item-gi>

          <n-form-item-gi label="独立 OpenAI API 鉴权 Key（留空不校验）">
            <n-input
              v-model:value="form.api_key"
              type="password"
              show-password-on="click"
              placeholder="sk-..."
            />
          </n-form-item-gi>

          <n-form-item-gi label="空闲自动释放 GPU（分钟，0 = 关闭）">
            <n-input-number v-model:value="form.idle_stop_minutes" :min="0" :step="10" style="width: 100%" />
          </n-form-item-gi>
        </n-grid>

        <n-space :size="24" style="margin-top: 6px">
          <n-space align="center">
            <n-switch v-model:value="form.enable_mtp" />
            <span>启用 MTP 投机解码加速（Qwen4 自动生效）</span>
          </n-space>
          <n-space align="center">
            <n-switch v-model:value="form.enable_vision" />
            <span>加载视觉多模态投影 (mmproj)</span>
          </n-space>
        </n-space>
      </n-form>
    </n-card>

    <!-- HF Repository GGUF Inspector Modal -->
    <n-modal
      v-model:show="inspectModalOpen"
      preset="card"
      :title="`仓库 GGUF 文件列表 — ${inspectData?.repo || ''}`"
      style="max-width: 760px; width: 92vw"
    >
      <n-space vertical :size="10">
        <n-text depth="3">
          共检测到 <strong>{{ inspectData?.count || 0 }}</strong> 个 `.gguf` 文件（部署时会自动按选定量化档位或智能回退下载）：
        </n-text>
        <n-data-table
          :columns="inspectColumns"
          :data="inspectData?.files || []"
          size="small"
          :max-height="380"
        />
      </n-space>
    </n-modal>
  </n-space>
</template>

<style scoped>
.gpu-tile {
  border: 1.5px solid rgba(128, 128, 128, 0.28);
  border-radius: 10px;
  padding: 12px;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, opacity 0.15s ease;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.gpu-tile:hover:not(.disabled) {
  border-color: #3b82f6;
}

.gpu-tile.selected {
  border-color: #2563eb;
  box-shadow: 0 0 0 1px #2563eb;
}

.gpu-tile.disabled {
  opacity: 0.45;
  filter: grayscale(1);
  cursor: not-allowed;
  background: rgba(128, 128, 128, 0.08);
}

.gpu-tile-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.gpu-tile-name {
  font-weight: 700;
  font-size: 14px;
}

.gpu-tile-sub {
  font-size: 12px;
  opacity: 0.78;
}

.gpu-tile-note {
  font-size: 11.5px;
  opacity: 0.65;
  margin-top: 2px;
}
</style>
