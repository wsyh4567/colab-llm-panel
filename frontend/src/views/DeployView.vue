<script setup lang="ts">
import { computed, h, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NButton, useDialog, useMessage, type DataTableColumns, type SelectGroupOption, type SelectOption } from 'naive-ui'
import {
  AddOutline,
  ChatbubblesOutline,
  LinkOutline,
  PeopleOutline,
  PowerOutline,
  RefreshOutline,
  RocketOutline,
  SaveOutline,
  SearchOutline,
  SwapHorizontalOutline,
  TimeOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { api, type DeployConfig, type HfInspectResult, type ModelInstance } from '../api'
import {
  accounts,
  applySnapshot,
  busy,
  ctxPresets,
  defaultAccountId,
  fetchStatus,
  getAccountById,
  gpuPresets,
  instances,
  isInstanceBusy,
  modelPresets,
  phaseMetaFor,
  quantOptions,
  selectedInstance,
  selectedInstanceId,
  state,
} from '../store'
import { locale, t } from '../i18n'

const route = useRoute()
const router = useRouter()
const message = useMessage()
const dialog = useDialog()

const checkingGpus = ref(false)
const inspectingRepo = ref(false)
const inspectModalOpen = ref(false)
const inspectData = ref<HfInspectResult | null>(null)
const isCreatingNew = ref(false)

const editMeta = reactive({
  name: '',
  model_alias: '',
})

const editCfg = reactive<DeployConfig>({
  account_id: 'default',
  session: 'colab-llm',
  gpu: 'L4',
  hf_repo: 'unsloth/Qwen4-35B-A3B-GGUF',
  quant: 'auto',
  ctx_size: 'auto',
  n_cpu_moe: 'auto',
  ngram_on_gpu: 'auto',
  thinking: 'off',
  enable_vision: false,
  enable_mtp: true,
  api_key: '',
  hf_token: '',
  idle_stop_minutes: 0,
  schedule_enabled: false,
  schedule_start: '09:00',
  schedule_end: '23:00',
  schedule_days: [1, 2, 3, 4, 5, 6, 7],
  schedule_timezone: 'Asia/Shanghai',
  schedule_auto_start: true,
})

function loadInstanceIntoEditor(inst: ModelInstance | null) {
  if (!inst) return
  isCreatingNew.value = false
  selectedInstanceId.value = inst.id
  editMeta.name = inst.name
  editMeta.model_alias = inst.model_alias
  Object.assign(editCfg, {
    ...inst.config,
    account_id: inst.config.account_id || defaultAccountId.value,
    schedule_enabled: Boolean(inst.config.schedule_enabled),
    schedule_start: inst.config.schedule_start || '09:00',
    schedule_end: inst.config.schedule_end || '23:00',
    schedule_days: [...(inst.config.schedule_days || [1, 2, 3, 4, 5, 6, 7])],
    schedule_timezone: inst.config.schedule_timezone || 'Asia/Shanghai',
    schedule_auto_start: inst.config.schedule_auto_start ?? true,
  })
}

function startNewInstanceDraft() {
  isCreatingNew.value = true
  const nextNum = instances.value.length + 1
  const preset = modelPresets.value[Math.min(nextNum - 1, modelPresets.value.length - 1)] || modelPresets.value[0]
  const repo = preset?.repo || 'unsloth/Qwen3-Coder-30B-A3B-Instruct-GGUF'
  const baseName = repo.split('/').pop()?.replace(/-?gguf$/i, '') || `model-${nextNum}`
  editMeta.name = baseName
  editMeta.model_alias = baseName.toLowerCase().replace(/[^a-z0-9_-]+/g, '-')
  Object.assign(editCfg, {
    account_id: defaultAccountId.value,
    session: `colab-llm-${nextNum}`,
    gpu: 'L4',
    hf_repo: repo,
    quant: 'auto',
    ctx_size: 'auto',
    n_cpu_moe: 'auto',
    ngram_on_gpu: 'auto',
    thinking: 'off',
    enable_vision: false,
    enable_mtp: true,
    api_key: '',
    hf_token: '',
    idle_stop_minutes: 0,
    schedule_enabled: false,
    schedule_start: '09:00',
    schedule_end: '23:00',
    schedule_days: [1, 2, 3, 4, 5, 6, 7],
    schedule_timezone: 'Asia/Shanghai',
    schedule_auto_start: true,
  })
}

watch(
  () => editCfg.hf_repo,
  (repo) => {
    if (!isCreatingNew.value || !repo) return
    const base = repo.split('/').pop()?.replace(/-?gguf$/i, '') || ''
    if (base) {
      editMeta.name = base
      editMeta.model_alias = base.toLowerCase().replace(/[^a-z0-9_-]+/g, '-')
    }
  }
)

onMounted(() => {
  if (route.query.new === '1') {
    startNewInstanceDraft()
  } else if (typeof route.query.instance === 'string') {
    const found = instances.value.find((i) => i.id === route.query.instance)
    loadInstanceIntoEditor(found || selectedInstance.value)
  } else if (selectedInstance.value) {
    loadInstanceIntoEditor(selectedInstance.value)
  } else {
    startNewInstanceDraft()
  }
})

const currentInst = computed(() => (isCreatingNew.value ? null : selectedInstance.value))
const currentBusy = computed(() => isInstanceBusy(currentInst.value))
const selectedAccount = computed(() => getAccountById(editCfg.account_id))
const selectedAccountAuthed = computed(() => Boolean(selectedAccount.value?.runtime.authenticated))
const gpuAvailability = computed(
  () => selectedAccount.value?.runtime.gpu_availability || state.value?.gpu_availability || {}
)

const accountSelectOptions = computed<SelectOption[]>(() =>
  accounts.value.map((a) => {
    const bal =
      a.runtime.authenticated && a.runtime.cu_balance !== null && a.runtime.cu_balance !== undefined
        ? `${a.runtime.cu_balance.toFixed(1)} CU`
        : locale.value === 'zh'
          ? '未登录'
          : 'Signed out'
    const emailPart = a.email ? ` (${a.email})` : ''
    return {
      label: `${a.name}${emailPart} — ${bal}`,
      value: a.id,
    }
  })
)

const weekdayOptions = computed(() =>
  locale.value === 'zh'
    ? [
        { label: '周一', value: 1 },
        { label: '周二', value: 2 },
        { label: '周三', value: 3 },
        { label: '周四', value: 4 },
        { label: '周五', value: 5 },
        { label: '周六', value: 6 },
        { label: '周日', value: 7 },
      ]
    : [
        { label: 'Mon', value: 1 },
        { label: 'Tue', value: 2 },
        { label: 'Wed', value: 3 },
        { label: 'Thu', value: 4 },
        { label: 'Fri', value: 5 },
        { label: 'Sat', value: 6 },
        { label: 'Sun', value: 7 },
      ]
)

const timezoneOptions: SelectOption[] = [
  { label: 'Asia/Shanghai (北京时间 UTC+8)', value: 'Asia/Shanghai' },
  { label: 'Asia/Tokyo (UTC+9)', value: 'Asia/Tokyo' },
  { label: 'Asia/Singapore (UTC+8)', value: 'Asia/Singapore' },
  { label: 'America/Los_Angeles (PT)', value: 'America/Los_Angeles' },
  { label: 'America/New_York (ET)', value: 'America/New_York' },
  { label: 'Europe/London (UK)', value: 'Europe/London' },
  { label: 'UTC', value: 'UTC' },
]

function applySchedulePreset(kind: 'daytime' | 'workday' | 'night_stop') {
  editCfg.schedule_enabled = true
  if (kind === 'daytime') {
    editCfg.schedule_start = '09:00'
    editCfg.schedule_end = '23:00'
    editCfg.schedule_days = [1, 2, 3, 4, 5, 6, 7]
    editCfg.schedule_auto_start = true
  } else if (kind === 'workday') {
    editCfg.schedule_start = '09:00'
    editCfg.schedule_end = '21:00'
    editCfg.schedule_days = [1, 2, 3, 4, 5]
    editCfg.schedule_auto_start = true
  } else {
    editCfg.schedule_start = '08:00'
    editCfg.schedule_end = '23:30'
    editCfg.schedule_days = [1, 2, 3, 4, 5, 6, 7]
    editCfg.schedule_auto_start = false
  }
}

function isGpuAvailable(key: string): boolean {
  const info = gpuAvailability.value[key]
  if (!info) return selectedAccountAuthed.value
  return info.available
}

function gpuReason(key: string): string {
  const info = gpuAvailability.value[key]
  if (!info) return selectedAccountAuthed.value ? (locale.value === 'zh' ? '待检测' : 'Pending') : (locale.value === 'zh' ? '该账号未登录 Colab' : 'Account not signed in')
  return info.reason
}

function selectGpu(key: string) {
  if (!isGpuAvailable(key)) {
    message.warning(`${key}: ${gpuReason(key)}`)
    return
  }
  editCfg.gpu = key
}

const availableGpuCount = computed(() => {
  const keys = Object.keys(gpuPresets.value)
  const ok = keys.filter((k) => isGpuAvailable(k)).length
  return { ok, total: keys.length }
})

const gpuMismatch = computed(() => {
  const runningGpu = currentInst.value?.runtime.active_gpu
  return Boolean(runningGpu && runningGpu.toUpperCase() !== editCfg.gpu.toUpperCase())
})

const quantSelectOptions = computed(() =>
  quantOptions.value.map((q) => ({ label: `${q.label} — ${q.size}`, value: q.id }))
)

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

const ngramOptions = computed(() =>
  locale.value === 'zh'
    ? [
        { label: 'auto（G4/80G 锁显存，L4/T4 放内存）', value: 'auto' },
        { label: '强制全进显存（推荐 G4 96GB）', value: '1' },
        { label: '强制卸载到 CPU/mmap（省显存）', value: '0' },
      ]
    : [
        { label: 'auto (VRAM on G4/80G, mmap on L4/T4)', value: 'auto' },
        { label: 'Force in VRAM (G4 96GB)', value: '1' },
        { label: 'Force CPU/mmap (save VRAM)', value: '0' },
      ]
)

const thinkingOptions = computed(() =>
  locale.value === 'zh'
    ? [
        { label: 'off（关闭深度思考，响应更快）', value: 'off' },
        { label: 'on（开启深度思考链 <think>）', value: 'on' },
      ]
    : [
        { label: 'off (faster response)', value: 'off' },
        { label: 'on (enable <think> chain)', value: 'on' },
      ]
)

const inspectColumns = computed<DataTableColumns<{ path: string; size_gb: number }>>(() => [
  { title: locale.value === 'zh' ? 'GGUF 文件路径' : 'GGUF Path', key: 'path', ellipsis: { tooltip: true } },
  { title: locale.value === 'zh' ? '大小 (GB)' : 'Size (GB)', key: 'size_gb', width: 110, sorter: (a, b) => a.size_gb - b.size_gb },
  {
    title: locale.value === 'zh' ? '选用' : 'Use',
    key: 'pick',
    width: 90,
    render: (row) =>
      h(
        NButton,
        {
          size: 'tiny',
          type: 'primary',
          secondary: true,
          onClick: () => {
            editCfg.quant = row.path
            inspectModalOpen.value = false
            message.success(
              locale.value === 'zh' ? `已选用文件：${row.path}` : `Selected file: ${row.path}`
            )
          },
        },
        { default: () => (locale.value === 'zh' ? '选用' : 'Select') }
      ),
  },
])

async function handleCheckGpus() {
  checkingGpus.value = true
  try {
    applySnapshot(await api.checkGpus(editCfg.account_id), false)
    message.success(`${availableGpuCount.value.ok}/${availableGpuCount.value.total}`)
  } catch (err: any) {
    message.error(err.message || 'Check failed')
  } finally {
    checkingGpus.value = false
  }
}

async function handleInspectRepo() {
  if (!editCfg.hf_repo.trim()) return
  inspectingRepo.value = true
  try {
    inspectData.value = await api.inspectHfRepo(editCfg.hf_repo.trim())
    inspectModalOpen.value = true
  } catch (err: any) {
    message.error(err.message || 'Inspect failed')
  } finally {
    inspectingRepo.value = false
  }
}

async function handleSave() {
  busy.value = true
  try {
    if (isCreatingNew.value || !currentInst.value) {
      const res = await api.createInstance({
        name: editMeta.name,
        model_alias: editMeta.model_alias,
        config: { ...editCfg },
        auto_deploy: false,
      })
      applySnapshot(res.snapshot, false)
      loadInstanceIntoEditor(res.instance)
      message.success(locale.value === 'zh' ? `已创建模型实例「${res.instance.name}」` : `Created ${res.instance.name}`)
    } else {
      const res = await api.updateInstance(currentInst.value.id, {
        name: editMeta.name,
        model_alias: editMeta.model_alias,
        config: { ...editCfg },
      })
      applySnapshot(res.snapshot, false)
      loadInstanceIntoEditor(res.instance)
      message.success(locale.value === 'zh' ? '模型实例配置已保存' : 'Configuration saved')
    }
  } catch (err: any) {
    message.error(err.message || 'Save failed')
  } finally {
    busy.value = false
  }
}

async function handleDeploy(recreateVm: boolean) {
  if (!isGpuAvailable(editCfg.gpu)) {
    message.error(`${editCfg.gpu}: ${gpuReason(editCfg.gpu)}`)
    return
  }
  busy.value = true
  try {
    let targetId = currentInst.value?.id || ''
    if (isCreatingNew.value || !targetId) {
      const created = await api.createInstance({
        name: editMeta.name,
        model_alias: editMeta.model_alias,
        config: { ...editCfg },
        auto_deploy: true,
      })
      applySnapshot(created.snapshot, false)
      loadInstanceIntoEditor(created.instance)
      targetId = created.instance.id
    } else {
      await api.deployInstance(targetId, {
        name: editMeta.name,
        model_alias: editMeta.model_alias,
        config: { ...editCfg },
        recreate_vm: recreateVm,
      })
      await fetchStatus(false, false)
    }
    message.success(
      locale.value === 'zh'
        ? `已触发模型部署（GPU=${editCfg.gpu}），跳转到实时日志查看进度`
        : `Deployment started (GPU=${editCfg.gpu})`
    )
    router.push({ name: 'logs', query: { instance: targetId } })
  } catch (err: any) {
    message.error(err.message || 'Deploy failed')
  } finally {
    busy.value = false
  }
}

async function handleReconnectCurrent() {
  if (!currentInst.value) return
  busy.value = true
  try {
    applySnapshot(await api.reconnectInstanceTunnel(currentInst.value.id), false)
    message.success(locale.value === 'zh' ? '已重连隧道' : 'Tunnel reconnected')
  } catch (err: any) {
    message.error(err.message || 'Reconnect failed')
  } finally {
    busy.value = false
  }
}

function confirmStopCurrent() {
  if (!currentInst.value) return
  const inst = currentInst.value
  dialog.error({
    title: locale.value === 'zh' ? `释放「${inst.name}」的云端 GPU？` : `Release GPU for "${inst.name}"?`,
    content:
      locale.value === 'zh'
        ? `将立即断开隧道并销毁会话「${inst.config.session}」，停止该实例计费。`
        : `Terminates session "${inst.config.session}" immediately.`,
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      busy.value = true
      try {
        applySnapshot(await api.stopInstance(inst.id), false)
        message.success(locale.value === 'zh' ? '已释放云端 GPU' : 'Released GPU')
      } catch (err: any) {
        message.error(err.message || 'Stop failed')
      } finally {
        busy.value = false
      }
    },
  })
}

function confirmDeleteInstance() {
  if (!currentInst.value) return
  const inst = currentInst.value
  dialog.error({
    title: locale.value === 'zh' ? `删除模型实例「${inst.name}」？` : `Delete "${inst.name}"?`,
    content:
      locale.value === 'zh'
        ? `如果该实例正在运行，将先释放其 Colab 会话「${inst.config.session}」再移除配置。`
        : `Stops Colab session "${inst.config.session}" if active and deletes this model instance.`,
    positiveText: t('common.delete'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      busy.value = true
      try {
        const snap = await api.deleteInstance(inst.id)
        applySnapshot(snap, false)
        if (snap.instances.length) {
          loadInstanceIntoEditor(snap.instances[0])
        } else {
          startNewInstanceDraft()
        }
        message.success(locale.value === 'zh' ? '模型实例已删除' : 'Instance deleted')
      } catch (err: any) {
        message.error(err.message || 'Delete failed')
      } finally {
        busy.value = false
      }
    },
  })
}
</script>

<template>
  <div v-if="state" class="deploy-stack">
    <!-- Multi-Instance Switcher Bar -->
    <div class="v-surface">
      <div class="v-surface-head">
        <div>
          <div class="v-surface-title">{{ t('deploy.instancesBar') }}</div>
          <div class="v-surface-sub">
            {{
              locale === 'zh'
                ? '点选模型实例进行参数配置、显卡切换、部署或释放'
                : 'Select an instance to configure, switch GPU, deploy, or release'
            }}
          </div>
        </div>
        <n-space :size="8">
          <n-button size="small" secondary @click="startNewInstanceDraft">
            <template #icon><n-icon><AddOutline /></n-icon></template>
            {{ t('deploy.addInstance') }}
          </n-button>
          <n-button
            v-if="currentInst"
            size="small"
            type="error"
            quaternary
            :disabled="busy"
            @click="confirmDeleteInstance"
          >
            <template #icon><n-icon><TrashOutline /></n-icon></template>
            {{ t('deploy.deleteInstance') }}
          </n-button>
        </n-space>
      </div>

      <div class="v-surface-body">
        <div class="inst-bar">
          <div
            v-for="inst in instances"
            :key="inst.id"
            class="inst-pill"
            :class="{ active: !isCreatingNew && selectedInstanceId === inst.id }"
            @click="loadInstanceIntoEditor(inst)"
          >
            <span
              class="status-dot"
              :class="
                inst.runtime.phase === 'running'
                  ? 'online'
                  : inst.runtime.phase === 'deploying' || inst.runtime.phase === 'starting'
                    ? 'busy'
                    : inst.runtime.phase === 'error'
                      ? 'error'
                      : 'idle'
              "
            />
            <span class="inst-pill-name">{{ inst.name }}</span>
            <span class="inst-pill-gpu mono">{{ inst.runtime.active_gpu || inst.config.gpu }}</span>
            <span class="inst-pill-phase">{{ phaseMetaFor(inst.runtime.phase).label }}</span>
          </div>

          <div v-if="isCreatingNew" class="inst-pill active draft">
            <span class="status-dot busy" />
            <span class="inst-pill-name">+ {{ editMeta.name || t('deploy.addInstance') }}</span>
            <span class="inst-pill-phase">{{ locale === 'zh' ? '新建草稿' : 'New Draft' }}</span>
          </div>
        </div>
      </div>
    </div>

    <n-alert v-if="gpuMismatch && currentInst" type="warning" :title="t('deploy.mismatchTitle')">
      {{ currentInst.name }}: {{ currentInst.runtime.active_gpu }} → {{ editCfg.gpu }}
    </n-alert>

    <!-- 1. GPU Matrix -->
    <div class="v-surface">
      <div class="v-surface-head">
        <div class="section-head-left">
          <span class="v-surface-title">{{ t('deploy.gpuSection') }}</span>
          <span v-if="selectedAccount" class="meta-chip tabular">
            {{ selectedAccount.name }}
            <template v-if="selectedAccount.runtime.cu_balance !== null && selectedAccount.runtime.cu_balance !== undefined">
              · {{ selectedAccount.runtime.cu_balance.toFixed(1) }} CU
            </template>
          </span>
          <span class="v-kpi-badge" :class="availableGpuCount.ok > 0 ? 'ok' : 'neutral'">
            {{ t('deploy.availableCount', availableGpuCount) }}
          </span>
        </div>

        <n-space :size="7" wrap>
          <n-button size="small" secondary :loading="checkingGpus" @click="handleCheckGpus">
            <template #icon><n-icon><RefreshOutline /></n-icon></template>
            {{ t('deploy.checkGpus') }}
          </n-button>
          <n-button size="small" secondary :disabled="busy" @click="handleSave">
            <template #icon><n-icon><SaveOutline /></n-icon></template>
            {{ t('deploy.saveOnly') }}
          </n-button>
          <n-button
            size="small"
            type="primary"
            :disabled="busy || currentBusy || !selectedAccountAuthed"
            @click="handleDeploy(false)"
          >
            <template #icon><n-icon><RocketOutline /></n-icon></template>
            {{ t('deploy.deployReuse') }}
          </n-button>
          <n-button
            v-if="!isCreatingNew && currentInst?.runtime.phase === 'running'"
            size="small"
            secondary
            @click="router.push({ name: 'chat', query: { instance: currentInst.id } })"
          >
            <template #icon><n-icon><ChatbubblesOutline /></n-icon></template>
            {{ t('overview.btnChat') }}
          </n-button>
          <n-button
            v-if="!isCreatingNew"
            size="small"
            secondary
            :disabled="busy || !selectedAccountAuthed"
            @click="handleReconnectCurrent"
          >
            <template #icon><n-icon><LinkOutline /></n-icon></template>
            {{ t('overview.btnReconnect') }}
          </n-button>
          <n-button
            v-if="!isCreatingNew"
            size="small"
            :type="gpuMismatch ? 'warning' : 'default'"
            secondary
            :disabled="busy || currentBusy || !selectedAccountAuthed || !isGpuAvailable(editCfg.gpu)"
            @click="handleDeploy(true)"
          >
            <template #icon><n-icon><SwapHorizontalOutline /></n-icon></template>
            {{ t('deploy.deployRecreate') }}
          </n-button>
          <n-button
            v-if="!isCreatingNew"
            size="small"
            type="error"
            quaternary
            :disabled="busy || !selectedAccountAuthed"
            @click="confirmStopCurrent"
          >
            <template #icon><n-icon><PowerOutline /></n-icon></template>
            {{ t('overview.btnStop') }}
          </n-button>
        </n-space>
      </div>

      <div class="v-surface-body">
        <div class="gpu-grid">
          <div
            v-for="(preset, key) in gpuPresets"
            :key="key"
            class="gpu-tile"
            :class="{
              selected: editCfg.gpu === key && isGpuAvailable(String(key)),
              disabled: !isGpuAvailable(String(key)),
            }"
            :title="!isGpuAvailable(String(key)) ? gpuReason(String(key)) : preset.note"
            @click="selectGpu(String(key))"
          >
            <div class="gpu-tile-head">
              <span class="gpu-tile-name">{{ key }} <span class="gpu-vram mono">{{ preset.vram_gb }}GB</span></span>
              <span
                v-if="currentInst?.runtime.active_gpu && currentInst.runtime.active_gpu.toUpperCase() === String(key).toUpperCase()"
                class="v-kpi-badge ok"
              >
                {{ t('deploy.gpuRunning') }}
              </span>
              <span v-else-if="!isGpuAvailable(String(key))" class="v-kpi-badge neutral">
                {{ t('deploy.gpuUnavailable') }}
              </span>
              <span v-else class="gpu-dot-ok" />
            </div>
            <div class="gpu-tile-sub tabular">
              ~{{ preset.est_cu_hr }} {{ t('common.cuPerHr') }} ·
              {{ locale === 'zh' ? `8h ≈ ${(preset.est_cu_hr * 8).toFixed(0)} CU` : `8h ≈ ${(preset.est_cu_hr * 8).toFixed(0)} CU` }}
            </div>
            <div class="gpu-tile-quant mono">{{ preset.recommended_quant }}</div>
            <div class="gpu-tile-note">{{ isGpuAvailable(String(key)) ? preset.note : gpuReason(String(key)) }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 2. Model & Runtime Parameters -->
    <div class="v-surface">
      <div class="v-surface-head">
        <div class="v-surface-title">{{ t('deploy.modelSection') }}</div>
      </div>
      <div class="v-surface-body">
        <n-form label-placement="top">
          <n-grid cols="1 m:4" responsive="screen" :x-gap="16">
            <n-form-item-gi :label="t('deploy.accountField')">
              <n-input-group>
                <n-select v-model:value="editCfg.account_id" :options="accountSelectOptions" />
                <n-button secondary @click="router.push({ name: 'accounts' })" :title="t('nav.accounts')">
                  <template #icon><n-icon><PeopleOutline /></n-icon></template>
                </n-button>
              </n-input-group>
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.instanceName')">
              <n-input v-model:value="editMeta.name" placeholder="Qwen4-35B-A3B" />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.modelAlias')">
              <n-input v-model:value="editMeta.model_alias" placeholder="qwen4-35b-a3b" />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.sessionName')">
              <n-input v-model:value="editCfg.session" placeholder="colab-llm-2" />
            </n-form-item-gi>
          </n-grid>

          <n-grid cols="1 m:2" responsive="screen" :x-gap="16">
            <n-form-item-gi :span="2" :label="t('deploy.hfRepo')">
              <n-input-group>
                <n-select
                  v-model:value="editCfg.hf_repo"
                  :options="modelSelectOptions"
                  filterable
                  tag
                  placeholder="owner/repo"
                />
                <n-button secondary :loading="inspectingRepo" @click="handleInspectRepo">
                  <template #icon><n-icon><SearchOutline /></n-icon></template>
                  {{ t('deploy.inspectRepo') }}
                </n-button>
              </n-input-group>
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.quant')">
              <n-select
                v-model:value="editCfg.quant"
                :options="quantSelectOptions"
                filterable
                tag
                :placeholder="locale === 'zh' ? '选预设，或直接输入任意量化名/具体 .gguf 文件名' : 'Select preset or type any quant / exact .gguf filename'"
              />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.ctxSize')">
              <n-select v-model:value="editCfg.ctx_size" :options="ctxSelectOptions" filterable tag />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.nCpuMoe')">
              <n-input v-model:value="editCfg.n_cpu_moe" />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.ngram')">
              <n-select v-model:value="editCfg.ngram_on_gpu" :options="ngramOptions" />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.thinking')">
              <n-select v-model:value="editCfg.thinking" :options="thinkingOptions" />
            </n-form-item-gi>

            <n-form-item-gi :label="t('deploy.idleStop')">
              <n-input-number v-model:value="editCfg.idle_stop_minutes" :min="0" :step="10" style="width: 100%" />
            </n-form-item-gi>

            <n-form-item-gi :span="2" :label="t('deploy.hfToken')">
              <n-input v-model:value="editCfg.hf_token" type="password" show-password-on="click" placeholder="hf_..." />
            </n-form-item-gi>
          </n-grid>

          <n-space :size="24" style="margin-top: 4px" wrap>
            <n-space align="center">
              <n-switch v-model:value="editCfg.enable_mtp" />
              <span>{{ t('deploy.enableMtp') }}</span>
            </n-space>
            <n-space align="center">
              <n-switch v-model:value="editCfg.enable_vision" />
              <span>{{ t('deploy.enableVision') }}</span>
            </n-space>
          </n-space>
        </n-form>
      </div>
    </div>

    <!-- 3. Scheduled Active Window -->
    <div class="v-surface">
      <div class="v-surface-head">
        <div class="section-head-left">
          <n-icon :size="16" style="color: var(--text-muted)"><TimeOutline /></n-icon>
          <span class="v-surface-title">{{ t('deploy.scheduleSection') }}</span>
          <span
            v-if="editCfg.schedule_enabled && currentInst?.schedule_status"
            class="v-kpi-badge"
            :class="currentInst.schedule_status.in_window ? 'ok' : 'neutral'"
          >
            {{ currentInst.schedule_status.in_window ? t('overview.scheduleInWindow') : t('overview.scheduleSleeping') }}
            · {{ currentInst.schedule_status.local_time }}
          </span>
        </div>

        <n-space align="center" :size="8">
          <span style="font-size: 12.5px; color: var(--text-secondary)">{{ t('deploy.scheduleEnable') }}</span>
          <n-switch v-model:value="editCfg.schedule_enabled" />
        </n-space>
      </div>

      <div class="v-surface-body">
        <n-space vertical :size="14">
          <n-space :size="8" wrap>
            <n-button size="tiny" secondary @click="applySchedulePreset('daytime')">
              {{ t('deploy.presetDaytime') }}
            </n-button>
            <n-button size="tiny" secondary @click="applySchedulePreset('workday')">
              {{ t('deploy.presetWorkday') }}
            </n-button>
            <n-button size="tiny" secondary @click="applySchedulePreset('night_stop')">
              {{ t('deploy.presetNightStopOnly') }}
            </n-button>
          </n-space>

          <n-form label-placement="top" :disabled="!editCfg.schedule_enabled">
            <n-grid cols="1 m:3" responsive="screen" :x-gap="16">
              <n-form-item-gi :label="t('deploy.scheduleStart')">
                <n-time-picker
                  v-model:formatted-value="editCfg.schedule_start"
                  format="HH:mm"
                  value-format="HH:mm"
                  style="width: 100%"
                />
              </n-form-item-gi>

              <n-form-item-gi :label="t('deploy.scheduleEnd')">
                <n-time-picker
                  v-model:formatted-value="editCfg.schedule_end"
                  format="HH:mm"
                  value-format="HH:mm"
                  style="width: 100%"
                />
              </n-form-item-gi>

              <n-form-item-gi :label="t('deploy.scheduleTimezone')">
                <n-select
                  v-model:value="editCfg.schedule_timezone"
                  :options="timezoneOptions"
                  filterable
                  tag
                />
              </n-form-item-gi>
            </n-grid>

            <n-form-item :label="t('deploy.scheduleDays')">
              <n-checkbox-group v-model:value="editCfg.schedule_days">
                <n-space :size="14" wrap>
                  <n-checkbox v-for="d in weekdayOptions" :key="d.value" :value="d.value" :label="d.label" />
                </n-space>
              </n-checkbox-group>
            </n-form-item>

            <n-space align="center" :size="10">
              <n-switch v-model:value="editCfg.schedule_auto_start" :disabled="!editCfg.schedule_enabled" />
              <span>{{ t('deploy.scheduleAutoStart') }}</span>
            </n-space>
          </n-form>

          <div class="schedule-note">
            {{ t('deploy.scheduleTip') }}
          </div>
        </n-space>
      </div>
    </div>

    <!-- HF GGUF Inspector Modal -->
    <n-modal
      v-model:show="inspectModalOpen"
      preset="card"
      :title="`GGUF — ${inspectData?.repo || ''}`"
      style="max-width: 760px; width: 92vw"
    >
      <n-data-table :columns="inspectColumns" :data="inspectData?.files || []" size="small" :max-height="380" />
    </n-modal>
  </div>
</template>

<style scoped>
.deploy-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.section-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.meta-chip {
  font-size: 11.5px;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  border: 1px solid var(--border-hairline);
  padding: 2px 8px;
  border-radius: 6px;
}

.inst-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.inst-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 9px;
  background: var(--bg-canvas);
  border: 1px solid var(--border-hairline);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}

.inst-pill:hover {
  border-color: var(--border-strong);
}

.inst-pill.active {
  background: var(--bg-surface);
  border-color: var(--accent-primary);
  box-shadow: 0 0 0 1px var(--accent-primary);
}

.inst-pill-name {
  font-weight: 600;
  font-size: 13px;
  color: var(--text-primary);
}

.inst-pill-gpu {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.inst-pill-phase {
  font-size: 11.5px;
  color: var(--text-muted);
}

.gpu-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

@media (max-width: 1180px) {
  .gpu-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .gpu-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

.gpu-tile {
  background: var(--bg-canvas);
  border: 1px solid var(--border-hairline);
  border-radius: 10px;
  padding: 13px 14px;
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.gpu-tile:hover:not(.disabled) {
  border-color: var(--border-strong);
  background: var(--bg-surface);
}

.gpu-tile.selected {
  background: var(--bg-surface);
  border-color: var(--accent-primary);
  box-shadow: 0 0 0 1px var(--accent-primary);
}

.gpu-tile.disabled {
  opacity: 0.42;
  filter: grayscale(1);
  cursor: not-allowed;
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
  color: var(--text-primary);
}

.gpu-vram {
  font-size: 11.5px;
  font-weight: 500;
  color: var(--text-muted);
}

.gpu-dot-ok {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #10b981;
}

.gpu-tile-sub {
  font-size: 12px;
  color: var(--text-secondary);
}

.gpu-tile-quant {
  font-size: 11px;
  color: var(--text-muted);
}

.gpu-tile-note {
  font-size: 11.5px;
  color: var(--text-muted);
  margin-top: auto;
  padding-top: 3px;
  line-height: 1.45;
}

.schedule-note {
  font-size: 12px;
  color: var(--text-muted);
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-subtle);
  border: 1px solid var(--border-hairline);
  line-height: 1.55;
}
</style>
