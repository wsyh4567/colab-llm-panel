import { ref } from 'vue'

export type Locale = 'zh' | 'en'

const LOCALE_STORAGE_KEY = 'colab_llm_locale'

function detectInitialLocale(): Locale {
  if (typeof window === 'undefined') return 'zh'
  const saved = localStorage.getItem(LOCALE_STORAGE_KEY)
  if (saved === 'zh' || saved === 'en') return saved
  return navigator.language.toLowerCase().startsWith('zh') ? 'zh' : 'en'
}

export const locale = ref<Locale>(detectInitialLocale())

export function setLocale(next: Locale) {
  locale.value = next
  if (typeof window !== 'undefined') {
    localStorage.setItem(LOCALE_STORAGE_KEY, next)
  }
}

export function toggleLocale() {
  setLocale(locale.value === 'zh' ? 'en' : 'zh')
}

const MESSAGES: Record<Locale, Record<string, string>> = {
  zh: {
    // Nav & Layout
    'nav.overview': '控制台总览',
    'nav.deploy': '多模型部署管理',
    'nav.keys': 'API Key 鉴权',
    'nav.logs': '实时日志终端',
    'nav.chat': '独立对话工作台',
    'layout.subtitle': '无头 Colab 多模型控制台',
    'layout.openChat': '新标签页打开独立对话',
    'layout.adminPort': '管理',
    'layout.apiPort': 'API',
    'layout.activeModels': '运行中模型: {running}/{total}',
    'layout.noRunningGpu': '无运行中 GPU',
    'layout.balance': '余额 {bal} CU · {rate}/hr',
    'layout.refresh': '刷新状态',
    'layout.refreshed': '状态已刷新',
    'layout.refreshFail': '刷新失败',
    'layout.themeToggle': '切换深浅色主题',
    'layout.langToggle': '切换中英文 (Switch Language)',
    'layout.lockTitle': 'Colab LLM Panel 管理台鉴权',
    'layout.lockDesc': '当前容器启用了 ADMIN_TOKEN 保护，请输入管理令牌解锁控制台。',
    'layout.lockPlaceholder': '输入 ADMIN_TOKEN',
    'layout.lockSubmit': '解锁管理台',
    'layout.unlocked': '管理台已解锁',
    'layout.invalidToken': 'Admin Token 无效',

    // Phases
    'phase.idle': '未启动',
    'phase.deploying': '部署中',
    'phase.starting': '启动中',
    'phase.running': '运行中',
    'phase.paused': '已暂停',
    'phase.stopping': '释放中',
    'phase.stopped': '已释放 (0 扣费)',
    'phase.error': '异常',

    // Common
    'common.copy': '复制',
    'common.copied': '已复制 {label}',
    'common.cancel': '取消',
    'common.confirm': '确认',
    'common.save': '保存',
    'common.delete': '删除',
    'common.edit': '编辑',
    'common.create': '创建',
    'common.enabled': '已启用',
    'common.disabled': '已禁用',
    'common.allModels': '全部模型',
    'common.none': '无',

    // Overview
    'overview.kpiModels': '已部署模型实例',
    'overview.kpiModelsSub': '运行中 {running} 台 · 总实例 {total} 台',
    'overview.kpiBalance': 'Compute Units 余额',
    'overview.kpiAssignments': '活跃计费节点：{n} 台',
    'overview.kpiRate': '当前实时费率',
    'overview.kpiEstDays': '按每天 8h 预计可用：{days}',
    'overview.kpiGateway': 'OpenAI 统一网关',
    'overview.gatewayReady': '对外就绪 ({n} 模型)',
    'overview.gatewayIdle': '未就绪 / 已暂停',
    'overview.kpiAuthOn': '鉴权已开启 ({n} Key)',
    'overview.kpiAuthOff': '未开启鉴权',
    'overview.kpiRequests': '累计请求：{n}',
    'overview.modelsTitle': '多模型实例展示与控制',
    'overview.newModel': '新增并部署模型',
    'overview.manageKeys': 'API Key 鉴权',
    'overview.snippets': '接入代码',
    'overview.emptyModels': '暂无模型实例，点击右上角「新增并部署模型」创建第一个模型',
    'overview.btnStart': '启动 / 恢复',
    'overview.btnPause': '暂停转发',
    'overview.btnPauseVram': '清显存暂停',
    'overview.btnReconnect': '重连隧道',
    'overview.btnStop': '释放 GPU',
    'overview.btnChat': '对话',
    'overview.btnConfig': '配置',
    'overview.btnDeploy': '部署',
    'overview.accountTitle': 'Colab 账号与云端会话',
    'overview.stopAll': '清空全部会话 (stop --all)',
    'overview.logout': '退出登录',
    'overview.oauthLogin': 'Google OAuth2 登录',
    'overview.oauthTitle': '完成 Google 授权',
    'overview.oauthPlaceholder': '粘贴 4/0A... Authorization Code',
    'overview.oauthSubmit': '提交',
    'overview.noSessions': '当前没有活跃的 Colab GPU 会话（计费 0.00 CU/hr）',
    'overview.lastError': '最近一次操作异常',
    'overview.snippetModalTitle': '多模型 OpenAI API 接入示例',

    // Deploy
    'deploy.instancesBar': '模型实例列表（支持只要计算单元足够同时运行多个模型）',
    'deploy.addInstance': '新增模型实例',
    'deploy.deleteInstance': '删除此实例',
    'deploy.gpuSection': '1. 选择 Colab GPU 规格',
    'deploy.availableCount': '可用 {ok} / {total}',
    'deploy.checkGpus': '自动检测可用 GPU',
    'deploy.saveOnly': '仅保存配置',
    'deploy.deployReuse': '部署此模型 (复用会话)',
    'deploy.deployRecreate': '切换 GPU 重建并部署',
    'deploy.modelSection': '2. 模型仓库与实例参数配置',
    'deploy.instanceName': '模型展示名称',
    'deploy.modelAlias': '对外 OpenAI Model ID（请求中的 model 字段）',
    'deploy.sessionName': 'Colab 会话名（每个并发模型必须独立）',
    'deploy.hfRepo': 'Hugging Face 模型仓库（支持下拉选预置，也可直接键入 owner/repo 回车）',
    'deploy.inspectRepo': '探测仓库 GGUF',
    'deploy.quant': '量化档位（自动按仓库实际 GGUF 智能回退匹配）',
    'deploy.ctxSize': '上下文窗口（支持预设或自由输入数值）',
    'deploy.nCpuMoe': 'CPU MoE 卸载层数 (auto / 0 / 2 / 14)',
    'deploy.ngram': 'n-gram 词表显存策略（仅 Qwen4 生效）',
    'deploy.thinking': '深度思考模式 (--reasoning)',
    'deploy.idleStop': '空闲自动释放 GPU（分钟，0 = 关闭）',
    'deploy.hfToken': 'Hugging Face Token（可选，私有/门控仓库用）',
    'deploy.enableMtp': '启用 MTP 投机解码加速（Qwen4 自动生效）',
    'deploy.enableVision': '加载视觉多模态投影 (mmproj)',
    'deploy.gpuRunning': '当前运行',
    'deploy.gpuUnavailable': '不可用',
    'deploy.gpuAvailable': '可用',
    'deploy.mismatchTitle': '检测到目标显卡与当前云端显卡不一致',

    // API Keys
    'keys.title': 'API Key 鉴权与密钥管理',
    'keys.authSwitch': '强制 OpenAI API 鉴权',
    'keys.authOnDesc': '已开启鉴权：调用 /v1/* 必须携带有效且启用的 Bearer Token 或 X-API-Key。',
    'keys.authOffDesc': '未开启鉴权：局域网/公网客户端无需密钥即可直接访问 /v1/*（建议生产环境开启）。',
    'keys.createBtn': '创建 API Key',
    'keys.totalKeys': '密钥总数',
    'keys.activeKeys': '已启用密钥',
    'keys.totalCalls': '鉴权累计调用',
    'keys.colName': '名称 / 备注',
    'keys.colKey': 'API Key 密钥',
    'keys.colModels': '允许访问的模型',
    'keys.colStatus': '状态',
    'keys.colUsage': '调用次数 / 最近使用',
    'keys.colActions': '操作',
    'keys.modalCreate': '创建新的 API Key',
    'keys.modalEdit': '编辑 API Key',
    'keys.fieldName': '密钥名称',
    'keys.fieldNamePh': '例如：Cherry Studio / 团队客户端 / 测试专用',
    'keys.fieldKey': '自定义密钥（留空自动生成 sk-colab-...）',
    'keys.fieldModels': '允许访问的模型（留空 = 允许全部已部署模型）',
    'keys.fieldNote': '备注（可选）',
    'keys.fieldEnabled': '立即启用此密钥',
    'keys.regenerate': '重置随机 Key',
    'keys.snippetTitle': '鉴权调用示例生成器',
    'keys.selectKey': '选择 API Key',
    'keys.selectModel': '选择目标模型',
    'keys.empty': '尚未创建任何 API Key，点击右上角「创建 API Key」新建',

    // Logs
    'logs.tabStream': '容器与部署实时日志 (SSE)',
    'logs.tabTelemetry': '远端 GPU 显存与 llama-server.log',
    'logs.streamTitle': 'SSE 实时日志流',
    'logs.allInstances': '全部模型实例',
    'logs.keywordPh': '过滤关键字...',
    'logs.levelAll': '全部级别',
    'logs.autoScroll': '自动滚动',
    'logs.clear': '清屏',
    'logs.empty': '暂无匹配的实时日志...',
    'logs.telemetryTitle': 'Colab VM 实时硬件遥测 (nvidia-smi)',
    'logs.fetchTelemetry': '拉取最新遥测与日志',
    'logs.selectInstance': '选择模型实例',
    'logs.telemetryEmpty': '选择活跃模型实例后，点击「拉取最新遥测与日志」查看远端显存、温度、缓存与 llama-server.log',

    // Chat
    'chat.newSession': '新建对话',
    'chat.backAdmin': '返回管理控制台',
    'chat.openStandalone': '独立全屏标签页打开',
    'chat.title': '对话助手工作台',
    'chat.modelSelectPh': '选择运行中的模型',
    'chat.noRunningModel': '暂无运行中模型',
    'chat.params': '对话参数',
    'chat.clearCurrent': '清空当前',
    'chat.emptyDesc': '选择上方已部署的模型即可开始多轮流式对话（支持 Markdown / 代码高亮 / 思考链折叠）',
    'chat.thinkProcess': '深度思考过程',
    'chat.retry': '重试',
    'chat.inputPh': '输入消息...（Enter 发送，Shift + Enter 换行）',
    'chat.stop': '停止生成',
    'chat.send': '发送',
    'chat.drawerTitle': '对话参数设置',
    'chat.maxTokens': '单次最大生成 Token 数 (max_tokens)',
    'chat.temperature': '采样温度 (temperature)',
    'chat.systemPrompt': 'System Prompt（系统提示词）',
  },
  en: {
    'nav.overview': 'Overview',
    'nav.deploy': 'Multi-Model Deploy',
    'nav.keys': 'API Keys & Auth',
    'nav.logs': 'Live Logs',
    'nav.chat': 'Chat Workbench',
    'layout.subtitle': 'Headless Multi-Model GPU Plane',
    'layout.openChat': 'Open Standalone Chat',
    'layout.adminPort': 'Admin',
    'layout.apiPort': 'API',
    'layout.activeModels': 'Running: {running}/{total}',
    'layout.noRunningGpu': 'No Active GPU',
    'layout.balance': 'Balance {bal} CU · {rate}/hr',
    'layout.refresh': 'Refresh Status',
    'layout.refreshed': 'Status refreshed',
    'layout.refreshFail': 'Refresh failed',
    'layout.themeToggle': 'Toggle Dark/Light Theme',
    'layout.langToggle': 'Switch Language (中/EN)',
    'layout.lockTitle': 'Colab LLM Panel Authentication',
    'layout.lockDesc': 'ADMIN_TOKEN protection is enabled. Enter your admin token to unlock.',
    'layout.lockPlaceholder': 'Enter ADMIN_TOKEN',
    'layout.lockSubmit': 'Unlock Console',
    'layout.unlocked': 'Console unlocked',
    'layout.invalidToken': 'Invalid Admin Token',

    'phase.idle': 'Idle',
    'phase.deploying': 'Deploying',
    'phase.starting': 'Starting',
    'phase.running': 'Running',
    'phase.paused': 'Paused',
    'phase.stopping': 'Stopping',
    'phase.stopped': 'Stopped (0 CU)',
    'phase.error': 'Error',

    'common.copy': 'Copy',
    'common.copied': 'Copied {label}',
    'common.cancel': 'Cancel',
    'common.confirm': 'Confirm',
    'common.save': 'Save',
    'common.delete': 'Delete',
    'common.edit': 'Edit',
    'common.create': 'Create',
    'common.enabled': 'Enabled',
    'common.disabled': 'Disabled',
    'common.allModels': 'All Models',
    'common.none': 'None',

    'overview.kpiModels': 'Model Instances',
    'overview.kpiModelsSub': '{running} running · {total} configured',
    'overview.kpiBalance': 'Compute Units Balance',
    'overview.kpiAssignments': 'Active GPU VMs: {n}',
    'overview.kpiRate': 'Live Burn Rate',
    'overview.kpiEstDays': 'Est. at 8h/day: {days}',
    'overview.kpiGateway': 'OpenAI API Gateway',
    'overview.gatewayReady': 'Online ({n} models)',
    'overview.gatewayIdle': 'Offline / Paused',
    'overview.kpiAuthOn': 'Auth ON ({n} keys)',
    'overview.kpiAuthOff': 'Auth OFF',
    'overview.kpiRequests': 'Requests: {n}',
    'overview.modelsTitle': 'Deployed & Configured Model Instances',
    'overview.newModel': 'New Model Instance',
    'overview.manageKeys': 'API Keys',
    'overview.snippets': 'Code Snippets',
    'overview.emptyModels': 'No model instances yet. Click "New Model Instance" to create one.',
    'overview.btnStart': 'Start / Resume',
    'overview.btnPause': 'Pause (503)',
    'overview.btnPauseVram': 'Pause & Free VRAM',
    'overview.btnReconnect': 'Reconnect Tunnel',
    'overview.btnStop': 'Release GPU',
    'overview.btnChat': 'Chat',
    'overview.btnConfig': 'Configure',
    'overview.btnDeploy': 'Deploy',
    'overview.accountTitle': 'Colab Account & Active Cloud Sessions',
    'overview.stopAll': 'Stop All Sessions (stop --all)',
    'overview.logout': 'Logout',
    'overview.oauthLogin': 'Google OAuth2 Login',
    'overview.oauthTitle': 'Complete Google Authorization',
    'overview.oauthPlaceholder': 'Paste 4/0A... Authorization Code',
    'overview.oauthSubmit': 'Submit',
    'overview.noSessions': 'No active Colab GPU sessions (0.00 CU/hr)',
    'overview.lastError': 'Latest Operation Error',
    'overview.snippetModalTitle': 'Multi-Model OpenAI API Integration Snippets',

    'deploy.instancesBar': 'Model Instances (run multiple GPUs concurrently as long as Compute Units allow)',
    'deploy.addInstance': 'Add Model Instance',
    'deploy.deleteInstance': 'Delete Instance',
    'deploy.gpuSection': '1. Choose Colab GPU Tier',
    'deploy.availableCount': '{ok} / {total} Eligible',
    'deploy.checkGpus': 'Detect Eligible GPUs',
    'deploy.saveOnly': 'Save Config',
    'deploy.deployReuse': 'Deploy (Reuse Session)',
    'deploy.deployRecreate': 'Switch GPU & Rebuild VM',
    'deploy.modelSection': '2. Model Repository & Instance Parameters',
    'deploy.instanceName': 'Display Name',
    'deploy.modelAlias': 'OpenAI Model ID (used in API "model" field)',
    'deploy.sessionName': 'Colab Session Name (unique per concurrent model)',
    'deploy.hfRepo': 'Hugging Face GGUF Repository (select preset or type custom owner/repo)',
    'deploy.inspectRepo': 'Inspect GGUF Files',
    'deploy.quant': 'Quantization Tier (auto-fallback if unavailable)',
    'deploy.ctxSize': 'Context Window (preset or custom number)',
    'deploy.nCpuMoe': 'CPU MoE Offload Layers (auto / 0 / 2 / 14)',
    'deploy.ngram': 'n-gram Table VRAM Policy (Qwen4)',
    'deploy.thinking': 'Reasoning Mode (--reasoning)',
    'deploy.idleStop': 'Idle Auto-Release GPU (minutes, 0 = off)',
    'deploy.hfToken': 'Hugging Face Token (optional, for gated repos)',
    'deploy.enableMtp': 'Enable MTP Speculative Decoding (Qwen4)',
    'deploy.enableVision': 'Load Multimodal Vision Projector (mmproj)',
    'deploy.gpuRunning': 'Active',
    'deploy.gpuUnavailable': 'Unavailable',
    'deploy.gpuAvailable': 'Eligible',
    'deploy.mismatchTitle': 'Target GPU differs from running Colab VM GPU',

    'keys.title': 'API Keys & Gateway Authentication',
    'keys.authSwitch': 'Require OpenAI API Key Auth',
    'keys.authOnDesc': 'Auth enabled: /v1/* requests must provide a valid, enabled Bearer Token or X-API-Key.',
    'keys.authOffDesc': 'Auth disabled: clients can call /v1/* without an API key (enable for LAN/public safety).',
    'keys.createBtn': 'Create API Key',
    'keys.totalKeys': 'Total Keys',
    'keys.activeKeys': 'Enabled Keys',
    'keys.totalCalls': 'Authenticated Calls',
    'keys.colName': 'Name / Note',
    'keys.colKey': 'API Key Secret',
    'keys.colModels': 'Allowed Models',
    'keys.colStatus': 'Status',
    'keys.colUsage': 'Calls / Last Used',
    'keys.colActions': 'Actions',
    'keys.modalCreate': 'Create New API Key',
    'keys.modalEdit': 'Edit API Key',
    'keys.fieldName': 'Key Name',
    'keys.fieldNamePh': 'e.g. Cherry Studio / Production / Testing',
    'keys.fieldKey': 'Custom Secret (leave blank to auto-generate sk-colab-...)',
    'keys.fieldModels': 'Allowed Models (leave empty for all models)',
    'keys.fieldNote': 'Note (optional)',
    'keys.fieldEnabled': 'Enable immediately',
    'keys.regenerate': 'Regenerate Secret',
    'keys.snippetTitle': 'Authenticated Request Snippet Builder',
    'keys.selectKey': 'Select API Key',
    'keys.selectModel': 'Select Target Model',
    'keys.empty': 'No API keys yet. Click "Create API Key" to add one.',

    'logs.tabStream': 'Live Control & Deploy Logs (SSE)',
    'logs.tabTelemetry': 'Remote GPU VRAM & llama-server.log',
    'logs.streamTitle': 'Live SSE Log Stream',
    'logs.allInstances': 'All Instances',
    'logs.keywordPh': 'Filter keyword...',
    'logs.levelAll': 'All Levels',
    'logs.autoScroll': 'Auto-scroll',
    'logs.clear': 'Clear',
    'logs.empty': 'No matching logs yet...',
    'logs.telemetryTitle': 'Colab VM Live Hardware Telemetry (nvidia-smi)',
    'logs.fetchTelemetry': 'Fetch Telemetry & Logs',
    'logs.selectInstance': 'Model Instance',
    'logs.telemetryEmpty': 'Select an active model instance and click "Fetch Telemetry & Logs".',

    'chat.newSession': 'New Chat',
    'chat.backAdmin': 'Back to Console',
    'chat.openStandalone': 'Open Standalone Tab',
    'chat.title': 'AI Chat Workbench',
    'chat.modelSelectPh': 'Select running model',
    'chat.noRunningModel': 'No running model',
    'chat.params': 'Parameters',
    'chat.clearCurrent': 'Clear Chat',
    'chat.emptyDesc': 'Select a running model above to start streaming multi-turn chat (Markdown / code highlight / <think> collapse)',
    'chat.thinkProcess': 'Reasoning Process',
    'chat.retry': 'Regenerate',
    'chat.inputPh': 'Type a message... (Enter to send, Shift+Enter for newline)',
    'chat.stop': 'Stop',
    'chat.send': 'Send',
    'chat.drawerTitle': 'Chat Parameters',
    'chat.maxTokens': 'Max Tokens per Reply (max_tokens)',
    'chat.temperature': 'Temperature',
    'chat.systemPrompt': 'System Prompt',
  },
}

export function t(key: string, vars?: Record<string, string | number>): string {
  const dict = MESSAGES[locale.value] || MESSAGES.zh
  let text = dict[key] ?? MESSAGES.zh[key] ?? key
  if (vars) {
    for (const [k, v] of Object.entries(vars)) {
      text = text.replace(new RegExp(`\\{${k}\\}`, 'g'), String(v))
    }
  }
  return text
}

// Ordered regex translation rules for Chinese log view (shell commands starting with `$ ` are preserved verbatim)
const LOG_ZH_RULES: Array<[RegExp, string | ((...args: string[]) => string)]> = [
  [
    /^Control Plane initialized \((\d+) model instance\(s\)\)\. Checking Colab CLI status\.\.\.$/,
    '控制平面已初始化（共 $1 个模型实例），正在检查 Colab CLI 状态...',
  ],
  [
    /^Control Plane initialized\. Checking Colab CLI status\.\.\.$/,
    '控制平面已初始化，正在检查 Colab CLI 状态...',
  ],
  [/^Initiating Colab OAuth2 authorization flow\.\.\.$/, '正在发起 Google Colab OAuth2 授权流程...'],
  [
    /^OAuth2 authorization URL generated\. Waiting for user code submission\.$/,
    '已生成 OAuth2 授权链接，等待提交授权码。',
  ],
  [/^Submitting OAuth2 authorization code to colab-cli\.\.\.$/, '正在向 colab-cli 提交 OAuth2 授权码...'],
  [/^Colab OAuth2 login succeeded!$/, 'Google Colab OAuth2 登录成功！'],
  [/^OAuth2 login failed:\s*(.+)$/, 'OAuth2 登录失败：$1'],
  [/^Logged out from Google Colab CLI\.$/, '已退出 Google Colab CLI 登录。'],
  [/^Generated SSH keypair:\s*(.+)$/, '已自动生成 SSH 密钥对：$1'],
  [
    /^GPU availability detected \(zero-cost\):\s*eligible=(.+)$/,
    '零扣费检测可用 GPU 完成：已解锁显卡 $1',
  ],
  [/^GPU eligibility check warning:\s*(.+)$/, '可用 GPU 检测提醒：$1'],
  [
    /^Provisioning Colab GPU runtime for '([^']+)':\s*session=([^,]+),\s*gpu=(.+)\.\.\.$/,
    '正在为模型「$1」申请 Colab GPU 运行时：会话=$2，显卡=$3...',
  ],
  [
    /^Provisioning Colab GPU runtime:\s*session=([^,]+),\s*gpu=(.+)\.\.\.$/,
    '正在申请 Colab GPU 运行时：会话=$1，显卡=$2...',
  ],
  [
    /^Recreating VM for '([^']+)':\s*stopping existing session '([^']+)'\.\.\.$/,
    '正在为「$1」重建 VM：先销毁已有会话「$2」...',
  ],
  [
    /^Reusing active Colab session '([^']+)'(?: for '([^']+)')?$/,
    (_, s, n) => (n ? `复用运行中的 Colab 会话「${s}」（模型：${n}）` : `复用运行中的 Colab 会话「${s}」`),
  ],
  [/^\[colab\] Creating session '([^']+)'\.\.\.$/, '[colab] 正在创建 Colab 会话「$1」...'],
  [/^\[colab\] Session READY\.$/, '[colab] Colab GPU 会话已就绪！'],
  [
    /^\[colab-cli\] Requesting Colab runtime allocation \((.+)\)\.\.\.$/,
    '[colab-cli] 正在向 Google Colab 请求分配算力（$1）...',
  ],
  [
    /^\[colab-cli\] Colab API returned HTTP (\d+)\s*(.*)$/,
    (_, code, reason) =>
      code === '503'
        ? `[colab-cli] Google Colab 接口返回 HTTP 503（算力池暂时缺货或服务繁忙）`
        : `[colab-cli] Google Colab 接口返回 HTTP ${code}${reason ? ' ' + reason : ''}`,
  ],
  [
    /^\[colab-cli\] Assignment request failed; retrying in (\d+)s$/,
    '[colab-cli] 算力分配请求失败，$1 秒后自动退避重试...',
  ],
  [
    /^\[colab\] Backend returned HTTP (\d+) while allocating ([^.]+)\..*$/,
    '[colab] Google 后端在分配 $2 时返回 HTTP $1（若为新号请先在浏览器打开 colab.research.google.com 同意条款；否则说明该显卡暂时无库存，请稍后重试或切换其他显卡）。',
  ],
  [
    /^\[colab\] Allocation refused \(precondition failed\)\..*$/,
    '[colab] 算力分配被拒绝（HTTP 412）：可能已达到账号并发会话上限，请先释放部分会话或更换显卡。',
  ],
  [
    /^\[colab-llm\] Hardware detected:\s*(.+)$/,
    '[colab-llm] 远端硬件检测完成：$1',
  ],
  [
    /^\[colab-llm\] Selected profile:\s*(.+)$/,
    '[colab-llm] 已匹配推理配置：$1',
  ],
  [
    /^\[colab-llm\] Installing build dependencies \((.+)\)\.\.\.$/,
    '[colab-llm] 正在安装编译依赖（$1）...',
  ],
  [/^\[colab-llm\] Cloning latest ggml-org\/llama\.cpp\.\.\.$/, '[colab-llm] 正在克隆最新 ggml-org/llama.cpp 源码...'],
  [
    /^\[colab-llm\] Configuring llama\.cpp with CUDA \((.+)\)\.\.\.$/,
    '[colab-llm] 正在配置 llama.cpp CUDA 编译参数（$1）...',
  ],
  [
    /^\[colab-llm\] Building llama-server with (\d+) parallel jobs\.\.\.$/,
    '[colab-llm] 正在以 $1 线程并行编译 llama-server（首次编译 CUDA 内核约需 8~12 分钟）...',
  ],
  [
    /^\[colab-llm\] Reusing existing llama-server binary:\s*(.+)$/,
    '[colab-llm] 复用已编译好的 llama-server：$1',
  ],
  [
    /^\[colab-llm\] Restoring cached prebuilt llama-server binary from (.+) \(skipping 10m CUDA compile\)\.\.\.$/,
    '[colab-llm] 正在从本地缓存恢复预编译 llama-server（跳过 10 分钟 CUDA 编译）...',
  ],
  [
    /^\[colab-llm\] Cached llama-server binary verified and ready:\s*(.+)$/,
    '[colab-llm] 缓存的预编译 llama-server 校验通过，已就绪：$1',
  ],
  [
    /^Found cached prebuilt llama-server for ([^ ]+) \(([^)]+)\)\. Uploading to skip CUDA compile\.\.\.$/,
    '发现 $1 预编译 llama-server 缓存（$2），正在上传到 Colab 以跳过源码编译...',
  ],
  [
    /^Caching compiled llama-server binary for ([^ ]+) into persistent \/data\/bin_cache for instant future deploys\.\.\.$/,
    '正在把已编译的 $1 版 llama-server 缓存到持久卷 /data/bin_cache，以后新建 VM 无需再编译...',
  ],
  [
    /^Saved prebuilt llama-server cache for ([^ ]+) \(([^)]+)\)\. Future .+ will skip compilation!$/,
    '已缓存 $1 预编译 llama-server（$2），以后再开 $1 实例将直接免编译秒启！',
  ],
  [/^\[colab-llm\] Downloading (.+)$/, '[colab-llm] 正在下载模型文件：$1'],
  [/^\[colab-llm\] Starting llama-server(.+)$/, '[colab-llm] 正在启动远端 llama-server$1'],
  [
    /^Starting internal SSH tunnel (\S+) -> Colab\(([^)]+)\):(\d+)$/,
    '正在建立内部 SSH 隧道 $1 -> Colab($2):$3',
  ],
  [
    /^Reconnecting internal SSH tunnel for '([^']+)' \(([^)]+)\)\.\.\.$/,
    '正在为「$1」重连内部 SSH 隧道（$2）...',
  ],
  [
    /^SSH tunnel reconnected for '([^']+)' and upstream \/health is OK\.$/,
    '「$1」的 SSH 隧道已重连，远端模型健康检查通过！',
  ],
  [
    /^SSH tunnel for '([^']+)' exited \(code ([^)]+)\)\. Reconnecting in (\d+)s\.\.\.$/,
    '「$1」的 SSH 隧道已断开（退出码 $2），$3 秒后自动重连...',
  ],
  [
    /^Model '([^']+)' \(model=([^)]+)\) is LIVE on OpenAI API Gateway!$/,
    '模型「$1」（对外 model=$2）已在 OpenAI API 网关上线就绪！',
  ],
  [/^Model deployment & OpenAI API Gateway are LIVE!$/, '模型部署完成，OpenAI API 网关已上线就绪！'],
  [
    /^Detected existing active Colab session '([^']+)'; attaching tunnel on (\S+)\.\.\.$/,
    '检测到活跃 Colab 会话「$1」，正在通过 $2 自动挂载隧道...',
  ],
  [
    /^Attached to live remote llama-server for '([^']+)' \(([^)]+)\)!$/,
    '已成功挂载远端运行中的模型「$1」（$2）！',
  ],
  [
    /^Colab session '([^']+)' is active \(([^)]+)\), but llama-server is not running yet\. Click Deploy\/Start to launch\.$/,
    '检测到 Colab 会话「$1」（$2）在线，但远端 llama-server 尚未启动，请点击「部署」直接启动（将复用已编译程序）。',
  ],
  [
    /^Service '([^']+)' resumed immediately \(remote llama-server already healthy\)\.$/,
    '模型「$1」已秒级恢复服务（远端 llama-server 运行正常）。',
  ],
  [
    /^Paused OpenAI traffic for '([^']+)' \(model=([^)]+)\)\.$/,
    '已暂停模型「$1」（model=$2）的对外 OpenAI API 转发（返回 503）。',
  ],
  [
    /^Stopping remote llama-server for '([^']+)' to release GPU VRAM\.\.\.$/,
    '正在停止「$1」远端 llama-server 以释放显存（保留 VM 与模型缓存）...',
  ],
  [
    /^Remote llama-server stopped for '([^']+)'; VM stays warm for fast resume\.$/,
    '「$1」远端 llama-server 已停止，VM 保持热机可快速恢复。',
  ],
  [
    /^Terminating Colab VM session '([^']+)' for '([^']+)'\.\.\.$/,
    '正在销毁「$2」对应的 Colab VM 会话「$1」以停止计费...',
  ],
  [/^Colab VM released for '([^']+)'\.$/, '已释放「$1」的 Colab GPU 实例，停止计费。'],
  [
    /^Emergency stop: terminating ALL active Colab sessions \(`colab stop --all`\)\.\.\.$/,
    '紧急清空：正在销毁账号下全部活跃 Colab 会话（colab stop --all）...',
  ],
  [/^All Colab sessions terminated\. Billing rate is now 0\.00 CU\/hr\.$/, '已清空全部 Colab 会话，当前计费费率已归零（0.00 CU/hr）。'],
  [/^Cancelling in-progress deployment task for '([^']+)'\.\.\.$/, '正在中止「$1」进行中的部署任务...'],
  [/^Deployment\/start task cancelled for '([^']+)'\.$/, '已取消「$1」的部署/启动任务。'],
  [/^Operation failed \(([^)]+)\):\s*(.+)$/, '模型「$1」操作失败：$2'],
  [/^Operation failed:\s*(.+)$/, '操作失败：$1'],
  [
    /^Created model instance '([^']+)' \(id=([^,]+), model=([^,]+), session=([^,]+), GPU=([^,]+), tunnel=([^)]+)\)\.$/,
    '已新建模型实例「$1」（模型ID=$3，会话=$4，显卡=$5，本地隧道=$6）。',
  ],
  [/^Deleted model instance '([^']+)' \(([^)]+)\)\.$/, '已删除模型实例「$1」（$2）。'],
  [/^Configuration saved for '([^']+)' \((.+)\)\.$/, '已保存模型「$1」配置（$2）。'],
  [/^Configuration saved \((.+)\)\.$/, '配置已保存（$1）。'],
  [/^Created API key '([^']+)' \(([^)]+)\)\.$/, '已创建 API Key「$1」（$2）。'],
  [/^Updated API key '([^']+)' \(([^,]+), enabled=(True|False)\)\.$/, (_, n, id, en) => `已更新 API Key「${n}」（${id}，状态：${en === 'True' ? '启用' : '禁用'}）。`],
  [/^Deleted API key '([^']+)' \(([^)]+)\)\.$/, '已删除 API Key「$1」（$2）。'],
  [/^OpenAI Gateway API Key auth ENABLED\.$/, 'OpenAI 网关 API Key 鉴权已开启。'],
  [/^OpenAI Gateway API Key auth DISABLED\.$/, 'OpenAI 网关 API Key 鉴权已关闭。'],
  [
    /^Idle timeout reached \(([^)]+)\) for '([^']+)'\. Auto-stopping Colab VM\.\.\.$/,
    '模型「$2」已触发空闲超时（$1），正在自动释放 Colab GPU 以节省算力...',
  ],
]

export function translateLogMessage(msg: string, lang: Locale = locale.value): string {
  if (lang !== 'zh' || !msg) return msg
  // Always keep shell commands untouched verbatim
  if (msg.startsWith('$ ') || msg.startsWith('[colab-llm] $ ')) return msg
  for (const [pattern, replacement] of LOG_ZH_RULES) {
    if (pattern.test(msg)) {
      return typeof replacement === 'function'
        ? msg.replace(pattern, replacement)
        : msg.replace(pattern, replacement)
    }
  }
  return msg
}
