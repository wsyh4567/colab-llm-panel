<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import MarkdownIt from 'markdown-it'
import hljs from 'highlight.js'
import {
  AddOutline,
  ArrowBackOutline,
  CloseOutline,
  CopyOutline,
  ImageOutline,
  LanguageOutline,
  MoonOutline,
  OpenOutline,
  OptionsOutline,
  RefreshOutline,
  SendOutline,
  StopCircleOutline,
  SunnyOutline,
  TrashOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { buildAuthHeaders } from '../api'
import { instances, isDark, phaseMetaFor, runningInstances, toggleTheme } from '../store'
import { locale, t, toggleLocale } from '../i18n'

interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  images?: string[]
  reasoning?: string
  meta?: string
}

interface ChatSession {
  id: string
  title: string
  createdAt: number
  messages: ChatMessage[]
}

const STORAGE_KEY = 'colab_llm_chat_sessions_v2'
const PARAMS_KEY = 'colab_llm_chat_params_v2'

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
    title: locale.value === 'zh' ? '新对话' : 'New Chat',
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
const selectedChatInstanceId = ref<string>('')
const inputText = ref('')
const pendingImages = ref<string[]>([])
const isDragOver = ref(false)
const previewImageUrl = ref<string | null>(null)
const fileInputRef = ref<HTMLInputElement | null>(null)
const streaming = ref(false)
const showParams = ref(false)
const messagesBoxRef = ref<HTMLElement | null>(null)
let abortCtrl: AbortController | null = null

const MAX_IMAGES_PER_MSG = 4
const MAX_IMAGE_DIM = 1440

const params = reactive<{
  systemPrompt: string
  maxTokens: number
  temperature: number
  topP: number
}>(loadParams())

const activeSession = computed(
  () => sessions.value.find((s) => s.id === activeSessionId.value) || sessions.value[0]
)

const modelSwitcherOptions = computed(() =>
  instances.value.map((i) => ({
    label: `${i.name} (${i.model_alias}) · ${i.runtime.active_gpu || i.config.gpu} · ${phaseMetaFor(i.runtime.phase).label}`,
    value: i.id,
    disabled: !i.runtime.service_accepting_traffic,
  }))
)

const activeChatInstance = computed(() => {
  if (selectedChatInstanceId.value) {
    const found = instances.value.find((i) => i.id === selectedChatInstanceId.value)
    if (found) return found
  }
  return runningInstances.value[0] || instances.value[0] || null
})

const canSend = computed(() => Boolean(activeChatInstance.value?.runtime.service_accepting_traffic))
const hasDraftPayload = computed(() => Boolean(inputText.value.trim() || pendingImages.value.length > 0))
const activeVisionEnabled = computed(() => Boolean(activeChatInstance.value?.config?.enable_vision))

watch(
  [instances, runningInstances],
  () => {
    const cur = instances.value.find((i) => i.id === selectedChatInstanceId.value)
    if (!cur || (!cur.runtime.service_accepting_traffic && runningInstances.value.length)) {
      selectedChatInstanceId.value = runningInstances.value[0]?.id || instances.value[0]?.id || ''
    }
  },
  { immediate: true }
)

watch(
  sessions,
  (val) => {
    const slice = val.slice(0, 30)
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(slice))
    } catch {
      // Fallback: strip base64 image payloads from persisted sessions when localStorage quota is full
      try {
        const stripped = slice.map((s) => ({
          ...s,
          messages: s.messages.map((m) => ({
            ...m,
            images: undefined,
          })),
        }))
        localStorage.setItem(STORAGE_KEY, JSON.stringify(stripped))
      } catch {
        // ignore
      }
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
  activeSession.value.title = locale.value === 'zh' ? '新对话' : 'New Chat'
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
    message.success(t('common.copied', { label: '' }))
  } catch {
    message.error('Copy failed')
  }
}

async function compressImageFile(file: File): Promise<string> {
  if (!file.type.startsWith('image/')) {
    throw new Error(locale.value === 'zh' ? '仅支持图片文件' : 'Only image files are supported')
  }
  const objectUrl = URL.createObjectURL(file)
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image()
      el.onload = () => resolve(el)
      el.onerror = () => reject(new Error(locale.value === 'zh' ? '图片读取失败' : 'Failed to read image'))
      el.src = objectUrl
    })
    let { naturalWidth: w, naturalHeight: h } = img
    if (w > MAX_IMAGE_DIM || h > MAX_IMAGE_DIM) {
      const ratio = Math.min(MAX_IMAGE_DIM / w, MAX_IMAGE_DIM / h)
      w = Math.max(1, Math.round(w * ratio))
      h = Math.max(1, Math.round(h * ratio))
    }
    const canvas = document.createElement('canvas')
    canvas.width = w
    canvas.height = h
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error('Canvas unavailable')
    ctx.drawImage(img, 0, 0, w, h)
    const keepPng = file.type === 'image/png' && file.size < 220 * 1024
    return keepPng ? canvas.toDataURL('image/png') : canvas.toDataURL('image/jpeg', 0.85)
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}

async function addImageFiles(files: FileList | File[]) {
  const list = Array.from(files).filter((f) => f.type.startsWith('image/'))
  if (!list.length) return
  const remaining = MAX_IMAGES_PER_MSG - pendingImages.value.length
  if (remaining <= 0) {
    message.warning(
      locale.value === 'zh'
        ? `单条消息最多附加 ${MAX_IMAGES_PER_MSG} 张图片`
        : `Up to ${MAX_IMAGES_PER_MSG} images per message`
    )
    return
  }
  const batch = list.slice(0, remaining)
  if (list.length > remaining) {
    message.warning(
      locale.value === 'zh'
        ? `单条消息最多附加 ${MAX_IMAGES_PER_MSG} 张图片，已截取前 ${remaining} 张`
        : `Max ${MAX_IMAGES_PER_MSG} images per message; kept first ${remaining}`
    )
  }
  for (const file of batch) {
    try {
      const dataUrl = await compressImageFile(file)
      pendingImages.value.push(dataUrl)
    } catch (err: any) {
      message.error(err.message || (locale.value === 'zh' ? '图片处理失败' : 'Image processing failed'))
    }
  }
}

function triggerFilePicker() {
  if (streaming.value) return
  fileInputRef.value?.click()
}

async function handleFileSelect(e: Event) {
  const input = e.target as HTMLInputElement
  if (input.files && input.files.length) {
    await addImageFiles(input.files)
  }
  input.value = ''
}

async function handlePaste(e: ClipboardEvent) {
  if (streaming.value) return
  const items = e.clipboardData?.items
  if (!items) return
  const imageFiles: File[] = []
  for (let i = 0; i < items.length; i++) {
    const item = items[i]
    if (item.kind === 'file' && item.type.startsWith('image/')) {
      const f = item.getAsFile()
      if (f) imageFiles.push(f)
    }
  }
  if (imageFiles.length) {
    e.preventDefault()
    await addImageFiles(imageFiles)
  }
}

function handleDragOver(e: DragEvent) {
  if (streaming.value) return
  if (e.dataTransfer?.types.includes('Files')) {
    e.preventDefault()
    isDragOver.value = true
  }
}

function handleDragLeave() {
  isDragOver.value = false
}

async function handleDrop(e: DragEvent) {
  e.preventDefault()
  isDragOver.value = false
  if (streaming.value) return
  if (e.dataTransfer?.files?.length) {
    await addImageFiles(e.dataTransfer.files)
  }
}

function removePendingImage(index: number) {
  pendingImages.value.splice(index, 1)
}

function serializeMessageContent(m: ChatMessage): string | Array<Record<string, any>> {
  if (m.role === 'user' && m.images && m.images.length > 0) {
    const parts: Array<Record<string, any>> = []
    if (m.content.trim()) {
      parts.push({ type: 'text', text: m.content })
    }
    for (const url of m.images) {
      parts.push({ type: 'image_url', image_url: { url } })
    }
    return parts
  }
  return m.content
}

async function sendPrompt(overrideText?: string, overrideImages?: string[]) {
  const isRetry = overrideText !== undefined
  const prompt = (overrideText ?? inputText.value).trim()
  const attachedImages = isRetry ? (overrideImages || []) : [...pendingImages.value]
  if ((!prompt && !attachedImages.length) || streaming.value) return
  const target = activeChatInstance.value
  if (!target || !target.runtime.service_accepting_traffic) {
    message.warning(
      locale.value === 'zh'
        ? '当前未选择运行中的模型，请先在控制台部署或启动模型'
        : 'Please select a running model first'
    )
    return
  }

  const sess = activeSession.value
  if (!sess.messages.length) {
    const fallbackTitle = locale.value === 'zh' ? '[图片对话]' : '[Image Chat]'
    const titleSeed = prompt || fallbackTitle
    sess.title = titleSeed.slice(0, 22) + (titleSeed.length > 22 ? '…' : '')
  }

  if (!isRetry) {
    sess.messages.push({
      id: `m_${Date.now()}_u`,
      role: 'user',
      content: prompt,
      images: attachedImages.length ? attachedImages : undefined,
    })
    inputText.value = ''
    pendingImages.value = []
  }

  const assistantMsg: ChatMessage = reactive({
    id: `m_${Date.now()}_a`,
    role: 'assistant',
    content: '',
    reasoning: '',
    meta: `[${target.model_alias}] ${locale.value === 'zh' ? '生成中...' : 'Generating...'}`,
  })
  sess.messages.push(assistantMsg)
  await scrollToBottom()

  const apiMessages: Array<{ role: string; content: string | Array<Record<string, any>> }> = []
  if (params.systemPrompt.trim()) {
    apiMessages.push({ role: 'system', content: params.systemPrompt.trim() })
  }
  for (const m of sess.messages.slice(0, -1)) {
    if (m.content.trim() || (m.images && m.images.length)) {
      apiMessages.push({ role: m.role, content: serializeMessageContent(m) })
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
        instance_id: target.id,
        model: target.model_alias,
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
    if (!reader) throw new Error('Stream reader unavailable')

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
            const spd = Number(timings.predicted_per_second).toFixed(1)
            assistantMsg.meta =
              locale.value === 'zh'
                ? `[${target.model_alias}] 生成速度 ${spd} t/s`
                : `[${target.model_alias}] Decode ${spd} t/s`
          }
          await scrollToBottom()
        } catch {
          // ignore partial SSE JSON
        }
      }
    }

    const elapsedSec = Math.max(0.05, (performance.now() - t0) / 1000)
    const parts: string[] = [`${target.model_alias}`, `${elapsedSec.toFixed(1)}s`]
    if (completionTokens > 0) {
      parts.push(
        locale.value === 'zh'
          ? `输出 ${completionTokens} tokens（${(completionTokens / elapsedSec).toFixed(1)} t/s）`
          : `${completionTokens} tok (${(completionTokens / elapsedSec).toFixed(1)} t/s)`
      )
    }
    if (totalTokens > 0) {
      parts.push(locale.value === 'zh' ? `总计 ${totalTokens} tokens` : `total ${totalTokens} tok`)
    }
    if (finishReason === 'length') {
      parts.push(locale.value === 'zh' ? '已达 max_tokens 上限' : 'hit max_tokens')
    }
    assistantMsg.meta = parts.join(' · ')
  } catch (err: any) {
    if (err.name === 'AbortError') {
      assistantMsg.meta = locale.value === 'zh' ? '已手动停止生成' : 'Stopped'
    } else {
      assistantMsg.meta = locale.value === 'zh' ? '请求失败' : 'Failed'
      assistantMsg.content += `\n\n> **Error**: ${err.message || String(err)}`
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
    await sendPrompt(lastUser.content, lastUser.images)
  }
}

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    sendPrompt()
  }
}

function openStandalone() {
  const q = selectedChatInstanceId.value ? `&instance=${encodeURIComponent(selectedChatInstanceId.value)}` : ''
  window.open(`/chat?standalone=1${q}`, '_blank', 'noopener,noreferrer')
}

onMounted(() => {
  if (typeof route.query.instance === 'string' && instances.value.some((i) => i.id === route.query.instance)) {
    selectedChatInstanceId.value = route.query.instance
  }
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
          {{ t('chat.newSession') }}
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
          {{ t('chat.backAdmin') }}
        </n-button>
        <n-button v-else secondary block size="small" @click="openStandalone">
          <template #icon><n-icon><OpenOutline /></n-icon></template>
          {{ t('chat.openStandalone') }}
        </n-button>
      </div>
    </aside>

    <!-- Main Chat Area -->
    <section class="chat-main">
      <!-- Chat Header with Model Switcher -->
      <header class="chat-header">
        <n-space align="center" :size="8" wrap>
          <n-text strong style="font-size: 15px">{{ t('chat.title') }}</n-text>
          <n-select
            v-model:value="selectedChatInstanceId"
            :options="modelSwitcherOptions"
            size="small"
            style="min-width: 260px; max-width: 380px"
            :placeholder="t('chat.modelSelectPh')"
          />
          <n-tag v-if="activeChatInstance" :type="phaseMetaFor(activeChatInstance.runtime.phase).type" size="small" round>
            {{ phaseMetaFor(activeChatInstance.runtime.phase).label }}
          </n-tag>
          <n-tag v-if="activeChatInstance" size="small" :bordered="false">
            max_tokens: {{ params.maxTokens }}
          </n-tag>
        </n-space>

        <n-space align="center" :size="8">
          <n-button size="small" secondary @click="showParams = true">
            <template #icon><n-icon><OptionsOutline /></n-icon></template>
            {{ t('chat.params') }}
          </n-button>
          <n-button size="small" quaternary @click="handleClearCurrent" :disabled="!activeSession.messages.length">
            {{ t('chat.clearCurrent') }}
          </n-button>
          <n-button v-if="isStandalone" size="small" secondary round @click="toggleLocale">
            <template #icon><n-icon><LanguageOutline /></n-icon></template>
            {{ locale === 'zh' ? '中文' : 'EN' }}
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
          <div class="chat-empty-title">{{ t('chat.title') }}</div>
          <div class="chat-empty-desc">{{ t('chat.emptyDesc') }}</div>
          <div class="chat-empty-model mono">
            <template v-if="activeChatInstance">
              <span class="status-dot" :class="activeChatInstance.runtime.service_accepting_traffic ? 'online' : 'idle'" />
              <span>{{ activeChatInstance.name }} ({{ activeChatInstance.model_alias }}) · {{ activeChatInstance.runtime.active_gpu || activeChatInstance.config.gpu }}</span>
            </template>
            <template v-else>{{ t('chat.noRunningModel') }}</template>
          </div>
        </div>

        <div
          v-for="msg in activeSession.messages"
          :key="msg.id"
          class="msg-row"
          :class="msg.role"
        >
          <div class="msg-bubble" :class="msg.role">
            <template v-if="msg.role === 'user'">
              <div v-if="msg.images?.length" class="msg-images">
                <img
                  v-for="(src, idx) in msg.images"
                  :key="idx"
                  :src="src"
                  class="msg-image-thumb"
                  alt="attachment"
                  @click="previewImageUrl = src"
                />
              </div>
              <div v-if="msg.content" style="white-space: pre-wrap">{{ msg.content }}</div>
            </template>

            <template v-else>
              <details v-if="splitThinkContent(msg).reasoning" class="think-box">
                <summary>{{ t('chat.thinkProcess') }}</summary>
                <div class="think-content">{{ splitThinkContent(msg).reasoning }}</div>
              </details>

              <div
                class="md-body"
                v-html="renderMarkdown(splitThinkContent(msg).body || (streaming ? '▌' : ''))"
              />

              <div class="msg-footer">
                <span class="msg-meta mono">{{ msg.meta || '' }}</span>
                <n-space :size="4">
                  <n-button size="tiny" quaternary @click="copyMessage(msg.content)">
                    <template #icon><n-icon><CopyOutline /></n-icon></template>
                    {{ t('common.copy') }}
                  </n-button>
                  <n-button
                    v-if="msg.id === activeSession.messages[activeSession.messages.length - 1]?.id"
                    size="tiny"
                    quaternary
                    :disabled="streaming"
                    @click="handleRegenerate"
                  >
                    <template #icon><n-icon><RefreshOutline /></n-icon></template>
                    {{ t('chat.retry') }}
                  </n-button>
                </n-space>
              </div>
            </template>
          </div>
        </div>
      </div>

      <!-- Floating Capsule Composer -->
      <footer class="chat-composer">
        <div
          class="composer-capsule"
          :class="{ 'drag-over': isDragOver }"
          @dragover="handleDragOver"
          @dragleave="handleDragLeave"
          @drop="handleDrop"
          @paste="handlePaste"
        >
          <input
            ref="fileInputRef"
            type="file"
            accept="image/*"
            multiple
            style="display: none"
            @change="handleFileSelect"
          />

          <!-- Pending Image Attachments Bar -->
          <div v-if="pendingImages.length" class="composer-attachments">
            <div v-for="(src, idx) in pendingImages" :key="idx" class="attach-item">
              <img :src="src" class="attach-thumb" alt="preview" @click="previewImageUrl = src" />
              <button
                type="button"
                class="attach-remove"
                :title="locale === 'zh' ? '移除图片' : 'Remove image'"
                @click="removePendingImage(idx)"
              >
                <n-icon :size="12"><CloseOutline /></n-icon>
              </button>
            </div>
            <div v-if="activeChatInstance && !activeVisionEnabled" class="vision-warn-chip">
              <n-icon :size="13"><WarningOutline /></n-icon>
              <span>{{ t('chat.visionWarn') }}</span>
            </div>
          </div>

          <n-input
            v-model:value="inputText"
            type="textarea"
            :bordered="false"
            :autosize="{ minRows: 2, maxRows: 6 }"
            :placeholder="t('chat.inputPh')"
            :disabled="streaming"
            @keydown="handleKeydown"
          />
          <div class="composer-actions">
            <div class="composer-left-tools">
              <button
                type="button"
                class="attach-btn"
                :disabled="streaming || pendingImages.length >= MAX_IMAGES_PER_MSG"
                :title="t('chat.addImageTip')"
                @click="triggerFilePicker"
              >
                <n-icon :size="15"><ImageOutline /></n-icon>
                <span>{{ t('chat.addImage') }}</span>
                <span v-if="pendingImages.length" class="attach-count tabular">
                  {{ pendingImages.length }}/{{ MAX_IMAGES_PER_MSG }}
                </span>
              </button>
              <span v-if="activeVisionEnabled" class="vision-badge">mmproj</span>
              <span class="composer-meta mono">
                {{ activeChatInstance ? activeChatInstance.model_alias : t('chat.noRunningModel') }} ·
                max_tokens {{ params.maxTokens }} · T={{ params.temperature }}
              </span>
            </div>
            <n-button v-if="streaming" size="small" type="error" @click="stopGenerating">
              <template #icon><n-icon><StopCircleOutline /></n-icon></template>
              {{ t('chat.stop') }}
            </n-button>
            <n-button
              v-else
              size="small"
              type="primary"
              :disabled="!hasDraftPayload || !canSend"
              @click="sendPrompt()"
            >
              <template #icon><n-icon><SendOutline /></n-icon></template>
              {{ t('chat.send') }}
            </n-button>
          </div>
        </div>
      </footer>
    </section>

    <!-- Image Lightbox Preview Modal -->
    <n-modal
      :show="Boolean(previewImageUrl)"
      preset="card"
      :title="locale === 'zh' ? '图片预览' : 'Image Preview'"
      style="max-width: 860px; width: 92vw"
      @update:show="(v: boolean) => { if (!v) previewImageUrl = null }"
    >
      <div v-if="previewImageUrl" class="lightbox-body">
        <img :src="previewImageUrl" class="lightbox-img" alt="preview" />
      </div>
    </n-modal>

    <!-- Parameters Drawer -->
    <n-drawer v-model:show="showParams" :width="360" placement="right">
      <n-drawer-content :title="t('chat.drawerTitle')" closable>
        <n-form label-placement="top">
          <n-form-item :label="t('chat.maxTokens')">
            <n-space vertical style="width: 100%">
              <n-slider v-model:value="params.maxTokens" :min="256" :max="16384" :step="256" />
              <n-input-number v-model:value="params.maxTokens" :min="256" :max="32768" :step="256" style="width: 100%" />
            </n-space>
          </n-form-item>

          <n-form-item :label="t('chat.temperature')">
            <n-slider v-model:value="params.temperature" :min="0" :max="2" :step="0.05" />
          </n-form-item>

          <n-form-item :label="t('chat.topP')">
            <n-slider v-model:value="params.topP" :min="0.1" :max="1" :step="0.05" />
          </n-form-item>

          <n-form-item :label="t('chat.systemPrompt')">
            <n-input v-model:value="params.systemPrompt" type="textarea" :rows="5" placeholder="..." />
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
  background: var(--bg-canvas);
}

.chat-sidebar {
  width: 236px;
  flex-shrink: 0;
  background: var(--bg-sider);
  border-right: 1px solid var(--border-hairline);
  display: flex;
  flex-direction: column;
  padding: 12px 10px;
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
  gap: 2px;
}

.session-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid transparent;
  cursor: pointer;
  font-size: 12.5px;
  color: var(--text-secondary);
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}

.session-item:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.session-item.active {
  background: var(--bg-surface);
  border-color: var(--border-hairline);
  color: var(--text-primary);
  font-weight: 600;
  box-shadow: var(--shadow-card);
}

.session-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.session-del {
  opacity: 0.55;
}

.chat-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  height: 100%;
}

.chat-header {
  min-height: 52px;
  flex-shrink: 0;
  padding: 8px 20px;
  border-bottom: 1px solid var(--border-hairline);
  background: var(--bg-canvas);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.chat-messages {
  flex: 1;
  overflow-y: auto;
  padding: 24px 24px 12px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.chat-empty {
  margin: auto;
  text-align: center;
  padding: 40px 16px;
  max-width: 440px;
}

.chat-empty-title {
  font-size: 16px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--text-primary);
}

.chat-empty-desc {
  font-size: 12.5px;
  color: var(--text-muted);
  margin-top: 6px;
  line-height: 1.6;
}

.chat-empty-model {
  margin-top: 14px;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 11px;
  border-radius: 999px;
  font-size: 11.5px;
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  color: var(--text-secondary);
}

.msg-row {
  display: flex;
  width: 100%;
  max-width: 800px;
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
  max-width: 85%;
}

.msg-bubble.user {
  background: var(--accent-primary);
  color: var(--accent-primary-text);
  font-size: 14px;
  line-height: 1.6;
}

.msg-bubble.assistant {
  width: 100%;
  max-width: 100%;
  background: var(--bg-surface);
  border: 1px solid var(--border-hairline);
  box-shadow: var(--shadow-card);
}

.msg-footer {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--border-hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.msg-meta {
  font-size: 11px;
  color: var(--text-muted);
}

.chat-composer {
  flex-shrink: 0;
  padding: 10px 24px 18px;
  background: var(--bg-canvas);
}

.composer-capsule {
  max-width: 800px;
  margin: 0 auto;
  background: var(--bg-surface);
  border: 1px solid var(--border-strong);
  border-radius: 14px;
  padding: 8px 12px 10px;
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.composer-capsule:focus-within {
  border-color: var(--accent-primary);
}

.composer-capsule.drag-over {
  border-color: var(--accent-brand);
  border-style: dashed;
  background: var(--accent-brand-soft);
}

.composer-attachments {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 4px 4px 6px;
  border-bottom: 1px solid var(--border-hairline);
}

.attach-item {
  position: relative;
  width: 56px;
  height: 56px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid var(--border-strong);
  background: var(--bg-subtle);
  flex-shrink: 0;
}

.attach-thumb {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  cursor: zoom-in;
}

.attach-remove {
  position: absolute;
  top: 3px;
  right: 3px;
  width: 18px;
  height: 18px;
  border-radius: 999px;
  border: none;
  background: rgba(9, 9, 11, 0.72);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  transition: background-color 0.14s ease;
}

.attach-remove:hover {
  background: #ef4444;
}

.vision-warn-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  padding: 4px 9px;
  border-radius: 7px;
  background: var(--status-warn-soft);
  color: var(--status-warn);
  line-height: 1.4;
}

.composer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-top: 4px;
  border-top: 1px solid var(--border-hairline);
}

.composer-left-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.attach-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border-radius: 7px;
  border: 1px solid var(--border-hairline);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}

.attach-btn:hover:not(:disabled) {
  background: var(--bg-hover);
  border-color: var(--border-strong);
  color: var(--text-primary);
}

.attach-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.attach-count {
  font-size: 10.5px;
  font-weight: 600;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--accent-primary);
  color: var(--accent-primary-text);
}

.vision-badge {
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--status-ok-soft);
  color: var(--status-ok);
  font-family: 'JetBrains Mono', ui-monospace, monospace;
}

.composer-meta {
  font-size: 11px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.msg-images {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 8px;
}

.msg-image-thumb {
  max-width: 180px;
  max-height: 150px;
  border-radius: 8px;
  object-fit: cover;
  border: 1px solid rgba(255, 255, 255, 0.18);
  cursor: zoom-in;
  display: block;
}

.lightbox-body {
  display: flex;
  justify-content: center;
  align-items: center;
  max-height: 74vh;
  overflow: auto;
}

.lightbox-img {
  max-width: 100%;
  max-height: 70vh;
  border-radius: 8px;
  object-fit: contain;
}
</style>
