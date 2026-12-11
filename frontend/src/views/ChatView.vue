<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'
import {
  AddOutline,
  ArrowBackOutline,
  CopyOutline,
  MoonOutline,
  OpenOutline,
  OptionsOutline,
  RefreshOutline,
  SendOutline,
  StopCircleOutline,
  SunnyOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { buildAuthHeaders } from '../api'
import { form, isDark, phaseMeta, state, toggleTheme } from '../store'

interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  reasoning?: string
  meta?: string
}

interface ChatSession {
  id: string
  title: string
  createdAt: number
  messages: ChatMessage[]
}

const STORAGE_KEY = 'colab_qwen4_chat_sessions_v2'
const PARAMS_KEY = 'colab_qwen4_chat_params_v2'

const route = useRoute()
const router = useRouter()
const message = useMessage()

const isStandalone = computed(() => route.query.standalone === '1')

const md = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
  highlight(str: string, lang: string) {
    if (lang && hljs.getLanguage(lang)) {
      try {
        return `<pre class="hljs"><code>${hljs.highlight(str, { language: lang, ignoreIllegals: true }).value}</code></pre>`
      } catch {
        // fallback
      }
    }
    return `<pre class="hljs"><code>${md.utils.escapeHtml(str)}</code></pre>`
  },
})

function loadSessions(): ChatSession[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as ChatSession[]
      if (Array.isArray(parsed) && parsed.length) return parsed
    }
  } catch {
    // ignore
  }
  return [createEmptySession()]
}

function createEmptySession(): ChatSession {
  return {
    id: `s_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    title: '新对话',
    createdAt: Date.now(),
    messages: [],
  }
}

function loadParams() {
  try {
    const raw = localStorage.getItem(PARAMS_KEY)
    if (raw) return JSON.parse(raw)
  } catch {
    // ignore
  }
  return {
    systemPrompt: '',
    maxTokens: 4096,
    temperature: 0.7,
    topP: 0.85,
  }
}

const sessions = ref<ChatSession[]>(loadSessions())
const activeSessionId = ref<string>(sessions.value[0].id)
const inputText = ref('')
const streaming = ref(false)
const showParams = ref(false)
const messagesBoxRef = ref<HTMLElement | null>(null)
let abortCtrl: AbortController | null = null

const params = reactive<{
  systemPrompt: string
  maxTokens: number
  temperature: number
  topP: number
}>(loadParams())

const activeSession = computed(
  () => sessions.value.find((s) => s.id === activeSessionId.value) || sessions.value[0]
)

watch(
  sessions,
  (val) => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(val.slice(0, 30)))
    } catch {
      // ignore quota error
    }
  },
  { deep: true }
)

watch(
  params,
  (val) => {
    try {
      localStorage.setItem(PARAMS_KEY, JSON.stringify(val))
    } catch {
      // ignore
    }
  },
  { deep: true }
)

function renderMarkdown(text: string): string {
  return md.render(text || '')
}

function splitThinkContent(msg: ChatMessage): { reasoning: string; body: string } {
  let reasoning = msg.reasoning || ''
  let body = msg.content || ''
  const match = body.match(/^<think>([\s\S]*?)(?:<\/think>|$)([\s\S]*)$/)
  if (match) {
    reasoning = reasoning ? `${reasoning}\n${match[1]}` : match[1]
    body = match[2] || ''
  }
  return { reasoning: reasoning.trim(), body: body.trimStart() }
}

async function scrollToBottom() {
  await nextTick()
  if (messagesBoxRef.value) {
    messagesBoxRef.value.scrollTop = messagesBoxRef.value.scrollHeight
  }
}

function handleNewSession() {
  if (streaming.value) stopGenerating()
  const s = createEmptySession()
  sessions.value.unshift(s)
  activeSessionId.value = s.id
}

function handleDeleteSession(id: string) {
  if (streaming.value && id === activeSessionId.value) stopGenerating()
  sessions.value = sessions.value.filter((s) => s.id !== id)
  if (!sessions.value.length) {
    sessions.value = [createEmptySession()]
  }
  if (!sessions.value.some((s) => s.id === activeSessionId.value)) {
    activeSessionId.value = sessions.value[0].id
  }
}

function handleClearCurrent() {
  if (streaming.value) stopGenerating()
  activeSession.value.messages = []
  activeSession.value.title = '新对话'
}

function stopGenerating() {
  if (abortCtrl) {
    abortCtrl.abort()
    abortCtrl = null
  }
  streaming.value = false
}

async function copyMessage(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    message.success('已复制内容')
  } catch {
    message.error('复制失败')
  }
}

async function sendPrompt(overrideText?: string) {
  const prompt = (overrideText ?? inputText.value).trim()
  if (!prompt || streaming.value) return
  if (!state.value?.service_accepting_traffic) {
    message.warning(`当前推理服务状态为「${phaseMeta.value.label}」，请先在控制台启动服务`)
    return
  }

  const sess = activeSession.value
  if (!sess.messages.length) {
    sess.title = prompt.slice(0, 22) + (prompt.length > 22 ? '…' : '')
  }

  if (overrideText === undefined) {
    sess.messages.push({
      id: `m_${Date.now()}_u`,
      role: 'user',
      content: prompt,
    })
    inputText.value = ''
  }

  const assistantMsg: ChatMessage = reactive({
    id: `m_${Date.now()}_a`,
    role: 'assistant',
    content: '',
    reasoning: '',
    meta: '生成中...',
  })
  sess.messages.push(assistantMsg)
  await scrollToBottom()

  const apiMessages: Array<{ role: string; content: string }> = []
  if (params.systemPrompt.trim()) {
    apiMessages.push({ role: 'system', content: params.systemPrompt.trim() })
  }
  for (const m of sess.messages.slice(0, -1)) {
    if (m.content.trim()) {
      apiMessages.push({ role: m.role, content: m.content })
    }
  }

  streaming.value = true
  abortCtrl = new AbortController()
  const t0 = performance.now()
  let completionTokens = 0
  let totalTokens = 0
  let finishReason = ''

  try {
    const res = await fetch('/api/admin/chat/stream', {
      method: 'POST',
      headers: buildAuthHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        messages: apiMessages,
        max_tokens: params.maxTokens,
        temperature: params.temperature,
        top_p: params.topP,
        stream: true,
      }),
      signal: abortCtrl.signal,
    })

    if (!res.ok) {
      const errText = await res.text()
      throw new Error(errText || `HTTP ${res.status}`)
    }

    const reader = res.body?.getReader()
    if (!reader) throw new Error('浏览器不支持流式读取')

    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = lines.pop() || ''

      for (const rawLine of lines) {
        const line = rawLine.trim()
        if (!line.startsWith('data:')) continue
        const payload = line.slice(5).trim()
        if (!payload || payload === '[DONE]') continue
        try {
          const chunk = JSON.parse(payload)
          const choice = chunk.choices?.[0]
          const delta = choice?.delta || {}
          if (delta.reasoning_content) {
            assistantMsg.reasoning = (assistantMsg.reasoning || '') + delta.reasoning_content
          }
          if (delta.content) {
            assistantMsg.content += delta.content
          }
          if (choice?.finish_reason) {
            finishReason = choice.finish_reason
          }
          if (chunk.usage) {
            completionTokens = chunk.usage.completion_tokens || completionTokens
            totalTokens = chunk.usage.total_tokens || totalTokens
          }
          const timings = chunk.timings
          if (timings?.predicted_per_second) {
            assistantMsg.meta = `Decode ${Number(timings.predicted_per_second).toFixed(1)} t/s`
          }
          await scrollToBottom()
        } catch {
          // ignore partial SSE JSON
        }
      }
    }

    const elapsedSec = Math.max(0.05, (performance.now() - t0) / 1000)
    const parts: string[] = [`耗时 ${elapsedSec.toFixed(1)}s`]
    if (completionTokens > 0) {
      parts.push(`生成 ${completionTokens} tok (${(completionTokens / elapsedSec).toFixed(1)} t/s)`)
    }
    if (totalTokens > 0) parts.push(`总计 ${totalTokens} tok`)
    if (finishReason === 'length') parts.push('已达 max_tokens 上限，可在右上角参数调大')
    assistantMsg.meta = parts.join(' · ')
  } catch (err: any) {
    if (err.name === 'AbortError') {
      assistantMsg.meta = '已手动停止生成'
    } else {
      assistantMsg.meta = '请求失败'
      assistantMsg.content += `\n\n> **错误**：${err.message || String(err)}`
    }
  } finally {
    streaming.value = false
    abortCtrl = null
  }
}

async function handleRegenerate() {
  if (streaming.value) return
  const msgs = activeSession.value.messages
  if (!msgs.length) return
  if (msgs[msgs.length - 1].role === 'assistant') {
    msgs.pop()
  }
  const lastUser = [...msgs].reverse().find((m) => m.role === 'user')
  if (lastUser) {
    await sendPrompt(lastUser.content)
  }
}

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    sendPrompt()
  }
}

function openStandalone() {
  window.open('/chat?standalone=1', '_blank', 'noopener,noreferrer')
}

onMounted(() => {
  scrollToBottom()
})

onBeforeUnmount(() => {
  stopGenerating()
})
</script>

<template>
  <div class="chat-shell">
    <!-- Left Session History Sidebar -->
    <aside class="chat-sidebar">
      <div class="sidebar-top">
        <n-button type="primary" block @click="handleNewSession">
          <template #icon><n-icon><AddOutline /></n-icon></template>
          新建对话
        </n-button>
      </div>

      <div class="session-list">
        <div
          v-for="s in sessions"
          :key="s.id"
          class="session-item"
          :class="{ active: s.id === activeSession.id }"
          @click="activeSessionId = s.id"
        >
          <span class="session-title">{{ s.title }}</span>
          <n-button
            quaternary
            circle
            size="tiny"
            class="session-del"
            @click.stop="handleDeleteSession(s.id)"
          >
            <template #icon><n-icon><TrashOutline /></n-icon></template>
          </n-button>
        </div>
      </div>

      <div class="sidebar-bottom">
        <n-button v-if="isStandalone" secondary block size="small" @click="router.push({ name: 'overview' })">
          <template #icon><n-icon><ArrowBackOutline /></n-icon></template>
          返回管理控制台
        </n-button>
        <n-button v-else secondary block size="small" @click="openStandalone">
          <template #icon><n-icon><OpenOutline /></n-icon></template>
          独立全屏标签页打开
        </n-button>
      </div>
    </aside>

    <!-- Main Chat Area -->
    <section class="chat-main">
      <!-- Chat Header -->
      <header class="chat-header">
        <n-space align="center" :size="8">
          <n-text strong style="font-size: 15px">Qwen4 独立流式对话工作台</n-text>
          <n-tag v-if="state" :type="phaseMeta.type" size="small" round>{{ phaseMeta.label }}</n-tag>
          <n-tag v-if="state?.active_gpu" type="info" size="small" round :bordered="false">
            GPU: {{ state.active_gpu }}
          </n-tag>
          <n-tag size="small" :bordered="false">max_tokens: {{ params.maxTokens }}</n-tag>
        </n-space>

        <n-space align="center" :size="8">
          <n-button size="small" secondary @click="showParams = true">
            <template #icon><n-icon><OptionsOutline /></n-icon></template>
            对话参数
          </n-button>
          <n-button size="small" quaternary @click="handleClearCurrent" :disabled="!activeSession.messages.length">
            清空当前
          </n-button>
          <n-button v-if="isStandalone" size="small" quaternary circle @click="toggleTheme">
            <template #icon>
              <n-icon>
                <SunnyOutline v-if="isDark" />
                <MoonOutline v-else />
              </n-icon>
            </template>
          </n-button>
        </n-space>
      </header>

      <!-- Messages Stream -->
      <div ref="messagesBoxRef" class="chat-messages">
        <div v-if="!activeSession.messages.length" class="chat-empty">
          <n-empty description="直接开始多轮流式对话（默认 max_tokens = 4096，支持 Markdown / 代码高亮 / 思考链折叠）">
            <template #extra>
              <n-text depth="3" style="font-size: 12.5px">
                当前连接：{{ form.hf_repo.split('/').pop() }} · 会话 {{ form.session }}
              </n-text>
            </template>
          </n-empty>
        </div>

        <div
          v-for="msg in activeSession.messages"
          :key="msg.id"
          class="msg-row"
          :class="msg.role"
        >
          <div class="msg-bubble" :class="msg.role">
            <template v-if="msg.role === 'user'">
              <div style="white-space: pre-wrap">{{ msg.content }}</div>
            </template>

            <template v-else>
              <details v-if="splitThinkContent(msg).reasoning" class="think-box">
                <summary>深度思考过程</summary>
                <div class="think-content">{{ splitThinkContent(msg).reasoning }}</div>
              </details>

              <div
                class="md-body"
                v-html="renderMarkdown(splitThinkContent(msg).body || (streaming ? '▌' : ''))"
              />

              <div class="msg-footer">
                <span class="msg-meta">{{ msg.meta || '' }}</span>
                <n-space :size="4">
                  <n-button size="tiny" quaternary @click="copyMessage(msg.content)">
                    <template #icon><n-icon><CopyOutline /></n-icon></template>
                    复制
                  </n-button>
                  <n-button
                    v-if="msg.id === activeSession.messages[activeSession.messages.length - 1]?.id"
                    size="tiny"
                    quaternary
                    :disabled="streaming"
                    @click="handleRegenerate"
                  >
                    <template #icon><n-icon><RefreshOutline /></n-icon></template>
                    重试
                  </n-button>
                </n-space>
              </div>
            </template>
          </div>
        </div>
      </div>

      <!-- Composer -->
      <footer class="chat-composer">
        <div class="composer-inner">
          <n-input
            v-model:value="inputText"
            type="textarea"
            :autosize="{ minRows: 2, maxRows: 6 }"
            placeholder="输入消息...（Enter 发送，Shift + Enter 换行）"
            :disabled="streaming"
            @keydown="handleKeydown"
          />
          <div class="composer-actions">
            <n-text depth="3" style="font-size: 12px">
              流式输出 · 最大生成 {{ params.maxTokens }} tokens · 温度 {{ params.temperature }}
            </n-text>
            <n-button v-if="streaming" type="error" @click="stopGenerating">
              <template #icon><n-icon><StopCircleOutline /></n-icon></template>
              停止生成
            </n-button>
            <n-button
              v-else
              type="primary"
              :disabled="!inputText.trim() || !state?.service_accepting_traffic"
              @click="sendPrompt()"
            >
              <template #icon><n-icon><SendOutline /></n-icon></template>
              发送
            </n-button>
          </div>
        </div>
      </footer>
    </section>

    <!-- Parameters Drawer -->
    <n-drawer v-model:show="showParams" :width="360" placement="right">
      <n-drawer-content title="独立对话参数设置" closable>
        <n-form label-placement="top">
          <n-form-item label="单次最大生成 Token 数 (max_tokens)">
            <n-space vertical style="width: 100%">
              <n-slider v-model:value="params.maxTokens" :min="256" :max="16384" :step="256" />
              <n-input-number v-model:value="params.maxTokens" :min="256" :max="32768" :step="256" style="width: 100%" />
            </n-space>
          </n-form-item>

          <n-form-item label="采样温度 (temperature)">
            <n-slider v-model:value="params.temperature" :min="0" :max="2" :step="0.05" />
          </n-form-item>

          <n-form-item label="Top-P">
            <n-slider v-model:value="params.topP" :min="0.1" :max="1" :step="0.05" />
          </n-form-item>

          <n-form-item label="System Prompt（系统提示词）">
            <n-input
              v-model:value="params.systemPrompt"
              type="textarea"
              :rows="5"
              placeholder="可选：设定角色或输出格式..."
            />
          </n-form-item>
        </n-form>
      </n-drawer-content>
    </n-drawer>
  </div>
</template>

<style scoped>
.chat-shell {
  display: flex;
  height: 100%;
  width: 100%;
  overflow: hidden;
}

.chat-sidebar {
  width: 240px;
  flex-shrink: 0;
  border-right: 1px solid rgba(128, 128, 128, 0.2);
  display: flex;
  flex-direction: column;
  padding: 12px;
  gap: 10px;
}

@media (max-width: 780px) {
  .chat-sidebar {
    display: none;
  }
}

.session-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.session-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  border-radius: 8px;
  cursor: pointer;
  font-size: 13px;
  transition: background-color 0.15s ease;
}

.session-item:hover {
  background: rgba(128, 128, 128, 0.1);
}

.session-item.active {
  background: rgba(37, 99, 235, 0.14);
  font-weight: 600;
}

.session-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.session-del {
  opacity: 0.65;
}

.chat-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
}

.chat-header {
  height: 52px;
  flex-shrink: 0;
  padding: 0 18px;
  border-bottom: 1px solid rgba(128, 128, 128, 0.2);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: 20px 24px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.chat-empty {
  margin: auto;
  padding: 40px 16px;
}

.msg-row {
  display: flex;
  width: 100%;
  max-width: 900px;
  margin: 0 auto;
}

.msg-row.user {
  justify-content: flex-end;
}

.msg-row.assistant {
  justify-content: flex-start;
}

.msg-bubble {
  border-radius: 12px;
  padding: 12px 16px;
  max-width: 88%;
}

.msg-bubble.user {
  background: #2563eb;
  color: #ffffff;
  font-size: 14.5px;
  line-height: 1.6;
}

.msg-bubble.assistant {
  width: 100%;
  max-width: 100%;
  background: rgba(128, 128, 128, 0.08);
  border: 1px solid rgba(128, 128, 128, 0.18);
}

.msg-footer {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid rgba(128, 128, 128, 0.14);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.msg-meta {
  font-size: 11.5px;
  opacity: 0.65;
}

.chat-composer {
  flex-shrink: 0;
  border-top: 1px solid rgba(128, 128, 128, 0.2);
  padding: 12px 24px 16px;
}

.composer-inner {
  max-width: 900px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.composer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
</style>
