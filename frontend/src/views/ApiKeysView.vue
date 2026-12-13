<script setup lang="ts">
import { computed, h, reactive, ref } from 'vue'
import { NButton, NIcon, NSpace, NSwitch, NTag, useDialog, useMessage, type DataTableColumns } from 'naive-ui'
import {
  AddOutline,
  CopyOutline,
  CreateOutline,
  EyeOffOutline,
  EyeOutline,
  KeyOutline,
  PulseOutline,
  RefreshOutline,
  TrashOutline,
} from '@vicons/ionicons5'
import { api, type ApiKeyRecord } from '../api'
import { apiBaseUrl, apiKeys, fetchStatus, instances, requireApiKey } from '../store'
import { locale, t } from '../i18n'

const message = useMessage()
const dialog = useDialog()

const saving = ref(false)
const revealedIds = ref<Record<string, boolean>>({})
const modalOpen = ref(false)
const editingKeyId = ref<string | null>(null)

const keyForm = reactive({
  name: '',
  key: '',
  enabled: true,
  allowed_models: [] as string[],
  note: '',
})

const snippetKeyVal = ref<string>('')
const snippetModelVal = ref<string>('')

const enabledKeys = computed(() => apiKeys.value.filter((k) => k.enabled))
const totalKeyCalls = computed(() => apiKeys.value.reduce((acc, k) => acc + (k.request_count || 0), 0))

const modelSelectOptions = computed(() =>
  instances.value.map((i) => ({
    label: `${i.name} (${i.model_alias})`,
    value: i.model_alias,
  }))
)

const keySelectOptions = computed(() =>
  enabledKeys.value.map((k) => ({
    label: `${k.name} (${k.key.slice(0, 12)}...)`,
    value: k.key,
  }))
)

const activeSnippetKey = computed(() => snippetKeyVal.value || enabledKeys.value[0]?.key || 'sk-colab-...')
const activeSnippetModel = computed(() => snippetModelVal.value || instances.value[0]?.model_alias || 'local-model')

const curlCode = computed(
  () => `curl ${apiBaseUrl.value}/chat/completions \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer ${activeSnippetKey.value}" \\
  -d '{
    "model": "${activeSnippetModel.value}",
    "messages": [{"role": "user", "content": "Hello!"}],
    "max_tokens": 512
  }'`
)

const pythonCode = computed(
  () => `from openai import OpenAI

client = OpenAI(
    base_url="${apiBaseUrl.value}",
    api_key="${activeSnippetKey.value}",
)
resp = client.chat.completions.create(
    model="${activeSnippetModel.value}",
    messages=[{"role": "user", "content": "Hello!"}],
)
print(resp.choices[0].message.content)`
)

function maskKey(val: string): string {
  if (val.length <= 12) return '••••••••'
  return `${val.slice(0, 10)}••••••••${val.slice(-4)}`
}

function toggleReveal(id: string) {
  revealedIds.value = { ...revealedIds.value, [id]: !revealedIds.value[id] }
}

async function copyText(val: string, label: string) {
  try {
    await navigator.clipboard.writeText(val)
    message.success(t('common.copied', { label }))
  } catch {
    message.info(val)
  }
}

function openCreateModal() {
  editingKeyId.value = null
  keyForm.name = ''
  keyForm.key = ''
  keyForm.enabled = true
  keyForm.allowed_models = []
  keyForm.note = ''
  modalOpen.value = true
}

function openEditModal(row: ApiKeyRecord) {
  editingKeyId.value = row.id
  keyForm.name = row.name
  keyForm.key = row.key
  keyForm.enabled = row.enabled
  keyForm.allowed_models = [...(row.allowed_models || [])]
  keyForm.note = row.note || ''
  modalOpen.value = true
}

async function handleToggleAuth(val: boolean) {
  saving.value = true
  try {
    await api.setRequireApiKey(val)
    await fetchStatus(false, false)
    message.success(
      val
        ? locale.value === 'zh'
          ? '已开启 OpenAI API 鉴权'
          : 'API Key auth enabled'
        : locale.value === 'zh'
          ? '已关闭 OpenAI API 鉴权'
          : 'API Key auth disabled'
    )
  } catch (err: any) {
    message.error(err.message || 'Failed')
  } finally {
    saving.value = false
  }
}

async function handleSubmitModal() {
  if (!keyForm.name.trim()) {
    message.warning(locale.value === 'zh' ? '请填写 API Key 名称' : 'Key name is required')
    return
  }
  saving.value = true
  try {
    if (editingKeyId.value) {
      await api.updateApiKey(editingKeyId.value, {
        name: keyForm.name.trim(),
        key: keyForm.key.trim() || undefined,
        enabled: keyForm.enabled,
        allowed_models: keyForm.allowed_models,
        note: keyForm.note.trim(),
      })
      message.success(locale.value === 'zh' ? 'API Key 已更新' : 'API Key updated')
    } else {
      const res = await api.createApiKey({
        name: keyForm.name.trim(),
        key: keyForm.key.trim(),
        enabled: keyForm.enabled,
        allowed_models: keyForm.allowed_models,
        note: keyForm.note.trim(),
      })
      if (res.key?.id) {
        revealedIds.value = { ...revealedIds.value, [res.key.id]: true }
      }
      message.success(locale.value === 'zh' ? 'API Key 已创建' : 'API Key created')
    }
    modalOpen.value = false
    await fetchStatus(false, false)
  } catch (err: any) {
    message.error(err.message || 'Save failed')
  } finally {
    saving.value = false
  }
}

async function handleToggleRowEnabled(row: ApiKeyRecord, enabled: boolean) {
  try {
    await api.updateApiKey(row.id, { enabled })
    await fetchStatus(false, false)
  } catch (err: any) {
    message.error(err.message || 'Update failed')
  }
}

function confirmRegenerate(row: ApiKeyRecord) {
  dialog.warning({
    title: locale.value === 'zh' ? `重置「${row.name}」的密钥？` : `Regenerate secret for "${row.name}"?`,
    content:
      locale.value === 'zh'
        ? '重置后旧密钥将立即失效，使用旧密钥的客户端需要更新为新密钥。'
        : 'The old secret will be invalidated immediately.',
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      try {
        await api.updateApiKey(row.id, { regenerate: true })
        revealedIds.value = { ...revealedIds.value, [row.id]: true }
        await fetchStatus(false, false)
        message.success(locale.value === 'zh' ? '已生成新密钥' : 'Secret regenerated')
      } catch (err: any) {
        message.error(err.message || 'Regenerate failed')
      }
    },
  })
}

function confirmDelete(row: ApiKeyRecord) {
  dialog.error({
    title: locale.value === 'zh' ? `删除 API Key「${row.name}」？` : `Delete API Key "${row.name}"?`,
    content:
      locale.value === 'zh'
        ? '删除后不可恢复，使用该密钥的所有客户端调用将返回 401。'
        : 'This action cannot be undone. Clients using this key will receive HTTP 401.',
    positiveText: t('common.delete'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      try {
        await api.deleteApiKey(row.id)
        await fetchStatus(false, false)
        message.success(locale.value === 'zh' ? '已删除 API Key' : 'API Key deleted')
      } catch (err: any) {
        message.error(err.message || 'Delete failed')
      }
    },
  })
}

const columns = computed<DataTableColumns<ApiKeyRecord>>(() => [
  {
    title: t('keys.colName'),
    key: 'name',
    width: 190,
    render: (row) =>
      h('div', {}, [
        h('div', { style: 'font-weight: 600' }, row.name),
        row.note ? h('div', { style: 'font-size: 11.5px; opacity: 0.65' }, row.note) : null,
      ]),
  },
  {
    title: t('keys.colKey'),
    key: 'key',
    minWidth: 260,
    render: (row) => {
      const shown = Boolean(revealedIds.value[row.id])
      return h(NSpace, { align: 'center', size: 6 }, () => [
        h('code', { class: 'mono', style: 'font-size: 12px' }, shown ? row.key : maskKey(row.key)),
        h(
          NButton,
          { size: 'tiny', quaternary: true, circle: true, onClick: () => toggleReveal(row.id) },
          { icon: () => h(NIcon, null, { default: () => h(shown ? EyeOffOutline : EyeOutline) }) }
        ),
        h(
          NButton,
          { size: 'tiny', quaternary: true, circle: true, onClick: () => copyText(row.key, row.name) },
          { icon: () => h(NIcon, null, { default: () => h(CopyOutline) }) }
        ),
      ])
    },
  },
  {
    title: t('keys.colModels'),
    key: 'allowed_models',
    width: 200,
    render: (row) => {
      if (!row.allowed_models?.length) {
        return h(NTag, { type: 'success', size: 'small', bordered: false }, { default: () => t('common.allModels') })
      }
      return h(
        NSpace,
        { size: 4, wrap: true },
        () => row.allowed_models.map((m) => h(NTag, { size: 'small', type: 'info', bordered: false }, { default: () => m }))
      )
    },
  },
  {
    title: t('keys.colStatus'),
    key: 'enabled',
    width: 90,
    render: (row) =>
      h(NSwitch, {
        size: 'small',
        value: row.enabled,
        onUpdateValue: (v: boolean) => handleToggleRowEnabled(row, v),
      }),
  },
  {
    title: t('keys.colUsage'),
    key: 'usage',
    width: 170,
    render: (row) =>
      h('div', { style: 'font-size: 12px', class: 'tabular' }, [
        h('div', {}, t('common.calls', { n: row.request_count || 0 })),
        h('div', { style: 'opacity: 0.6' }, row.last_used_at || '--'),
      ]),
  },
  {
    title: t('keys.colActions'),
    key: 'actions',
    width: 165,
    render: (row) =>
      h(NSpace, { size: 6 }, () => [
        h(
          NButton,
          { size: 'tiny', secondary: true, onClick: () => openEditModal(row) },
          {
            icon: () => h(NIcon, null, { default: () => h(CreateOutline) }),
            default: () => t('common.edit'),
          }
        ),
        h(
          NButton,
          { size: 'tiny', secondary: true, title: t('keys.regenerate'), onClick: () => confirmRegenerate(row) },
          { icon: () => h(NIcon, null, { default: () => h(RefreshOutline) }) }
        ),
        h(
          NButton,
          { size: 'tiny', type: 'error', secondary: true, onClick: () => confirmDelete(row) },
          { icon: () => h(NIcon, null, { default: () => h(TrashOutline) }) }
        ),
      ]),
  },
])
</script>

<template>
  <n-space vertical :size="16">
    <!-- Auth Switch & KPIs -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="16" :y-gap="16">
      <n-grid-item :span="2">
        <div class="dash-kpi">
          <n-space align="center" justify="space-between" style="height: 100%">
            <div>
              <div style="font-weight: 700; font-size: 14.5px; margin-bottom: 6px">{{ t('keys.authSwitch') }}</div>
              <n-text depth="3" style="font-size: 12.5px">
                {{ requireApiKey ? t('keys.authOnDesc') : t('keys.authOffDesc') }}
              </n-text>
            </div>
            <n-switch :value="requireApiKey" :loading="saving" @update:value="handleToggleAuth" />
          </n-space>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('keys.activeKeys') }}</span>
            <div class="dash-kpi-icon blue">
              <n-icon :size="18"><KeyOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">{{ enabledKeys.length }} / {{ apiKeys.length }}</div>
          <div class="dash-kpi-sub">{{ t('keys.totalKeys') }}：{{ apiKeys.length }}</div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('keys.totalCalls') }}</span>
            <div class="dash-kpi-icon violet">
              <n-icon :size="18"><PulseOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ totalKeyCalls }}</span>
            <span class="dash-kpi-unit">{{ locale === 'zh' ? '次' : 'calls' }}</span>
          </div>
          <div class="dash-kpi-sub">{{ requireApiKey ? t('common.enabled') : t('common.disabled') }}</div>
        </div>
      </n-grid-item>
    </n-grid>

    <!-- Keys Table -->
    <n-card :title="t('keys.title')" size="medium">
      <template #header-extra>
        <n-button type="primary" size="small" @click="openCreateModal">
          <template #icon><n-icon><AddOutline /></n-icon></template>
          {{ t('keys.createBtn') }}
        </n-button>
      </template>

      <n-data-table
        v-if="apiKeys.length"
        :columns="columns"
        :data="apiKeys"
        :row-key="(r: ApiKeyRecord) => r.id"
        size="small"
        :bordered="false"
        :scroll-x="880"
      />
      <n-empty v-else :description="t('keys.empty')" style="padding: 32px 0" />
    </n-card>

    <!-- Interactive Snippet Builder -->
    <n-card :title="t('keys.snippetTitle')" size="medium">
      <n-space vertical :size="12">
        <n-grid cols="1 s:2" responsive="screen" :x-gap="12" :y-gap="8">
          <n-grid-item>
            <n-select v-model:value="snippetKeyVal" :options="keySelectOptions" size="small" clearable :placeholder="t('keys.selectKey')" />
          </n-grid-item>
          <n-grid-item>
            <n-select v-model:value="snippetModelVal" :options="modelSelectOptions" size="small" clearable :placeholder="t('keys.selectModel')" />
          </n-grid-item>
        </n-grid>

        <n-tabs type="line" animated>
          <n-tab-pane name="curl" tab="cURL">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ curlCode }}</pre>
              <n-button size="small" secondary @click="copyText(curlCode, 'cURL')">{{ t('common.copy') }} cURL</n-button>
            </n-space>
          </n-tab-pane>
          <n-tab-pane name="python" tab="Python OpenAI SDK">
            <n-space vertical>
              <pre class="snippet-pre mono">{{ pythonCode }}</pre>
              <n-button size="small" secondary @click="copyText(pythonCode, 'Python')">{{ t('common.copy') }} Python</n-button>
            </n-space>
          </n-tab-pane>
        </n-tabs>
      </n-space>
    </n-card>

    <!-- Create / Edit Modal -->
    <n-modal
      v-model:show="modalOpen"
      preset="card"
      :title="editingKeyId ? t('keys.modalEdit') : t('keys.modalCreate')"
      style="max-width: 540px; width: 92vw"
    >
      <n-form label-placement="top">
        <n-form-item :label="t('keys.fieldName')" required>
          <n-input v-model:value="keyForm.name" :placeholder="t('keys.fieldNamePh')" />
        </n-form-item>

        <n-form-item :label="t('keys.fieldKey')">
          <n-input v-model:value="keyForm.key" placeholder="sk-colab-..." />
        </n-form-item>

        <n-form-item :label="t('keys.fieldModels')">
          <n-select
            v-model:value="keyForm.allowed_models"
            :options="modelSelectOptions"
            multiple
            clearable
            :placeholder="t('common.allModels')"
          />
        </n-form-item>

        <n-form-item :label="t('keys.fieldNote')">
          <n-input v-model:value="keyForm.note" placeholder="..." />
        </n-form-item>

        <n-form-item>
          <n-space align="center">
            <n-switch v-model:value="keyForm.enabled" />
            <span>{{ t('keys.fieldEnabled') }}</span>
          </n-space>
        </n-form-item>
      </n-form>

      <template #footer>
        <n-space justify="end">
          <n-button @click="modalOpen = false">{{ t('common.cancel') }}</n-button>
          <n-button type="primary" :loading="saving" @click="handleSubmitModal">
            {{ editingKeyId ? t('common.save') : t('common.create') }}
          </n-button>
        </n-space>
      </template>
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
