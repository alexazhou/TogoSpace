<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { getSystemStatus } from '../../api';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { teams } from '../../teamStore';
import { displayName } from '../../utils';
import { getAgentAvatarUrl } from '../../avatar';

/**
 * 设置页骨架（#479）：只展示真实可读的运行时信息，配置项由后续单接。
 * 语言来自 i18n 实例（与 PC 同一个），团队来自 teamStore。
 */
const { t, locale } = useI18n();
const { teamId } = useMobileRuntime();

const teamName = computed(() => {
  const team = teams.value.find((item) => item.id === teamId.value) ?? null;
  return team ? displayName(team) : '';
});

const currentLocaleLabel = computed(() => (
  locale.value === 'en' ? 'English' : '简体中文'
));

// 复用 avatar.ts：设置页顶部展示当前用户固定头像（与 PC 同一取图规则）。
const operatorAvatar = getAgentAvatarUrl('operator');

// 版本号来自后端状态接口（复用 api 层，不新增接口）。
const appVersion = ref('');

onMounted(async () => {
  try {
    const status = await getSystemStatus();
    appVersion.value = status.version ?? '';
  } catch {
    appVersion.value = '';
  }
});
</script>

<template>
  <section class="mx-page">
    <header class="mx-page__header">
      <div class="mx-page__title-block">
        <h1 class="mx-page__title">{{ t('settings.title') }}</h1>
        <p v-if="teamName" class="mx-page__subtitle">{{ teamName }}</p>
      </div>
    </header>

    <div class="mx-page__body">
      <div class="mx-profile">
        <img class="mx-profile__avatar" :src="operatorAvatar" alt="" width="44" height="44" />
        <div class="mx-profile__text">
          <span class="mx-profile__team">{{ teamName || t('common.notSet') }}</span>
          <span class="mx-profile__meta">{{ currentLocaleLabel }}</span>
        </div>
      </div>

      <ul class="mx-settings-list">
        <li class="mx-settings-row">
          <span class="mx-settings-row__label">{{ t('language.switcher') }}</span>
          <span class="mx-settings-row__value">{{ currentLocaleLabel }}</span>
        </li>
        <li class="mx-settings-row">
          <span class="mx-settings-row__label">{{ t('topbar.selectTeam') }}</span>
          <span class="mx-settings-row__value">{{ teamName || t('common.notSet') }}</span>
        </li>
        <li class="mx-settings-row">
          <span class="mx-settings-row__label">{{ t('settings.general.version') }}</span>
          <span class="mx-settings-row__value">{{ appVersion || t('common.notSet') }}</span>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.mx-profile {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  background: var(--surface-panel);
}

.mx-profile__avatar {
  border-radius: 12px;
  background: var(--surface-chip);
}

.mx-profile__text {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.mx-profile__team {
  color: var(--text-primary);
  font-size: 1rem;
  font-weight: 600;
}

.mx-profile__meta {
  color: var(--text-tertiary);
  font-size: 0.78rem;
}

.mx-settings-list {
  display: flex;
  flex-direction: column;
  margin: 12px 0 0;
  padding: 0;
  border: 1px solid var(--border-subtle);
  border-radius: 16px;
  background: var(--surface-panel);
  list-style: none;
  overflow: hidden;
}

.mx-settings-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 52px;
  padding: 0 14px;
  color: var(--text-primary);
  font-size: 0.94rem;
}

.mx-settings-row + .mx-settings-row {
  border-top: 1px solid var(--border-subtle);
}

.mx-settings-row__value {
  color: var(--text-tertiary);
  font-size: 0.84rem;
}
</style>
