import { computed, reactive, ref } from 'vue'
import {
  api,
  getSavedAdminToken,
  setSavedAdminToken,
  type ApiKeyRecord,
  type ColabAccount,
  type DeployConfig,
  type LogEntry,
  type ModelInstance,
  type PanelSnapshot,
} from './api'
import { t } from './i18n'

const THEME_KEY = 'colab_llm_theme_mode'

const prefersDark =
  typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: dark)').matches

export const isDark = ref<boolean>(
  localStorage.getItem(THEME_KEY) ? localStorage.getItem(THEME_KEY) === 'dark' : prefersDark
)

export function toggleTheme() {
  isDark.value = !isDark.value
  localStorage.setItem(THEME_KEY, isDark.value ? 'dark' : 'light')
  document.documentElement.style.colorScheme = isDark.value ? 'dark' : 'light'
}

export const loading = ref(true)
export const busy = ref(false)
export const needsAdminToken = ref(false)
export const snapshot = ref<PanelSnapshot | null>(null)
export const logs = ref<LogEntry[]>([])
export const oauthUrl = ref('')
export const selectedInstanceId = ref<string>('')

export const form = reactive<DeployConfig>({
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

let eventSource: EventSource | null = null
let pollTimer: number | null = null

export const state = computed(() => snapshot.value?.state)
export const accounts = computed<ColabAccount[]>(() => snapshot.value?.accounts || [])
export const defaultAccountId = computed<string>(() => snapshot.value?.default_account_id || accounts.value[0]?.id || 'default')
export const authenticatedAccounts = computed<ColabAccount[]>(() =>
  accounts.value.filter((a) => a.runtime.authenticated)
)
export function getAccountById(accountId?: string | null): ColabAccount | undefined {
  if (!accountId) return accounts.value.find((a) => a.id === defaultAccountId.value) || accounts.value[0]
  return accounts.value.find((a) => a.id === accountId) || accounts.value[0]
}
export const instances = computed<ModelInstance[]>(() => snapshot.value?.instances || [])
export const runningInstances = computed<ModelInstance[]>(() =>
  instances.value.filter((i) => i.runtime.service_accepting_traffic)
)
export const apiKeys = computed<ApiKeyRecord[]>(() => snapshot.value?.api_keys || [])
export const requireApiKey = computed<boolean>(() => Boolean(snapshot.value?.require_api_key))
export const selectedInstance = computed<ModelInstance | null>(
  () => instances.value.find((i) => i.id === selectedInstanceId.value) || instances.value[0] || null
)

export const gpuPresets = computed(() => snapshot.value?.presets.gpus || {})
export const quantOptions = computed(() => snapshot.value?.presets.quants || [])
export const modelPresets = computed(() => snapshot.value?.presets.models || [])
export const ctxPresets = computed(() => snapshot.value?.presets.ctx_sizes || [])

export const apiBaseUrl = computed(() => {
  const apiPort = snapshot.value?.ports.api_port || 18092
  return `${window.location.protocol}//${window.location.hostname}:${apiPort}/v1`
})

export function phaseMetaFor(
  phase?: string
): { label: string; type: 'success' | 'info' | 'warning' | 'error' | 'default' } {
  const p = phase || 'idle'
  const typeMap: Record<string, 'success' | 'info' | 'warning' | 'error' | 'default'> = {
    idle: 'default',
    deploying: 'info',
    starting: 'info',
    running: 'success',
    paused: 'warning',
    stopping: 'warning',
    stopped: 'default',
    error: 'error',
  }
  return {
    label: t(`phase.${p}`),
    type: typeMap[p] || 'default',
  }
}

export const phaseMeta = computed(() => phaseMetaFor(state.value?.phase))

export function isInstanceBusy(inst?: ModelInstance | null): boolean {
  return ['deploying', 'starting', 'stopping'].includes(inst?.runtime.phase || '')
}

export const isBusyPhase = computed(() =>
  ['deploying', 'starting', 'stopping'].includes(state.value?.phase || '')
)

export function applySnapshot(snap: PanelSnapshot, syncConfig = false) {
  snapshot.value = snap
  if (!selectedInstanceId.value || !snap.instances.some((i) => i.id === selectedInstanceId.value)) {
    selectedInstanceId.value = snap.default_instance_id || snap.instances[0]?.id || ''
  }
  if (syncConfig) {
    const target = snap.instances.find((i) => i.id === selectedInstanceId.value) || snap.instances[0]
    if (target) {
      Object.assign(form, target.config)
    } else if (snap.config) {
      Object.assign(form, snap.config)
    }
  }
  if (snap.state.oauth_pending && snap.state.oauth_url) {
    oauthUrl.value = snap.state.oauth_url
  }
}

export async function fetchStatus(refresh = false, syncConfig = false): Promise<void> {
  try {
    const snap = await api.status(refresh)
    needsAdminToken.value = false
    applySnapshot(snap, syncConfig)
  } catch (err: any) {
    if (err.status === 401) {
      needsAdminToken.value = true
    } else {
      throw err
    }
  }
}

export function connectLogStream() {
  if (eventSource) {
    eventSource.close()
    eventSource = null
  }
  logs.value = []
  const es = new EventSource(api.logStreamUrl())
  es.onmessage = (ev) => {
    try {
      const entry = JSON.parse(ev.data) as LogEntry
      logs.value.push(entry)
      if (logs.value.length > 1000) {
        logs.value.splice(0, logs.value.length - 1000)
      }
    } catch {
      // ignore
    }
  }
  eventSource = es
}

export async function initStore() {
  document.documentElement.style.colorScheme = isDark.value ? 'dark' : 'light'
  try {
    const mode = await api.authMode()
    if (mode.admin_token_required && !getSavedAdminToken()) {
      needsAdminToken.value = true
    } else {
      await fetchStatus(false, true)
      if (!needsAdminToken.value) {
        connectLogStream()
      }
    }
  } finally {
    loading.value = false
  }
  if (!pollTimer) {
    pollTimer = window.setInterval(() => {
      if (!needsAdminToken.value) {
        fetchStatus(false, false).catch(() => {})
      }
    }, 5000)
  }
}

export async function unlockWithToken(token: string) {
  setSavedAdminToken(token.trim())
  await fetchStatus(true, true)
  if (!needsAdminToken.value) {
    connectLogStream()
  }
}
