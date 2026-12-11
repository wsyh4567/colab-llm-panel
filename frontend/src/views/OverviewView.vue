<script setup lang="ts">
import { computed, h, ref } from 'vue'
import { useRouter } from 'vue-router'
import { NTag, useDialog, useMessage, type DataTableColumns } from 'naive-ui'
import {
  ChatbubblesOutline,
  CodeSlashOutline,
  CopyOutline,
  LinkOutline,
  LogInOutline,
  LogOutOutline,
  PauseOutline,
  PlayOutline,
  PowerOutline,
  RocketOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { api, type SessionDetail } from '../api'
import {
  apiBaseUrl,
  busy,
  fetchStatus,
  form,
  gpuPresets,
  isBusyPhase,
  oauthUrl,
  phaseMeta,
  snapshot,
  state,
} from '../store'

const router = useRouter()
const message = useMessage()
const dialog = useDialog()

const oauthCode = ref('')
const oauthLoading = ref(false)
const reconnecting = ref(false)
const showSnippetModal = ref(false)

const estDaysAt8h = computed(() => {
  const bal = state.value?.cu_balance
  const activeRate = state.value?.cu_rate
  const fallbackRate = gpuPresets.value[form.gpu]?.est_cu_hr
  const rate = activeRate && activeRate > 0 ? activeRate : fallbackRate
  if (bal == null || !rate) return '--'
  return `${(bal / (rate * 8)).toFixed(1)} 天`
})

const idleCountdownLabel = computed(() => {
  const sec = snapshot.value?.idle_remaining_seconds
  if (sec === null || sec === undefined) return '未启用'
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return `${m}分 ${s}秒后自动释放`
})

const curlSnippet = computed(() => {
  const keyHeader = form.api_key ? ` \\\n  -H "Authorization: Bearer ${form.api_key}"` : ''
  return `curl ${apiBaseUrl.value}/chat/completions \\
  -H "Content-Type: application/json"${keyHeader} \\
  -d '{
    "model": "local-model",
    "messages": [{"role": "user", "content": "你好，介绍一下你自己"}],
    "max_tokens": 1024
  }'`
})

const pythonSnippet = computed(() => {
  const key = form.api_key || 'not-needed'
  return `from openai import OpenAI

client = OpenAI(
    base_url="${apiBaseUrl.value}",
    api_key="${key}",
)
resp = client.chat.completions.create(
    model="local-model",
    messages=[{"role": "user", "content": "你好"}],
    stream=True,
)
for chunk in resp:
    print(chunk.choices[0].delta.content or "", end="", flush=True)`
})

const sessionColumns: DataTableColumns<SessionDetail> = [
  {
    title: '会话名',
    key: 'name',
    render: (row) => h(NTag, { type: row.name === form.session ? 'primary' : 'default', size: 'small' }, { default: () => row.name }),
  },
  {
    title: '实际运行显卡',
    key: 'hardware',
    render: (row) => h(NTag, { type: 'info', size: 'small', bordered: false }, { default: () => row.hardware || '未知' }),
  },
  { title: '规格', key: 'shape' },
  { title: '节点 ID', key: 'endpoint', ellipsis: { tooltip: true } },
]

async function handleOAuthStart() {
  oauthLoading.value = true
  try {
    const res = await api.oauthStart()
    oauthUrl.value = res.oauth_url
    message.info('已生成授权链接，请在浏览器授权后粘贴 Code')
  } catch (err: any) {
    message.error(err.message || '获取授权链接失败')
  } finally {
    oauthLoading.value = false
  }
}

async function handleOAuthSubmit() {
  if (!oauthCode.value.trim()) return
  oauthLoading.value = true
  try {
    snapshot.value = await api.oauthSubmit(oauthCode.value.trim())
    oauthCode.value = ''
    oauthUrl.value = ''
    message.success('Google Colab 登录成功，已自动检测可用 GPU！')
  } catch (err: any) {
    message.error(err.message || '授权码校验失败')
  } finally {
    oauthLoading.value = false
  }
}

function confirmLogout() {
  dialog.warning({
    title: '退出 Google Colab 登录？',
    content: '将清除容器内保存的 OAuth2 令牌并断开本地隧道（不会销毁云端已有 VM）。',
    positiveText: '确认退出',
    negativeText: '取消',
    onPositiveClick: async () => {
      busy.value = true
      try {
        snapshot.value = await api.logout()
        message.success('已退出 Colab 登录')
      } finally {
        busy.value = false
      }
    },
  })
}

async function handleStart() {
  busy.value = true
  try {
    await api.startService()
    message.success('正在启动/恢复推理服务...')
    await fetchStatus(false, false)
  } catch (err: any) {
    message.error(err.message || '启动失败')
  } finally {
    busy.value = false
  }
}

async function handlePause(stopRemoteServer: boolean) {
  busy.value = true
  try {
    snapshot.value = await api.pauseService(stopRemoteServer)
    message.warning(
      stopRemoteServer ? '已暂停服务并清空显存（Colab VM 仍保留）' : '已暂停对外 API 转发 (503)'
    )
  } catch (err: any) {
    message.error(err.message || '暂停失败')
  } finally {
    busy.value = false
  }
}

async function handleReconnectTunnel() {
  reconnecting.value = true
  try {
    snapshot.value = await api.reconnectTunnel()
    message.success(
      snapshot.value.state.remote_healthy
        ? 'SSH 隧道已重连，上游模型健康！'
        : '隧道已重启，但远端模型未响应（请确认模型已启动）'
    )
  } catch (err: any) {
    message.error(err.message || '重连失败')
  } finally {
    reconnecting.value = false
  }
}

function confirmStopVm() {
  dialog.error({
    title: '结束服务并释放 Colab GPU？',
    content: `将立即断开隧道并销毁 Colab 会话「${form.session}」（当前显卡：${state.value?.active_gpu || '无'}）。Compute Units 计费会立刻归零，下次使用需重新申请 VM。`,
    positiveText: '确认释放 GPU',
    negativeText: '取消',
    onPositiveClick: async () => {
      busy.value = true
      try {
        snapshot.value = await api.stopService()
        message.success('已释放 Colab GPU，停止计费！')
      } catch (err: any) {
        message.error(err.message || '释放失败')
      } finally {
        busy.value = false
      }
    },
  })
}

function confirmStopAll() {
  dialog.error({
    title: '紧急清空全部 Colab 会话？',
    content: '将执行 `colab stop --all` 强制销毁当前账号下所有活跃与孤立 GPU/TPU 会话，确保账单费率彻底归零。',
    positiveText: '确认全部释放',
    negativeText: '取消',
    onPositiveClick: async () => {
      busy.value = true
      try {
        snapshot.value = await api.stopAllSessions()
        message.success('已清空所有 Colab 会话，费率归零！')
      } catch (err: any) {
        message.error(err.message || '清空失败')
      } finally {
        busy.value = false
      }
    },
  })
}

async function copyText(val: string, label: string) {
  try {
    await navigator.clipboard.writeText(val)
    message.success(`已复制 ${label}`)
  } catch {
    message.info(val)
  }
}
</script>

<template>
  <n-space vertical :size="16" v-if="state">
    <n-alert v-if="state.last_error" type="error" title="最近一次操作异常" closable>
      {{ state.last_error }}
    </n-alert>

    <!-- KPI Row -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="14" :y-gap="14">
      <n-grid-item>
        <n-card size="small">
          <n-statistic label="云端实际运行 GPU">
            <template #default>
              <span style="font-weight: 700">{{ state.active_gpu || '未分配' }}</span>
            </template>
            <template #suffix>
              <n-tag :type="phaseMeta.type" size="tiny" round style="margin-left: 6px">
                {{ phaseMeta.label }}
              </n-tag>
            </template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            目标配置卡：{{ form.gpu }} · 会话：{{ form.session }}
          </n-text>
        </n-card>
      </n-grid-item>

      <n-grid-item>
        <n-card size="small">
          <n-statistic label="Compute Units 余额" :value="state.cu_balance ?? '--'">
            <template #suffix v-if="state.cu_balance !== null">CU</template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            活跃计费节点：{{ state.active_assignments }} 台
          </n-text>
        </n-card>
      </n-grid-item>

      <n-grid-item>
        <n-card size="small">
          <n-statistic label="当前实时费率" :value="state.cu_rate !== null ? state.cu_rate.toFixed(2) : '--'">
            <template #suffix v-if="state.cu_rate !== null">CU/hr</template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            按每天 8h 预计可用：<strong>{{ estDaysAt8h }}</strong>
          </n-text>
        </n-card>
      </n-grid-item>

      <n-grid-item>
        <n-card size="small">
          <n-statistic label="独立推理网关">
            <template #default>
              <n-tag :type="state.service_accepting_traffic && state.remote_healthy ? 'success' : 'warning'" size="medium">
                {{ state.service_accepting_traffic && state.remote_healthy ? '对外就绪' : '未就绪 / 已暂停' }}
              </n-tag>
            </template>
          </n-statistic>
          <n-text depth="3" style="font-size: 12px">
            累计请求：{{ state.total_api_requests || 0 }} · 空闲关机：{{ idleCountdownLabel }}
          </n-text>
        </n-card>
      </n-grid-item>
    </n-grid>

    <!-- Main 2-column Operations -->
    <n-grid cols="1 l:2" responsive="screen" :x-gap="16" :y-gap="16">
      <n-grid-item>
        <n-card title="推理服务启停控制" size="medium" style="height: 100%">
          <template #header-extra>
            <n-space :size="8">
              <n-button size="small" secondary @click="showSnippetModal = true">
                <template #icon><n-icon><CodeSlashOutline /></n-icon></template>
                接入代码
              </n-button>
              <n-button size="small" type="primary" ghost @click="router.push({ name: 'chat' })">
                <template #icon><n-icon><ChatbubblesOutline /></n-icon></template>
                对话工作台
              </n-button>
            </n-space>
          </template>

          <n-space vertical :size="16">
            <n-input-group>
              <n-input :value="apiBaseUrl" readonly class="mono" />
              <n-button type="primary" ghost @click="copyText(apiBaseUrl, 'OpenAI Base URL')">
                <template #icon><n-icon><CopyOutline /></n-icon></template>
                复制 API
              </n-button>
            </n-input-group>

            <n-space wrap :size="10">
              <n-button
                type="success"
                :disabled="busy || isBusyPhase || !state.authenticated"
                @click="handleStart"
              >
                <template #icon><n-icon><PlayOutline /></n-icon></template>
                开始 / 恢复服务
              </n-button>

              <n-button
                type="warning"
                secondary
                :disabled="busy || isBusyPhase || state.phase !== 'running'"
                @click="handlePause(false)"
              >
                <template #icon><n-icon><PauseOutline /></n-icon></template>
                暂停转发 (503)
              </n-button>

              <n-button
                secondary
                :disabled="busy || isBusyPhase || !['running', 'paused'].includes(state.phase)"
                @click="handlePause(true)"
              >
                <template #icon><n-icon><PauseOutline /></n-icon></template>
                暂停并清显存
              </n-button>

              <n-button
                secondary
                :loading="reconnecting"
                :disabled="busy || !state.authenticated || !state.sessions.length"
                @click="handleReconnectTunnel"
              >
                <template #icon><n-icon><LinkOutline /></n-icon></template>
                重连 SSH 隧道
              </n-button>

              <n-button
                type="error"
                :disabled="busy || isBusyPhase || !state.authenticated"
                @click="confirmStopVm"
              >
                <template #icon><n-icon><PowerOutline /></n-icon></template>
                结束服务 (释放 GPU)
              </n-button>
            </n-space>

            <n-alert type="info" :show-icon="false">
              <div style="font-size: 12.5px; line-height: 1.7">
                • <strong>暂停转发</strong>：立刻向 <code>/v1/*</code> 返回 503，保留热机秒恢复（仍扣费）。<br />
                • <strong>暂停并清显存</strong>：停止远端 <code>llama-server</code>，保留 VM 和已下载权重（约 20s 恢复）。<br />
                • <strong>结束服务</strong>：执行 <code>colab stop</code> 销毁 VM，<strong>立即停止计费</strong>。<br />
                • 切换显卡或更换预置模型，请前往
                <n-button text type="primary" @click="router.push({ name: 'deploy' })">
                  <template #icon><n-icon><RocketOutline /></n-icon></template>
                  GPU 与模型部署页
                </n-button>
              </div>
            </n-alert>
          </n-space>
        </n-card>
      </n-grid-item>

      <!-- Right: Colab Auth & Sessions -->
      <n-grid-item>
        <n-card title="Colab 账号与云端会话" size="medium" style="height: 100%">
          <template #header-extra>
            <n-space :size="8">
              <n-button
                v-if="state.authenticated && state.active_assignments > 0"
                size="small"
                type="error"
                secondary
                :disabled="busy"
                @click="confirmStopAll"
              >
                <template #icon><n-icon><WarningOutline /></n-icon></template>
                清空全部会话 (stop --all)
              </n-button>
              <n-button v-if="state.authenticated" size="small" quaternary type="error" @click="confirmLogout">
                <template #icon><n-icon><LogOutOutline /></n-icon></template>
                退出登录
              </n-button>
              <n-button v-else size="small" type="primary" :loading="oauthLoading" @click="handleOAuthStart">
                <template #icon><n-icon><LogInOutline /></n-icon></template>
                Google OAuth2 登录
              </n-button>
            </n-space>
          </template>

          <n-space vertical :size="14">
            <n-alert v-if="oauthUrl" type="info" title="完成 Google 授权">
              <n-space vertical :size="8">
                <a :href="oauthUrl" target="_blank" rel="noopener noreferrer" style="word-break: break-all">
                  {{ oauthUrl }}
                </a>
                <n-input-group>
                  <n-input v-model:value="oauthCode" placeholder="粘贴 4/0A... Authorization Code" @keyup.enter="handleOAuthSubmit" />
                  <n-button type="primary" :loading="oauthLoading" @click="handleOAuthSubmit">提交</n-button>
                </n-input-group>
              </n-space>
            </n-alert>

            <n-data-table
              v-if="state.sessions_detail?.length"
              :columns="sessionColumns"
              :data="state.sessions_detail"
              size="small"
              :bordered="false"
            />
            <n-empty v-else description="当前没有活跃的 Colab GPU 会话（计费 0.00 CU/hr）" size="small" />
          </n-space>
        </n-card>
      </n-grid-item>
    </n-grid>

    <!-- Client Integration Snippets Modal -->
    <n-modal v-model:show="showSnippetModal" preset="card" title="独立 OpenAI API 接入示例" style="max-width: 680px; width: 92vw">
      <n-tabs type="line" animated>
        <n-tab-pane name="curl" tab="cURL">
          <n-space vertical>
            <pre class="snippet-pre mono">{{ curlSnippet }}</pre>
            <n-button size="small" secondary @click="copyText(curlSnippet, 'cURL 命令')">复制 cURL</n-button>
          </n-space>
        </n-tab-pane>
        <n-tab-pane name="python" tab="Python OpenAI SDK">
          <n-space vertical>
            <pre class="snippet-pre mono">{{ pythonSnippet }}</pre>
            <n-button size="small" secondary @click="copyText(pythonSnippet, 'Python SDK 代码')">复制 Python 代码</n-button>
          </n-space>
        </n-tab-pane>
        <n-tab-pane name="client" tab="Cherry Studio / Chatbox / OneAPI">
          <n-descriptions bordered :column="1" label-placement="left" size="small">
            <n-descriptions-item label="Base URL">
              <span class="mono">{{ apiBaseUrl }}</span>
            </n-descriptions-item>
            <n-descriptions-item label="API Key">
              <span class="mono">{{ form.api_key || '任意填写（当前未设鉴权）' }}</span>
            </n-descriptions-item>
            <n-descriptions-item label="Model ID">
              <span class="mono">local-model（或拉取 /v1/models 自动获取实际模型 ID）</span>
            </n-descriptions-item>
          </n-descriptions>
        </n-tab-pane>
      </n-tabs>
    </n-modal>
  </n-space>
</template>

<style scoped>
.snippet-pre {
  background: #0d1117;
  color: #e6edf3;
  padding: 12px 14px;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 12.5px;
  line-height: 1.5;
  margin: 0;
}
</style>
