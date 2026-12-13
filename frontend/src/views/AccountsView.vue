<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useDialog, useMessage } from 'naive-ui'
import {
  AddOutline,
  CreateOutline,
  FlashOutline,
  HardwareChipOutline,
  LogInOutline,
  LogOutOutline,
  PeopleOutline,
  RefreshOutline,
  StarOutline,
  TrashOutline,
  WalletOutline,
  WarningOutline,
} from '@vicons/ionicons5'
import { api, type ColabAccount } from '../api'
import {
  accounts,
  applySnapshot,
  authenticatedAccounts,
  busy,
  fetchStatus,
  gpuPresets,
  instances,
  state,
} from '../store'
import { locale, t } from '../i18n'

const message = useMessage()
const dialog = useDialog()

const refreshingAll = ref(false)
const cardBusyId = ref<string | null>(null)
const oauthUrls = reactive<Record<string, string>>({})
const oauthCodes = reactive<Record<string, string>>({})

const modalOpen = ref(false)
const editingAccount = ref<ColabAccount | null>(null)
const modalForm = reactive({
  name: '',
  email: '',
  note: '',
})

const totalBalance = computed<number | null>(() => {
  const bals = authenticatedAccounts.value
    .map((a) => a.runtime.cu_balance)
    .filter((v): v is number => v !== null && v !== undefined)
  if (!bals.length) return null
  return Number(bals.reduce((acc, v) => acc + v, 0).toFixed(2))
})

const totalRate = computed<number>(() =>
  Number(
    authenticatedAccounts.value
      .reduce((acc, a) => acc + (a.runtime.cu_rate || 0), 0)
      .toFixed(2)
  )
)

const totalActiveVms = computed<number>(() =>
  authenticatedAccounts.value.reduce((acc, a) => acc + (a.runtime.active_assignments || 0), 0)
)

function estDaysFor(bal: number | null, rate: number | null): string {
  const r = rate && rate > 0 ? rate : 2.73
  if (bal === null || bal === undefined) return '--'
  const days = (bal / (r * 8)).toFixed(1)
  return locale.value === 'zh' ? `${days} 天` : `${days} d`
}

function gpuKeysFor(acc: ColabAccount): string[] {
  const keys = new Set<string>([...Object.keys(gpuPresets.value), ...Object.keys(acc.runtime.gpu_availability || {})])
  return Array.from(keys)
}

function boundModelsFor(accId: string) {
  return instances.value.filter((i) => i.config.account_id === accId)
}

function openCreateModal() {
  editingAccount.value = null
  modalForm.name = ''
  modalForm.email = ''
  modalForm.note = ''
  modalOpen.value = true
}

function openEditModal(acc: ColabAccount) {
  editingAccount.value = acc
  modalForm.name = acc.name
  modalForm.email = acc.email
  modalForm.note = acc.note
  modalOpen.value = true
}

async function handleSaveAccount() {
  if (!modalForm.name.trim()) {
    message.warning(locale.value === 'zh' ? '请输入账号名称' : 'Account name is required')
    return
  }
  busy.value = true
  try {
    if (editingAccount.value) {
      const res = await api.updateAccount(editingAccount.value.id, {
        name: modalForm.name.trim(),
        email: modalForm.email.trim(),
        note: modalForm.note.trim(),
      })
      applySnapshot(res.snapshot, false)
      message.success(locale.value === 'zh' ? '账号信息已更新' : 'Account updated')
    } else {
      const res = await api.createAccount({
        name: modalForm.name.trim(),
        email: modalForm.email.trim(),
        note: modalForm.note.trim(),
      })
      applySnapshot(res.snapshot, false)
      message.success(
        locale.value === 'zh'
          ? `已添加账号「${res.account.name}」，请点击 OAuth2 登录完成授权`
          : `Created account "${res.account.name}". Click OAuth2 Login to sign in.`
      )
    }
    modalOpen.value = false
  } catch (err: any) {
    message.error(err.message || 'Save failed')
  } finally {
    busy.value = false
  }
}

async function handleRefreshAll() {
  refreshingAll.value = true
  try {
    await fetchStatus(true, false)
    message.success(locale.value === 'zh' ? '已刷新全部 Colab 账号额度与会话' : 'Refreshed all accounts')
  } catch (err: any) {
    message.error(err.message || 'Refresh failed')
  } finally {
    refreshingAll.value = false
  }
}

async function handleRefreshOne(acc: ColabAccount) {
  cardBusyId.value = acc.id
  try {
    applySnapshot(await api.refreshAccount(acc.id), false)
    message.success(locale.value === 'zh' ? `已刷新「${acc.name}」额度` : `Refreshed ${acc.name}`)
  } catch (err: any) {
    message.error(err.message || 'Refresh failed')
  } finally {
    cardBusyId.value = null
  }
}

async function handleCheckGpus(acc: ColabAccount) {
  cardBusyId.value = acc.id
  try {
    applySnapshot(await api.checkGpus(acc.id), false)
    message.success(locale.value === 'zh' ? `已检测「${acc.name}」可用 GPU` : `Checked GPUs for ${acc.name}`)
  } catch (err: any) {
    message.error(err.message || 'Check GPUs failed')
  } finally {
    cardBusyId.value = null
  }
}

async function handleSetDefault(acc: ColabAccount) {
  cardBusyId.value = acc.id
  try {
    const res = await api.updateAccount(acc.id, { set_default: true })
    applySnapshot(res.snapshot, false)
    message.success(locale.value === 'zh' ? `已将「${acc.name}」设为默认账号` : `Default account set to ${acc.name}`)
  } catch (err: any) {
    message.error(err.message || 'Set default failed')
  } finally {
    cardBusyId.value = null
  }
}

async function handleOAuthStart(acc: ColabAccount) {
  cardBusyId.value = acc.id
  try {
    const res = await api.oauthStart(acc.id)
    oauthUrls[acc.id] = res.oauth_url
    message.info(
      locale.value === 'zh'
        ? `已为「${acc.name}」生成授权链接，请用对应 Google 账号登录后粘贴授权码`
        : `OAuth URL generated for ${acc.name}`
    )
  } catch (err: any) {
    message.error(err.message || 'OAuth start failed')
  } finally {
    cardBusyId.value = null
  }
}

async function handleOAuthSubmit(acc: ColabAccount) {
  const code = (oauthCodes[acc.id] || '').trim()
  if (!code) return
  cardBusyId.value = acc.id
  try {
    const snap = await api.oauthSubmit(code, acc.id)
    applySnapshot(snap, false)
    oauthCodes[acc.id] = ''
    oauthUrls[acc.id] = ''
    message.success(
      locale.value === 'zh'
        ? `账号「${acc.name}」登录成功，已自动查询额度与可用 GPU！`
        : `Signed in ${acc.name}!`
    )
  } catch (err: any) {
    message.error(err.message || 'OAuth submit failed')
  } finally {
    cardBusyId.value = null
  }
}

function confirmLogout(acc: ColabAccount) {
  dialog.warning({
    title: locale.value === 'zh' ? `退出「${acc.name}」登录？` : `Sign out "${acc.name}"?`,
    content:
      locale.value === 'zh'
        ? '将清除该账号隔离目录中的 OAuth2 令牌并断开其绑定模型的本地隧道（不会销毁云端已有 VM）。'
        : 'Clears OAuth2 token for this account only and closes its local tunnels.',
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      cardBusyId.value = acc.id
      try {
        applySnapshot(await api.logout(acc.id), false)
        oauthUrls[acc.id] = ''
        message.success(locale.value === 'zh' ? `已退出「${acc.name}」` : `Signed out ${acc.name}`)
      } catch (err: any) {
        message.error(err.message || 'Logout failed')
      } finally {
        cardBusyId.value = null
      }
    },
  })
}

function confirmStopAccountSessions(acc: ColabAccount) {
  dialog.error({
    title: locale.value === 'zh' ? `清空「${acc.name}」下全部 GPU 会话？` : `Stop all VMs on "${acc.name}"?`,
    content:
      locale.value === 'zh'
        ? `将对账号「${acc.name}」执行 colab stop --all，立即释放该账号下的全部活跃 GPU 会话。`
        : `Runs colab stop --all for "${acc.name}" only.`,
    positiveText: t('common.confirm'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      cardBusyId.value = acc.id
      try {
        applySnapshot(await api.stopAllSessions(acc.id), false)
        message.success(locale.value === 'zh' ? `已清空「${acc.name}」全部会话` : `Stopped all VMs for ${acc.name}`)
      } catch (err: any) {
        message.error(err.message || 'Stop failed')
      } finally {
        cardBusyId.value = null
      }
    },
  })
}

function confirmDelete(acc: ColabAccount) {
  dialog.error({
    title: locale.value === 'zh' ? `删除 Colab 账号「${acc.name}」？` : `Delete account "${acc.name}"?`,
    content:
      locale.value === 'zh'
        ? '将移除此账号配置及其隔离凭证目录（不会删除模型或已有主账号 /data/home）。若仍有模型绑定该账号，请先在部署页切换绑定。'
        : 'Removes this account profile and its isolated credential directory.',
    positiveText: t('common.delete'),
    negativeText: t('common.cancel'),
    onPositiveClick: async () => {
      cardBusyId.value = acc.id
      try {
        applySnapshot(await api.deleteAccount(acc.id), false)
        message.success(locale.value === 'zh' ? `已删除账号「${acc.name}」` : `Deleted ${acc.name}`)
      } catch (err: any) {
        message.error(err.message || 'Delete failed')
      } finally {
        cardBusyId.value = null
      }
    },
  })
}

function effectiveOauthUrl(acc: ColabAccount): string {
  return oauthUrls[acc.id] || (acc.runtime.oauth_pending ? acc.runtime.oauth_url : '')
}
</script>

<template>
  <n-space vertical :size="16" v-if="state">
    <!-- KPI Summary Across All Accounts -->
    <n-grid cols="1 s:2 l:4" responsive="screen" :x-gap="16" :y-gap="16">
      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('accounts.kpiLoggedIn') }}</span>
            <div class="dash-kpi-icon blue">
              <n-icon :size="18"><PeopleOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">{{ authenticatedAccounts.length }} / {{ accounts.length }}</div>
          <div class="dash-kpi-sub">
            {{ t('accounts.kpiLoggedInSub', { auth: authenticatedAccounts.length, total: accounts.length }) }}
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('accounts.kpiTotalBalance') }}</span>
            <div class="dash-kpi-icon emerald">
              <n-icon :size="18"><WalletOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ totalBalance !== null ? totalBalance.toFixed(2) : '--' }}</span>
            <span v-if="totalBalance !== null" class="dash-kpi-unit">CU</span>
          </div>
          <div class="dash-kpi-sub">{{ t('accounts.kpiTotalBalanceSub') }}</div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('accounts.kpiTotalRate') }}</span>
            <div class="dash-kpi-icon amber">
              <n-icon :size="18"><FlashOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">
            <span>{{ totalRate.toFixed(2) }}</span>
            <span class="dash-kpi-unit">{{ t('common.cuPerHr') }}</span>
          </div>
          <div class="dash-kpi-sub">
            {{ locale === 'zh' ? `按每天 8h 预计可用 ${estDaysFor(totalBalance, totalRate)}` : `Est. at 8h/d: ${estDaysFor(totalBalance, totalRate)}` }}
          </div>
        </div>
      </n-grid-item>

      <n-grid-item>
        <div class="dash-kpi">
          <div class="dash-kpi-top">
            <span class="dash-kpi-label">{{ t('accounts.kpiActiveVms') }}</span>
            <div class="dash-kpi-icon violet">
              <n-icon :size="18"><HardwareChipOutline /></n-icon>
            </div>
          </div>
          <div class="dash-kpi-value">{{ totalActiveVms }}</div>
          <div class="dash-kpi-sub">{{ t('accounts.kpiActiveVmsSub') }}</div>
        </div>
      </n-grid-item>
    </n-grid>

    <!-- Main Account Management Card -->
    <n-card :title="t('accounts.title')" size="medium">
      <template #header-extra>
        <n-space :size="8" wrap>
          <n-button size="small" secondary :loading="refreshingAll" @click="handleRefreshAll">
            <template #icon><n-icon><RefreshOutline /></n-icon></template>
            {{ t('accounts.refreshAll') }}
          </n-button>
          <n-button size="small" type="primary" @click="openCreateModal">
            <template #icon><n-icon><AddOutline /></n-icon></template>
            {{ t('accounts.addBtn') }}
          </n-button>
        </n-space>
      </template>

      <n-space vertical :size="14">
        <n-alert type="info" :show-icon="false" style="font-size: 12.5px">
          {{ t('accounts.isolationTip') }}
        </n-alert>

        <n-grid cols="1 m:2 xl:3" responsive="screen" :x-gap="14" :y-gap="14">
          <n-grid-item v-for="acc in accounts" :key="acc.id">
            <div class="acc-card" :class="{ authed: acc.runtime.authenticated }">
              <div class="acc-head">
                <div class="acc-title-wrap">
                  <span class="acc-title">{{ acc.name }}</span>
                  <n-tag v-if="acc.is_default" type="primary" size="tiny" round :bordered="false">
                    {{ t('accounts.defaultBadge') }}
                  </n-tag>
                </div>
                <n-tag :type="acc.runtime.authenticated ? 'success' : 'default'" size="small" round>
                  {{ acc.runtime.authenticated ? t('accounts.authed') : t('accounts.unauthed') }}
                </n-tag>
              </div>

              <div class="acc-sub">
                <span v-if="acc.email" class="mono">{{ acc.email }}</span>
                <span v-else class="mono" style="opacity: 0.55">ID: {{ acc.id }}</span>
                <span v-if="acc.note" style="opacity: 0.72"> · {{ acc.note }}</span>
              </div>

              <!-- Quota & Usage Strip -->
              <div class="acc-metrics">
                <div class="acc-metric">
                  <div class="acc-metric-label">{{ t('accounts.balance') }}</div>
                  <div class="acc-metric-val">
                    {{ acc.runtime.cu_balance !== null && acc.runtime.cu_balance !== undefined ? `${acc.runtime.cu_balance.toFixed(2)} CU` : '--' }}
                  </div>
                </div>
                <div class="acc-metric">
                  <div class="acc-metric-label">{{ t('accounts.rate') }}</div>
                  <div class="acc-metric-val tabular">
                    {{
                      acc.runtime.cu_rate !== null && acc.runtime.cu_rate !== undefined
                        ? `${acc.runtime.cu_rate.toFixed(2)} ${t('common.cuPerHr')}`
                        : '--'
                    }}
                  </div>
                </div>
                <div class="acc-metric">
                  <div class="acc-metric-label">{{ t('accounts.activeVms') }}</div>
                  <div class="acc-metric-val">{{ acc.runtime.active_assignments }}</div>
                </div>
                <div class="acc-metric">
                  <div class="acc-metric-label">{{ t('accounts.boundModels') }}</div>
                  <div class="acc-metric-val">{{ boundModelsFor(acc.id).length }}</div>
                </div>
              </div>

              <!-- Eligible GPUs -->
              <div class="acc-section">
                <div class="acc-section-label">
                  {{ t('accounts.eligibleGpus') }}
                  <span v-if="acc.runtime.cu_balance !== null" style="opacity: 0.65">
                    · {{ locale === 'zh' ? `每天 8h 约可用 ${estDaysFor(acc.runtime.cu_balance, acc.runtime.cu_rate)}` : `~${estDaysFor(acc.runtime.cu_balance, acc.runtime.cu_rate)} at 8h/d` }}
                  </span>
                </div>
                <n-space :size="6" wrap>
                  <n-tag
                    v-for="gk in gpuKeysFor(acc)"
                    :key="gk"
                    size="tiny"
                    round
                    :type="acc.runtime.gpu_availability?.[gk]?.available ? 'success' : 'default'"
                    :bordered="false"
                    :style="acc.runtime.gpu_availability?.[gk]?.available ? '' : 'opacity: 0.45'"
                    :title="acc.runtime.gpu_availability?.[gk]?.reason || ''"
                  >
                    {{ gk }}
                  </n-tag>
                </n-space>
              </div>

              <!-- Active Sessions on this Account -->
              <div v-if="acc.runtime.sessions_detail?.length" class="acc-section">
                <div class="acc-section-label">{{ t('accounts.activeSessions') }}</div>
                <n-space :size="6" wrap>
                  <n-tag
                    v-for="s in acc.runtime.sessions_detail"
                    :key="s.name"
                    size="tiny"
                    type="info"
                  >
                    {{ s.name }} ({{ s.hardware || '--' }})
                  </n-tag>
                </n-space>
              </div>

              <!-- Error banner -->
              <n-alert
                v-if="acc.runtime.last_error"
                type="error"
                :show-icon="false"
                style="padding: 6px 10px; font-size: 12px"
              >
                {{ acc.runtime.last_error }}
              </n-alert>

              <!-- Inline OAuth2 Login Box -->
              <n-alert v-if="effectiveOauthUrl(acc)" type="info" :title="t('overview.oauthTitle')" style="padding: 8px 10px">
                <n-space vertical :size="8">
                  <a
                    :href="effectiveOauthUrl(acc)"
                    target="_blank"
                    rel="noopener noreferrer"
                    style="word-break: break-all; font-size: 12px"
                  >
                    {{ effectiveOauthUrl(acc) }}
                  </a>
                  <n-input-group>
                    <n-input
                      v-model:value="oauthCodes[acc.id]"
                      size="small"
                      :placeholder="t('overview.oauthPlaceholder')"
                      @keyup.enter="handleOAuthSubmit(acc)"
                    />
                    <n-button
                      size="small"
                      type="primary"
                      :loading="cardBusyId === acc.id"
                      @click="handleOAuthSubmit(acc)"
                    >
                      {{ t('overview.oauthSubmit') }}
                    </n-button>
                  </n-input-group>
                </n-space>
              </n-alert>

              <!-- Actions -->
              <div class="acc-actions">
                <n-button
                  size="tiny"
                  :type="acc.runtime.authenticated ? 'default' : 'primary'"
                  :secondary="acc.runtime.authenticated"
                  :loading="cardBusyId === acc.id"
                  @click="handleOAuthStart(acc)"
                >
                  <template #icon><n-icon><LogInOutline /></n-icon></template>
                  {{ acc.runtime.authenticated ? t('accounts.btnRelogin') : t('accounts.btnLogin') }}
                </n-button>

                <n-button
                  size="tiny"
                  secondary
                  :loading="cardBusyId === acc.id"
                  @click="handleRefreshOne(acc)"
                >
                  <template #icon><n-icon><RefreshOutline /></n-icon></template>
                  {{ t('accounts.btnRefresh') }}
                </n-button>

                <n-button
                  v-if="acc.runtime.authenticated"
                  size="tiny"
                  secondary
                  :loading="cardBusyId === acc.id"
                  @click="handleCheckGpus(acc)"
                >
                  <template #icon><n-icon><HardwareChipOutline /></n-icon></template>
                  {{ t('accounts.btnCheckGpus') }}
                </n-button>

                <n-button
                  v-if="!acc.is_default"
                  size="tiny"
                  secondary
                  :loading="cardBusyId === acc.id"
                  @click="handleSetDefault(acc)"
                >
                  <template #icon><n-icon><StarOutline /></n-icon></template>
                  {{ t('accounts.setDefault') }}
                </n-button>

                <n-button size="tiny" secondary @click="openEditModal(acc)">
                  <template #icon><n-icon><CreateOutline /></n-icon></template>
                  {{ t('common.edit') }}
                </n-button>

                <n-button
                  v-if="acc.runtime.authenticated && acc.runtime.active_assignments > 0"
                  size="tiny"
                  type="warning"
                  secondary
                  :loading="cardBusyId === acc.id"
                  @click="confirmStopAccountSessions(acc)"
                >
                  <template #icon><n-icon><WarningOutline /></n-icon></template>
                  {{ t('accounts.btnStopAll') }}
                </n-button>

                <n-button
                  v-if="acc.runtime.authenticated"
                  size="tiny"
                  type="error"
                  quaternary
                  :loading="cardBusyId === acc.id"
                  @click="confirmLogout(acc)"
                >
                  <template #icon><n-icon><LogOutOutline /></n-icon></template>
                  {{ t('overview.logout') }}
                </n-button>

                <n-button
                  v-if="accounts.length > 1"
                  size="tiny"
                  type="error"
                  quaternary
                  :loading="cardBusyId === acc.id"
                  @click="confirmDelete(acc)"
                >
                  <template #icon><n-icon><TrashOutline /></n-icon></template>
                  {{ t('common.delete') }}
                </n-button>
              </div>
            </div>
          </n-grid-item>
        </n-grid>
      </n-space>
    </n-card>

    <!-- Create / Edit Account Modal -->
    <n-modal
      v-model:show="modalOpen"
      preset="card"
      :title="editingAccount ? t('accounts.modalEdit') : t('accounts.modalCreate')"
      style="max-width: 480px; width: 92vw"
    >
      <n-form label-placement="top">
        <n-form-item :label="t('accounts.fieldName')" required>
          <n-input v-model:value="modalForm.name" :placeholder="t('accounts.fieldNamePh')" />
        </n-form-item>
        <n-form-item :label="t('accounts.fieldEmail')">
          <n-input v-model:value="modalForm.email" placeholder="example@gmail.com" />
        </n-form-item>
        <n-form-item :label="t('accounts.fieldNote')">
          <n-input v-model:value="modalForm.note" placeholder="Colab Pro+ / Pay-as-you-go" />
        </n-form-item>
      </n-form>
      <template #footer>
        <n-space justify="end">
          <n-button @click="modalOpen = false">{{ t('common.cancel') }}</n-button>
          <n-button type="primary" :loading="busy" @click="handleSaveAccount">
            {{ editingAccount ? t('common.save') : t('common.create') }}
          </n-button>
        </n-space>
      </template>
    </n-modal>
  </n-space>
</template>

<style scoped>
.acc-card {
  border: 1px solid rgba(128, 128, 128, 0.24);
  border-radius: 12px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.acc-card.authed {
  border-color: rgba(24, 160, 88, 0.45);
}

.acc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.acc-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.acc-title {
  font-weight: 700;
  font-size: 15px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.acc-sub {
  font-size: 12px;
  opacity: 0.78;
  word-break: break-all;
}

.acc-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: rgba(128, 128, 128, 0.08);
}

.acc-metric-label {
  font-size: 11px;
  opacity: 0.65;
}

.acc-metric-val {
  font-size: 13.5px;
  font-weight: 700;
  margin-top: 2px;
}

.acc-section {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.acc-section-label {
  font-size: 11.5px;
  opacity: 0.7;
}

.acc-actions {
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px solid rgba(128, 128, 128, 0.14);
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
