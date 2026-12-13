<script setup lang="ts">
import { computed, watchEffect } from 'vue'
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

watchEffect(() => {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = isDark.value ? 'dark' : 'light'
  }
})

const theme = computed(() => (isDark.value ? darkTheme : null))
const naiveLocale = computed(() => (locale.value === 'zh' ? zhCN : enUS))
const naiveDateLocale = computed(() => (locale.value === 'zh' ? dateZhCN : dateEnUS))

const themeOverrides = computed<GlobalThemeOverrides>(() => {
  const dark = isDark.value
  return {
    common: {
      fontFamily:
        "'Inter', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei', sans-serif",
      fontFamilyMono:
        "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
      primaryColor: dark ? '#6366f1' : '#18181b',
      primaryColorHover: dark ? '#818cf8' : '#27272a',
      primaryColorPressed: dark ? '#4f46e5' : '#09090b',
      primaryColorSuppl: dark ? '#818cf8' : '#3f3f46',
      infoColor: '#6366f1',
      infoColorHover: '#818cf8',
      successColor: '#10b981',
      warningColor: '#f59e0b',
      errorColor: '#ef4444',
      borderRadius: '8px',
      borderRadiusSmall: '6px',
      bodyColor: dark ? '#09090b' : '#fafafa',
      cardColor: dark ? '#111114' : '#ffffff',
      modalColor: dark ? '#141417' : '#ffffff',
      popoverColor: dark ? '#18181b' : '#ffffff',
      tableColor: dark ? '#111114' : '#ffffff',
      inputColor: dark ? '#141417' : '#ffffff',
      borderColor: dark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(9, 9, 11, 0.09)',
      dividerColor: dark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(9, 9, 11, 0.08)',
      textColorBase: dark ? '#fafafa' : '#09090b',
      textColor1: dark ? '#fafafa' : '#09090b',
      textColor2: dark ? '#d4d4d8' : '#3f3f46',
      textColor3: dark ? '#71717a' : '#71717a',
    },
    Button: {
      fontWeight: '500',
      fontWeightStrong: '600',
      borderRadiusMedium: '8px',
      borderRadiusSmall: '7px',
      borderRadiusTiny: '6px',
      colorSecondary: dark ? 'rgba(255, 255, 255, 0.06)' : '#f4f4f5',
      colorSecondaryHover: dark ? 'rgba(255, 255, 255, 0.11)' : '#e4e4e7',
      colorSecondaryPressed: dark ? 'rgba(255, 255, 255, 0.15)' : '#d4d4d8',
      textColorPrimary: '#ffffff',
      textColorHoverPrimary: '#ffffff',
      textColorPressedPrimary: '#ffffff',
    },
    Card: {
      borderRadius: '12px',
      paddingMedium: '18px 20px',
      paddingSmall: '14px 16px',
      titleFontSizeMedium: '14px',
      titleFontWeight: '600',
      borderColor: dark ? 'rgba(255, 255, 255, 0.08)' : 'rgba(9, 9, 11, 0.08)',
    },
    DataTable: {
      borderRadius: '10px',
      thColor: dark ? '#141417' : '#fafafa',
      thTextColor: dark ? '#a1a1aa' : '#52525b',
      thFontWeight: '500',
      tdColor: 'transparent',
      tdColorHover: dark ? 'rgba(255, 255, 255, 0.03)' : 'rgba(9, 9, 11, 0.025)',
      borderColor: dark ? 'rgba(255, 255, 255, 0.06)' : 'rgba(9, 9, 11, 0.06)',
    },
    Input: {
      borderRadius: '8px',
      border: dark ? '1px solid rgba(255, 255, 255, 0.1)' : '1px solid rgba(9, 9, 11, 0.12)',
      borderHover: dark ? '1px solid rgba(255, 255, 255, 0.22)' : '1px solid rgba(9, 9, 11, 0.28)',
      borderFocus: dark ? '1px solid #6366f1' : '1px solid #18181b',
    },
    Select: {
      peers: {
        InternalSelection: {
          borderRadius: '8px',
        },
      },
    },
    Tag: {
      borderRadius: '6px',
    },
    Alert: {
      borderRadius: '10px',
    },
    Modal: {
      borderRadius: '14px',
    },
    Drawer: {
      color: dark ? '#111114' : '#ffffff',
    },
  }
})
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
