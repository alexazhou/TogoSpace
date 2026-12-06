<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { getSystemStatus, setLanguage } from '../../api';
import { isAppLocale } from '../../i18n';
import { getToken } from '../../authStore';
import { teams } from '../../teamStore';
import { displayName } from '../../utils';
import { getAgentAvatarUrl } from '../../avatar';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useMobileAuth } from '../composables/useMobileAuth';
import { useMobileTheme, type MobileThemeMode } from '../composables/useMobileTheme';
import SettingsSection from '../components/settings/SettingsSection.vue';
import SettingsOptionGroup, { type SettingsOption } from '../components/settings/SettingsOptionGroup.vue';
import SettingsTeamList from '../components/settings/SettingsTeamList.vue';
import SettingsAccountCard from '../components/settings/SettingsAccountCard.vue';
import SettingsToast from '../components/settings/SettingsToast.vue';

/**
 * 手机端「设置」tab（#503）。
 *
 * 四组设置全部接的是**既有机制**，没有为设置页另造一套：
 * - 语言：`api/config.ts: setLanguage()` → `POST /config/language.json`（后端 `configUtil.set_language`
 *   写进 setting.json）+ 本地 `i18n.global.locale`。刷新后 `main.ts` 的 `syncLanguageFromBackend()`
 *   从同一个 setting.json 读回，所以「切完立即变 + 刷新不丢」是同一条链的两个端点。
 * - 主题：`useMobileTheme()`，存储键与 PC 共用 `theme-mode`，只切 `data-theme`（tokens.css 靠它选调色板）。
 * - 团队：`useMobileRuntime().switchTeam()`，写偏好 + 拉新团队的成员与房间，不重连 WS。
 * - 账号：`useMobileAuth()`，退出即清 token（`authStore`）→ `MobileApp` 自动回登录页。
 *
 * 不做的事：PC/Tauri 专属项（预设色板、窗口控制、模型服务管理）一律不列——那些在本单边界外，
 * 列出来就是「改了也不生效」的装饰控件。
 */
const { t, locale } = useI18n();
const { teamId, switchTeam } = useMobileRuntime();
const { authRequired, signOut } = useMobileAuth();
const { mode: themeMode, setMode: setThemeMode } = useMobileTheme();

const operatorAvatar = getAgentAvatarUrl('operator');

// ── 反馈（标准 6）：每次操作给一句可见结果，失败给可读原因，不静默 ──
const notice = ref<{ message: string; tone: 'info' | 'success' | 'error' } | null>(null);
let noticeTimer: ReturnType<typeof setTimeout> | null = null;

function showNotice(message: string, tone: 'info' | 'success' | 'error' = 'success'): void {
  notice.value = { message, tone };
  if (noticeTimer) {
    clearTimeout(noticeTimer);
  }
  noticeTimer = setTimeout(() => {
    notice.value = null;
    noticeTimer = null;
  }, 2400);
}

onBeforeUnmount(() => {
  if (noticeTimer) {
    clearTimeout(noticeTimer);
    noticeTimer = null;
  }
});

function reasonOf(error: unknown): string {
  return error instanceof Error && error.message ? error.message : String(error);
}

// ── 语言（标准 1）──
const languageOptions = computed<SettingsOption[]>(() => [
  { value: 'zh-CN', label: t('language.zhCN') },
  { value: 'en', label: 'English' },
]);
const languageBusy = ref(false);

async function chooseLanguage(value: string): Promise<void> {
  if (!isAppLocale(value) || value === locale.value || languageBusy.value) {
    return;
  }
  const label = value === 'en' ? 'English' : t('language.zhCN');
  languageBusy.value = true;
  try {
    // 先后端：失败时界面语言不动，避免「界面变了但刷新又变回去」的假成功。
    await setLanguage(value);
    locale.value = value;
    showNotice(t('settings.feedback.language', { name: label }));
  } catch (error) {
    console.error('[mobile][settings] set language failed', error);
    showNotice(t('settings.feedback.languageFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    languageBusy.value = false;
  }
}

// ── 主题（标准 2）──
const themeOptions = computed<SettingsOption[]>(() => [
  { value: 'light', label: t('settings.theme.light') },
  { value: 'dark', label: t('settings.theme.dark') },
  { value: 'system', label: t('settings.theme.system') },
]);

function chooseTheme(value: string): void {
  if (value !== 'light' && value !== 'dark' && value !== 'system') {
    return;
  }
  const next = value as MobileThemeMode;
  if (next === themeMode.value) {
    return;
  }
  setThemeMode(next);
  const label = themeOptions.value.find((option) => option.value === value)?.label ?? value;
  showNotice(t('settings.feedback.theme', { name: label }));
}

// ── 团队（标准 3）──
const teamBusyId = ref<number | null>(null);

async function chooseTeam(nextTeamId: number): Promise<void> {
  if (nextTeamId === teamId.value || teamBusyId.value !== null) {
    return;
  }
  const target = teams.value.find((team) => team.id === nextTeamId) ?? null;
  const label = target ? displayName(target) : String(nextTeamId);
  teamBusyId.value = nextTeamId;
  try {
    await switchTeam(nextTeamId);
    showNotice(t('settings.feedback.team', { name: label }));
  } catch (error) {
    console.error('[mobile][settings] switch team failed', error);
    showNotice(t('settings.feedback.teamFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    teamBusyId.value = null;
  }
}

const activeTeamName = computed(() => {
  const team = teams.value.find((item) => item.id === teamId.value) ?? null;
  return team ? displayName(team) : '';
});

// ── 账号（标准 4）──
const identityTitle = computed(() => (
  authRequired.value ? t('settings.account.tokenAuth') : t('settings.account.noAuth')
));

const tokenMask = computed(() => {
  const token = getToken();
  if (!token) {
    return '';
  }
  const head = token.slice(0, 4);
  return `${head}${'•'.repeat(Math.max(4, Math.min(12, token.length - 4)))}（${token.length}）`;
});

const accountDetails = computed(() => {
  const rows: Array<{ label?: string; value: string }> = [];
  if (tokenMask.value) {
    rows.push({ label: t('settings.account.token'), value: tokenMask.value });
  }
  if (activeTeamName.value) {
    rows.push({ label: t('settings.team.title'), value: activeTeamName.value });
  }
  return rows;
});

function logout(): void {
  // 先清登录态（token + WS），再整页重载：重载把 store / 已建立的 WS / 运行时单例全部归零，
  // 落地页由 `restore()` 判定为「无 token」→ 登录页。这比只清 token 更彻底：
  // `useMobileRuntime` 的 `bootstrapped` 是模块级的一次性开关，只清 token 会让下次登录
  // 后的实时订阅起不来（该文件在本单边界外，不在这里改）。
  signOut();
  if (typeof window !== 'undefined') {
    window.location.reload();
  }
}

// ── 版本（标准 5）──
const appVersion = ref('');
const versionFailed = ref(false);

onMounted(async () => {
  try {
    const status = await getSystemStatus();
    appVersion.value = status.version ?? '';
    versionFailed.value = !appVersion.value;
  } catch (error) {
    console.error('[mobile][settings] load system status failed', error);
    versionFailed.value = true;
  }
});
</script>

<template>
  <section class="mx-page">
    <header class="mx-page__header">
      <div class="mx-page__title-block">
        <h1 class="mx-page__title">{{ t('settings.title') }}</h1>
        <p v-if="activeTeamName" class="mx-page__subtitle">{{ activeTeamName }}</p>
      </div>
    </header>

    <div class="mx-page__body">
      <SettingsSection :title="t('settings.account.title')">
        <SettingsAccountCard
          :avatar-url="operatorAvatar"
          :title="identityTitle"
          :details="accountDetails"
          :can-logout="authRequired === true"
          @logout="logout"
        />
      </SettingsSection>

      <SettingsSection :title="t('settings.language.title')" :hint="t('settings.language.hint')">
        <SettingsOptionGroup
          :model-value="String(locale)"
          :options="languageOptions"
          :disabled="languageBusy"
          @select="chooseLanguage"
        />
      </SettingsSection>

      <SettingsSection :title="t('settings.theme.title')" :hint="t('settings.theme.hint')">
        <SettingsOptionGroup :model-value="themeMode" :options="themeOptions" @select="chooseTheme" />
      </SettingsSection>

      <SettingsSection :title="t('settings.team.title')" :hint="t('settings.team.hint')">
        <SettingsTeamList
          :teams="teams"
          :active-id="teamId"
          :busy-id="teamBusyId"
          @select="chooseTeam"
        >
          <!-- 行右侧已用标签表达「已停用 / 切换中 / 当前」，这里只给当前团队补一行副标题，
               避免同一行出现两次「已停用」。 -->
          <template #meta="{ team }">
            {{ team.id === teamId ? t('settings.team.current') : '' }}
          </template>
        </SettingsTeamList>
      </SettingsSection>

      <SettingsSection :title="t('settings.general.version')">
        <div class="mx-version">
          <span class="mx-version__label">{{ t('settings.general.version') }}</span>
          <span class="mx-version__value" :class="{ 'is-failed': versionFailed }">
            {{ appVersion || t('common.notSet') }}
          </span>
        </div>
      </SettingsSection>
    </div>

    <SettingsToast v-if="notice" :message="notice.message" :tone="notice.tone" />
  </section>
</template>

<style scoped>
.mx-version {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 52px;
  padding: 0 14px;
  font-size: 0.94rem;
}

.mx-version__label {
  color: var(--text-primary);
}

.mx-version__value {
  color: var(--text-tertiary);
  font-size: 0.84rem;
}

.mx-version__value.is-failed {
  color: var(--text-danger-strong);
}
</style>
