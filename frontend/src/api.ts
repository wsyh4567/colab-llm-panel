export interface GpuPreset {
  label: string
  vram_gb: number
  est_cu_hr: number
  recommended_quant: string
  recommended_ctx: number
  recommended_ncmoe: number
  recommended_ngram_gpu: boolean
  note: string
}

export interface GpuAvailability {
  available: boolean
  reason: string
}

export interface QuantOption {
  id: string
  label: string
  size: string
}

export interface ModelPreset {
  repo: string
  label: string
  group: string
  min_gpu: string
  tag: string
}

export interface CtxPreset {
  value: string
  label: string
}

export interface SessionDetail {
  account_id?: string
  account_name?: string
  name: string
  endpoint: string
  hardware: string
  shape: string
  variant: string
  orphaned?: boolean
}

export interface ScheduleStatus {
  enabled: boolean
  in_window: boolean
  window_key: string
  local_time: string
  local_weekday: number
  timezone: string
  start: string
  end: string
  auto_start: boolean
}

export interface AccountRuntime {
  authenticated: boolean
  oauth_pending: boolean
  oauth_url: string
  cu_balance: number | null
  cu_rate: number | null
  active_assignments: number
  sessions: string[]
  sessions_detail: SessionDetail[]
  gpu_availability: Record<string, GpuAvailability>
  gpu_checked_at: string
  last_error: string
  updated_at: string
}

export interface ColabAccount {
  id: string
  name: string
  email: string
  note: string
  home_dir: string
  created_at: string
  is_default: boolean
  instance_count: number
  runtime: AccountRuntime
}

export interface DeployConfig {
  account_id: string
  session: string
  gpu: string
  hf_repo: string
  quant: string
  ctx_size: string
  n_cpu_moe: string
  ngram_on_gpu: string
  thinking: string
  enable_vision: boolean
  enable_mtp: boolean
  api_key: string
  hf_token: string
  idle_stop_minutes: number
  schedule_enabled: boolean
  schedule_start: string
  schedule_end: string
  schedule_days: number[]
  schedule_timezone: string
  schedule_auto_start: boolean
}

export interface InstanceRuntime {
  phase: string
  active_gpu: string
  service_accepting_traffic: boolean
  tunnel_connected: boolean
  remote_healthy: boolean
  last_error: string
  deploy_summary: Record<string, any>
  total_api_requests: number
  last_api_activity_ts: number
  updated_at: string
}

export interface ModelInstance {
  id: string
  name: string
  model_alias: string
  account_id?: string
  account_name?: string
  tunnel_port: number
  created_at: string
  config: DeployConfig
  runtime: InstanceRuntime
  idle_remaining_seconds: number | null
  schedule_status?: ScheduleStatus
}

export interface ApiKeyRecord {
  id: string
  name: string
  key: string
  enabled: boolean
  allowed_models: string[]
  note: string
  created_at: string
  last_used_at: string
  request_count: number
}

export interface ApiKeyListResponse {
  require_api_key: boolean
  keys: ApiKeyRecord[]
  key?: ApiKeyRecord
}

export interface RuntimeState {
  authenticated: boolean
  oauth_pending: boolean
  oauth_url: string
  cu_balance: number | null
  cu_rate: number | null
  active_assignments: number
  sessions: string[]
  sessions_detail: SessionDetail[]
  active_gpu: string
  gpu_availability: Record<string, GpuAvailability>
  gpu_checked_at: string
  phase: string
  service_accepting_traffic: boolean
  tunnel_connected: boolean
  remote_healthy: boolean
  last_error: string
  deploy_summary: Record<string, any>
  total_api_requests: number
  last_api_activity_ts: number
  updated_at: string
}

export interface PanelSnapshot {
  state: RuntimeState
  config: DeployConfig
  default_account_id: string
  accounts: ColabAccount[]
  default_instance_id: string
  instances: ModelInstance[]
  require_api_key: boolean
  api_keys: ApiKeyRecord[]
  idle_remaining_seconds: number | null
  presets: {
    gpus: Record<string, GpuPreset>
    quants: QuantOption[]
    models: ModelPreset[]
    ctx_sizes: CtxPreset[]
  }
  ports: {
    admin_port: number
    api_port: number
  }
}

export interface RemoteTelemetry {
  instance_id?: string
  instance_name?: string
  session: string
  gpu: {
    name?: string
    vram_used_mb?: number
    vram_total_mb?: number
    util_pct?: number
    temp_c?: number
  }
  disk: string
  cached_models: string[]
  llama_log_tail: string
  fetched_at: string
}

export interface HfInspectResult {
  repo: string
  count: number
  files: Array<{ path: string; size_gb: number }>
}

export interface LogEntry {
  ts: string
  level: string
  msg: string
  instance_id?: string
}

export interface AnalyticsTrendPoint {
  label: string
  requests: number
  errors: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  avg_duration_ms: number
}

export interface ModelDistItem {
  model: string
  requests: number
  errors: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  avg_duration_ms: number
  success_rate: number
}

export interface KeyDistItem {
  key_name: string
  requests: number
  errors: number
  total_tokens: number
}

export interface RecentRequestItem {
  ts: string
  model: string
  api_key_name: string
  path: string
  status_code: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  duration_ms: number
  tps: number
  stream: boolean
  source: string
  error: string
}

export interface DashboardAnalytics {
  range: string
  granularity: string
  summary: {
    today_requests: number
    today_errors: number
    today_success_rate: number
    total_requests: number
    total_errors: number
    range_requests: number
    range_errors: number
    range_success_rate: number
    today_tokens: number
    today_prompt_tokens: number
    today_completion_tokens: number
    total_tokens: number
    total_prompt_tokens: number
    total_completion_tokens: number
    rpm: number
    tpm: number
    avg_duration_ms: number
    p95_duration_ms: number
    status_breakdown: { '2xx': number; '4xx': number; '5xx': number }
  }
  trend: AnalyticsTrendPoint[]
  model_distribution: ModelDistItem[]
  key_distribution: KeyDistItem[]
  recent_requests: RecentRequestItem[]
}

export interface UsageLogItem {
  id: string
  ts: string
  ts_short: string
  ts_epoch: number
  protocol: 'openai' | 'anthropic' | 'gemini' | 'chat' | string
  model: string
  instance_id: string
  api_key_name: string
  path: string
  status_code: number
  duration_ms: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  tps: number
  stream: boolean
  source: string
  error: string
}

export interface UsageRankingItem {
  name: string
  requests: number
  errors: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  avg_duration_ms: number
  token_share: number
}

export interface UsageLogsSummary {
  total_requests: number
  success_requests: number
  error_requests: number
  err_4xx: number
  err_5xx: number
  success_rate: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  avg_duration_ms: number
  avg_tps: number
}

export interface UsageLogsResponse {
  total: number
  page: number
  page_size: number
  summary: UsageLogsSummary
  items: UsageLogItem[]
  rankings: {
    by_key: UsageRankingItem[]
    by_model: UsageRankingItem[]
  }
  filter_options: {
    models: string[]
    api_keys: string[]
  }
}

export interface UsageQueryParams {
  range?: string
  model?: string
  api_key?: string
  protocol?: string
  status?: string
  stream?: string
  q?: string
  page?: number
  page_size?: number
  tz?: string
}

const TOKEN_STORAGE_KEY = 'colab_llm_admin_token'

export function getSavedAdminToken(): string {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
}

export function setSavedAdminToken(token: string): void {
  if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token)
  else localStorage.removeItem(TOKEN_STORAGE_KEY)
}

export function buildAuthHeaders(extra: Record<string, string> = {}): Headers {
  const headers = new Headers(extra)
  const token = getSavedAdminToken()
  if (token) {
    headers.set('X-Admin-Token', token)
  }
  return headers
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = buildAuthHeaders()
  if (init.headers) {
    new Headers(init.headers).forEach((v, k) => headers.set(k, v))
  }
  if (!headers.has('Content-Type') && init.body) {
    headers.set('Content-Type', 'application/json')
  }

  const res = await fetch(path, { ...init, headers })
  const text = await res.text()
  let data: any = {}
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = { detail: text }
  }
  if (!res.ok) {
    const err = new Error(data.detail || `HTTP ${res.status}`) as Error & { status?: number }
    err.status = res.status
    throw err
  }
  return data as T
}

export const api = {
  authMode: () => request<{ admin_token_required: boolean }>('/api/admin/auth-mode'),
  status: (refresh = false) => request<PanelSnapshot>(`/api/admin/status?refresh=${refresh}`),
  dashboardAnalytics: (range = '24h', granularity = 'auto') =>
    request<DashboardAnalytics>(
      `/api/admin/dashboard/analytics?range=${encodeURIComponent(range)}&granularity=${encodeURIComponent(granularity)}`
    ),
  usageLogs: (params: UsageQueryParams = {}) => {
    const sp = new URLSearchParams()
    if (params.range) sp.set('range', params.range)
    if (params.model) sp.set('model', params.model)
    if (params.api_key) sp.set('api_key', params.api_key)
    if (params.protocol) sp.set('protocol', params.protocol)
    if (params.status) sp.set('status', params.status)
    if (params.stream) sp.set('stream', params.stream)
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    if (params.tz) sp.set('tz', params.tz)
    return request<UsageLogsResponse>(`/api/admin/usage/logs?${sp.toString()}`)
  },
  exportUsageCsv: async (params: UsageQueryParams = {}): Promise<Blob> => {
    const sp = new URLSearchParams()
    if (params.range) sp.set('range', params.range)
    if (params.model) sp.set('model', params.model)
    if (params.api_key) sp.set('api_key', params.api_key)
    if (params.protocol) sp.set('protocol', params.protocol)
    if (params.status) sp.set('status', params.status)
    if (params.stream) sp.set('stream', params.stream)
    if (params.q) sp.set('q', params.q)
    if (params.tz) sp.set('tz', params.tz)
    const res = await fetch(`/api/admin/usage/export?${sp.toString()}`, {
      headers: buildAuthHeaders(),
    })
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`)
    }
    return await res.blob()
  },
  clearUsageLogs: () =>
    request<{ cleared: number }>('/api/admin/usage/logs', { method: 'DELETE' }),
  checkGpus: (accountId?: string) =>
    request<PanelSnapshot>(
      accountId ? `/api/admin/accounts/${encodeURIComponent(accountId)}/gpus/check` : '/api/admin/gpus/check',
      { method: 'POST' }
    ),
  oauthStart: (accountId?: string) =>
    request<{ account_id?: string; oauth_url: string }>(
      accountId ? `/api/admin/accounts/${encodeURIComponent(accountId)}/oauth/start` : '/api/admin/colab/oauth/start',
      { method: 'POST' }
    ),
  oauthSubmit: (code: string, accountId?: string) =>
    request<PanelSnapshot>(
      accountId ? `/api/admin/accounts/${encodeURIComponent(accountId)}/oauth/submit` : '/api/admin/colab/oauth/submit',
      {
        method: 'POST',
        body: JSON.stringify({ code, account_id: accountId }),
      }
    ),
  logout: (accountId?: string) =>
    request<PanelSnapshot>(
      accountId ? `/api/admin/accounts/${encodeURIComponent(accountId)}/logout` : '/api/admin/colab/logout',
      { method: 'POST' }
    ),
  stopAllSessions: (accountId?: string) =>
    request<PanelSnapshot>(
      accountId ? `/api/admin/accounts/${encodeURIComponent(accountId)}/stop-all` : '/api/admin/sessions/stop-all',
      { method: 'POST' }
    ),
  stopAccountSession: (accountId: string, payload: { target?: string; endpoint?: string }) =>
    request<PanelSnapshot>(
      `/api/admin/accounts/${encodeURIComponent(accountId)}/sessions/stop`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  // Multi-account Colab management
  listAccounts: () => request<{ default_account_id: string; accounts: ColabAccount[] }>('/api/admin/accounts'),
  createAccount: (payload: { name: string; email?: string; note?: string }) =>
    request<{ account: ColabAccount; snapshot: PanelSnapshot }>('/api/admin/accounts', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateAccount: (
    accountId: string,
    payload: { name?: string; email?: string; note?: string; set_default?: boolean }
  ) =>
    request<{ account: ColabAccount; snapshot: PanelSnapshot }>(
      `/api/admin/accounts/${encodeURIComponent(accountId)}`,
      {
        method: 'PUT',
        body: JSON.stringify(payload),
      }
    ),
  deleteAccount: (accountId: string) =>
    request<PanelSnapshot>(`/api/admin/accounts/${encodeURIComponent(accountId)}`, {
      method: 'DELETE',
    }),
  refreshAccount: (accountId: string) =>
    request<PanelSnapshot>(`/api/admin/accounts/${encodeURIComponent(accountId)}/refresh`, {
      method: 'POST',
    }),
  inspectHfRepo: (repo: string) =>
    request<HfInspectResult>(`/api/admin/hf/inspect?repo=${encodeURIComponent(repo)}`),

  // Multi-model instances
  createInstance: (payload: {
    name?: string
    model_alias?: string
    config?: Partial<DeployConfig>
    auto_deploy?: boolean
  }) =>
    request<{ instance: ModelInstance; snapshot: PanelSnapshot }>('/api/admin/instances', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateInstance: (
    instanceId: string,
    payload: { name?: string; model_alias?: string; config?: Partial<DeployConfig> }
  ) =>
    request<{ instance: ModelInstance; snapshot: PanelSnapshot }>(
      `/api/admin/instances/${encodeURIComponent(instanceId)}`,
      {
        method: 'PUT',
        body: JSON.stringify(payload),
      }
    ),
  deleteInstance: (instanceId: string) =>
    request<PanelSnapshot>(`/api/admin/instances/${encodeURIComponent(instanceId)}`, {
      method: 'DELETE',
    }),
  deployInstance: (
    instanceId: string,
    payload: { name?: string; model_alias?: string; config?: Partial<DeployConfig>; recreate_vm?: boolean }
  ) =>
    request<{ started: boolean; phase: string; instance_id: string }>(
      `/api/admin/instances/${encodeURIComponent(instanceId)}/deploy`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  startInstance: (instanceId: string) =>
    request<{ started: boolean; phase: string; instance_id: string }>(
      `/api/admin/instances/${encodeURIComponent(instanceId)}/start`,
      { method: 'POST' }
    ),
  pauseInstance: (instanceId: string, stop_remote_server = false) =>
    request<PanelSnapshot>(`/api/admin/instances/${encodeURIComponent(instanceId)}/pause`, {
      method: 'POST',
      body: JSON.stringify({ stop_remote_server }),
    }),
  stopInstance: (instanceId: string) =>
    request<PanelSnapshot>(`/api/admin/instances/${encodeURIComponent(instanceId)}/stop`, {
      method: 'POST',
    }),
  reconnectInstanceTunnel: (instanceId: string) =>
    request<PanelSnapshot>(`/api/admin/instances/${encodeURIComponent(instanceId)}/tunnel/reconnect`, {
      method: 'POST',
    }),
  instanceTelemetry: (instanceId: string) =>
    request<RemoteTelemetry>(`/api/admin/instances/${encodeURIComponent(instanceId)}/telemetry`),

  // Multi-API-Key CRUD
  apiKeys: () => request<ApiKeyListResponse>('/api/admin/api-keys'),
  createApiKey: (payload: {
    name: string
    key?: string
    enabled?: boolean
    allowed_models?: string[]
    note?: string
  }) =>
    request<ApiKeyListResponse>('/api/admin/api-keys', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateApiKey: (
    keyId: string,
    payload: {
      name?: string
      key?: string
      regenerate?: boolean
      enabled?: boolean
      allowed_models?: string[]
      note?: string
    }
  ) =>
    request<ApiKeyListResponse>(`/api/admin/api-keys/${encodeURIComponent(keyId)}`, {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  deleteApiKey: (keyId: string) =>
    request<ApiKeyListResponse>(`/api/admin/api-keys/${encodeURIComponent(keyId)}`, {
      method: 'DELETE',
    }),
  setRequireApiKey: (require_api_key: boolean) =>
    request<ApiKeyListResponse>('/api/admin/api-keys/settings', {
      method: 'POST',
      body: JSON.stringify({ require_api_key }),
    }),

  logStreamUrl: () => {
    const token = getSavedAdminToken()
    return token
      ? `/api/admin/logs/stream?token=${encodeURIComponent(token)}`
      : '/api/admin/logs/stream'
  },
}
