<script setup lang="ts">
import { computed } from 'vue'
import {
  darkTheme,
  dateEnUS,
  dateZhCN,
  enUS,
  zhCN,
  type GlobalThemeOverrides,
} from 'naive-ui'
import LayoutShell from './components/LayoutShell.vue'
import { isDark } from './store'
import { locale } from './i18n'

const theme = computed(() => (isDark.value ? darkTheme : null))
const naiveLocale = computed(() => (locale.value === 'zh' ? zhCN : enUS))
const naiveDateLocale = computed(() => (locale.value === 'zh' ? dateZhCN : dateEnUS))

const themeOverrides = computed<GlobalThemeOverrides>(() => ({
  common: {
    primaryColor: '#2563eb',
    primaryColorHover: '#3b82f6',
    primaryColorPressed: '#1d4ed8',
    primaryColorSuppl: '#3b82f6',
    borderRadius: '10px',
    borderRadiusSmall: '7px',
    bodyColor: isDark.value ? '#0b0f17' : '#f4f6fa',
    cardColor: isDark.value ? '#121826' : '#ffffff',
    modalColor: isDark.value ? '#141b2b' : '#ffffff',
    popoverColor: isDark.value ? '#172033' : '#ffffff',
  },
  Card: {
    borderRadius: '14px',
    paddingMedium: '18px 20px',
    paddingSmall: '14px 16px',
    borderColor: isDark.value ? 'rgba(148, 163, 184, 0.14)' : 'rgba(15, 23, 42, 0.08)',
  },
  Layout: {
    siderColor: isDark.value ? '#0f1420' : '#ffffff',
    headerColor: isDark.value ? '#0f1420' : '#ffffff',
    color: isDark.value ? '#0b0f17' : '#f4f6fa',
    siderBorderColor: isDark.value ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.08)',
    headerBorderColor: isDark.value ? 'rgba(148, 163, 184, 0.12)' : 'rgba(15, 23, 42, 0.08)',
  },
  DataTable: {
    borderRadius: '10px',
    thColor: isDark.value ? 'rgba(148, 163, 184, 0.06)' : '#f8fafc',
  },
}))
</script>

<template>
  <n-config-provider
    :theme="theme"
    :theme-overrides="themeOverrides"
    :locale="naiveLocale"
    :date-locale="naiveDateLocale"
  >
    <n-global-style />
    <n-dialog-provider>
      <n-notification-provider>
        <n-message-provider>
          <LayoutShell />
        </n-message-provider>
      </n-notification-provider>
    </n-dialog-provider>
  </n-config-provider>
</template>
