<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useTemplateRef } from 'vue';
import { useI18n } from 'vue-i18n';
import { getSystemStatus, setLanguage, updateSystemConfig } from '../../api';
import { isAppLocale } from '../../i18n';
import { getToken } from '../../authStore';
import { teams } from '../../teamStore';
import { displayName } from '../../utils';
import { getAgentAvatarUrl } from '../../avatar';
import {
  appVersion as sharedAppVersion,
  autoCheckUpdate as sharedAutoCheckUpdate,
  connectionState,
  darkTheme,
  lightTheme,
} from '../../appUiState';
import {
  getPresetsByMode,
  normalizeDarkTheme,
  normalizeLightTheme,
  type ThemePresetMeta,
} from '../../theme/presets';
import { isRealtimeConnected } from '../../realtime/wsClient';
import { useKeyboardViewport } from '../composables/useKeyboardViewport';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useMobileAuth } from '../composables/useMobileAuth';
import { useMobileTheme, type MobileThemeMode, type ResolvedThemeMode } from '../composables/useMobileTheme';
import SettingsSection from '../components/settings/SettingsSection.vue';
import SettingsRow from '../components/settings/SettingsRow.vue';
import SettingsTeamCard from '../components/settings/SettingsTeamCard.vue';
import SettingsThemeShortcut from '../components/settings/SettingsThemeShortcut.vue';
import MobileBackButton from '../components/MobileBackButton.vue';
import SettingsOptionGroup, { type SettingsOption } from '../components/settings/SettingsOptionGroup.vue';
import SettingsTeamList from '../components/settings/SettingsTeamList.vue';
import SettingsAccountCard from '../components/settings/SettingsAccountCard.vue';
import SettingsToast from '../components/settings/SettingsToast.vue';
import ThemePresetPicker from '../components/settings/ThemePresetPicker.vue';
// #512：对齐 PC 设置分区（每批新增的面板都在这里挂上）
import AdvancedPanel from '../components/settings/panels/AdvancedPanel.vue';
import MaintenancePanel from '../components/settings/panels/MaintenancePanel.vue';
import McpServersPanel from '../components/settings/panels/McpServersPanel.vue';
import ModelsPanel from '../components/settings/panels/ModelsPanel.vue';
import ResourcesPanel from '../components/settings/panels/ResourcesPanel.vue';
import RolesPanel from '../components/settings/panels/RolesPanel.vue';
import TeamsPanel from '../components/settings/panels/TeamsPanel.vue';
import ThirdPartyPanel from '../components/settings/panels/ThirdPartyPanel.vue';
import SkillsPanel from '../components/settings/panels/SkillsPanel.vue';
import TokenUsagePanel from '../components/settings/panels/TokenUsagePanel.vue';

/**
 * 手机端「设置」tab。
 *
 * #503 建立能力（语言 / 主题 / 团队 / 账号 / 版本），#507 按参考设计图改**承载形态**：
 * 顶部团队卡片 + 3 个分组标头 + 行式入口（图标 + 名称 + 当前值 + 箭头），语言与主题
 * 从「分段选择器铺在首页」改成「点行进入页内二级选择层」。能力一条没变，也没有新增后端。
 *
 * 三件事的机制来源（与 #503 相同，未另造一套）：
 * - 语言：`api/config.ts: setLanguage()` → `POST /config/language.json`（后端写 setting.json）+ 本地 locale；
 *   刷新后由 `main.ts` 的 `syncLanguageFromBackend()` 读回。
 * - 主题：`useMobileTheme()`，手机独立键 `mobile-theme-mode`（三态），只切 `data-theme`。
 * - 团队：`useMobileRuntime().switchTeam()`，写偏好 + 重拉该团队数据，不重连 WS。
 * - 账号：`useMobileAuth()`，退出 = 清 token + 整页重载（理由见 `logout()` 注释）。
 *
 * 二级层**不新增路由**（`router.ts` 冻结）：用页内 `panel` 状态切换，返回按钮回到首页。
 */
const { t, locale } = useI18n();
const { teamId, switchTeam } = useMobileRuntime();
const { authRequired, signOut } = useMobileAuth();
const { mode: themeMode, isDark, setMode: setThemeMode } = useMobileTheme();

/**
 * #535：操作者头像用 `'OPERATOR'`（大写）—— 与 PC 端 `useAgentPendingMessages` 同一口径。
 * 原先这里传小写 `'operator'`，哈希结果与 PC 不同 ⇒ 同一个「操作者」在两端是两张图。
 */
const operatorAvatar = getAgentAvatarUrl('OPERATOR');

// ── 页内二级层（不新增路由）──
type Panel =
  | 'root'
  | 'theme'
  | 'language'
  | 'team'
  | 'account'
  // #512 起逐批对齐 PC 的 12 个设置分区。**只列已实现的面板**：
  // 没实现的分区不在首页出现，避免出现「点了没反应」的空入口（#507 已定的口径）。
  | 'advanced'
  | 'maintenance'
  | 'models'
  | 'thirdParty'
  | 'mcp'
  | 'roles'
  | 'teams'
  | 'skills'
  | 'resources'
  | 'tokenUsage';
const panel = ref<Panel>('root');

const panelTitle = computed(() => {
  switch (panel.value) {
    case 'theme':
      return t('settings.theme.title');
    case 'language':
      return t('settings.language.title');
    case 'team':
      return t('settings.team.title');
    case 'account':
      return t('settings.account.title');
    // #512：PC 分区标题直接复用 PC 侧 `settings.nav.*`，不另造一份文案
    case 'advanced':
      return t('settings.nav.advanced');
    case 'maintenance':
      return t('settings.nav.maintenance');
    case 'skills':
      return t('settings.nav.skills');
    case 'tokenUsage':
      return t('settings.nav.tokenUsage');
    case 'models':
      // PC 导航里这一项叫「大模型服务管理」
      return t('settings.nav.models');
    case 'thirdParty':
      return t('settings.nav.thirdPartyServices');
    case 'mcp':
      return t('settings.nav.mcpServers');
    case 'roles':
      return t('settings.nav.roles');
    case 'teams':
      return t('settings.nav.teams');
    case 'resources':
      return t('settings.nav.resources');
    default:
      return '';
  }
});

const subPanelTitle = ref('');
const modelsPanelRef = ref<{ handleBack?: () => boolean } | null>(null);
const thirdPartyPanelRef = ref<{ handleBack?: () => boolean } | null>(null);
const mcpPanelRef = ref<{ handleBack?: () => boolean } | null>(null);
const rolesPanelRef = ref<{ handleBack?: () => boolean } | null>(null);
const skillsPanelRef = ref<{ handleBack?: () => boolean } | null>(null);
const teamsPanelRef = ref<{ handleBack?: () => boolean } | null>(null);

const effectivePanelTitle = computed(() => subPanelTitle.value || panelTitle.value);

function openPanel(next: Exclude<Panel, 'root'>): void {
  subPanelTitle.value = '';
  panel.value = next;
}

function closePanel(): void {
  subPanelTitle.value = '';
  panel.value = 'root';
}

function handleTopBack(): void {
  if (panel.value === 'models' && modelsPanelRef.value?.handleBack?.()) {
    return;
  }
  if (panel.value === 'thirdParty' && thirdPartyPanelRef.value?.handleBack?.()) {
    return;
  }
  if (panel.value === 'mcp' && mcpPanelRef.value?.handleBack?.()) {
    return;
  }
  if (panel.value === 'roles' && rolesPanelRef.value?.handleBack?.()) {
    return;
  }
  if (panel.value === 'skills' && skillsPanelRef.value?.handleBack?.()) {
    return;
  }
  if (panel.value === 'teams' && teamsPanelRef.value?.handleBack?.()) {
    return;
  }
  closePanel();
}

// ── 反馈（#503 标准 6 沿用）：每次操作给一句可见结果，失败给可读原因，不静默 ──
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

// ── 语言 ──
const languageOptions = computed<SettingsOption[]>(() => [
  { value: 'zh-CN', label: t('language.zhCN') },
  { value: 'en', label: 'English' },
]);
const languageBusy = ref(false);

const languageValue = computed(() => (
  locale.value === 'en' ? 'English' : t('language.zhCN')
));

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
    closePanel();
  } catch (error) {
    console.error('[mobile][settings] set language failed', error);
    showNotice(t('settings.feedback.languageFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    languageBusy.value = false;
  }
}

// ── 主题 ──
const themeOptions = computed<SettingsOption[]>(() => [
  { value: 'light', label: t('settings.theme.light') },
  { value: 'dark', label: t('settings.theme.dark') },
  { value: 'system', label: t('settings.theme.system') },
]);

/** 当前实际生效的两态（`system` 模式下由 OS 决定）——快捷按钮用它标出「实际是哪一档」。 */
const resolvedTheme = computed<ResolvedThemeMode>(() => (isDark.value ? 'dark' : 'light'));

const themeValue = computed(() => (
  themeMode.value === 'light'
    ? t('settings.theme.light')
    : themeMode.value === 'dark'
      ? t('settings.theme.dark')
      : t('settings.theme.system')
));

const themeShortcutLabel = computed(() => t('settings.theme.shortcut', { name: themeValue.value }));

function themeLabelOf(mode: MobileThemeMode): string {
  return themeOptions.value.find((option) => option.value === mode)?.label ?? mode;
}

function applyTheme(next: MobileThemeMode): void {
  if (next === themeMode.value) {
    return;
  }
  setThemeMode(next);
  showNotice(t('settings.feedback.theme', { name: themeLabelOf(next) }));
}

function chooseTheme(value: string): void {
  if (value !== 'light' && value !== 'dark' && value !== 'system') {
    return;
  }
  applyTheme(value as MobileThemeMode);
  closePanel();
}

// ── 主题预设（#512 对齐 PC `appearance` 分区）──
/**
 * PC 的「外观」分区只有一件事：选浅色预设（`light-white` 默认 / `light-blue`）
 * 与深色预设（`dark-blue` 默认），写入后端 `light_theme` / `dark_theme`。
 * 手机端把这两组并入已有的「主题」面板 —— 同一个面板里先选「用哪种模式」，
 * 再选「这个模式下用哪套配色」。
 *
 * 三处与 PC 的差异（都写在这里，验收时对得上）：
 * 1. **不弹确认框**：PC 切预设时会弹 `ConfirmDialog`；手机端用户已经点在某张预设卡片上了，
 *    再加一层弹窗只是多点一次，改成 toast 回报结果。
 * 2. **`system` 模式下只写预设、不切模式**：PC 没有 system 模式，而在手机端「跟随系统」下
 *    浅色/深色两套预设都该能提前选好；强行切到 light/dark 会违背用户刚选的「跟随系统」。
 * 3. **非 system 且预设的 mode 与当前 mode 不同**（如深色模式下点浅色预设）→ 与 PC 一致，
 *    连模式一起切过去。
 */
const lightPresets = computed(() => getPresetsByMode('light'));
const darkPresets = computed(() => getPresetsByMode('dark'));
const presetBusy = ref(false);

async function choosePreset(preset: ThemePresetMeta): Promise<void> {
  if (presetBusy.value) {
    return;
  }
  const label = t(preset.labelKey);
  presetBusy.value = true;
  try {
    // 先写后端：失败时界面不动，避免「显示成功、刷新又回退」的假成功。
    if (preset.mode === 'light') {
      if (lightTheme.value !== preset.id) {
        const result = await updateSystemConfig({ light_theme: preset.id });
        lightTheme.value = normalizeLightTheme(result.light_theme);
      }
    } else if (darkTheme.value !== preset.id) {
      const result = await updateSystemConfig({ dark_theme: preset.id });
      darkTheme.value = normalizeDarkTheme(result.dark_theme);
    }
    // 非 system 模式下，模式与预设不一致就一起切（PC 的语义）
    if (themeMode.value !== 'system' && themeMode.value !== preset.mode) {
      setThemeMode(preset.mode);
    }
    showNotice(t('settings.feedback.preset', { name: label }));
  } catch (error) {
    console.error('[mobile][settings] update theme preset failed', error);
    showNotice(t('settings.feedback.presetFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    presetBusy.value = false;
  }
}

/**
 * 快捷按钮的循环顺序：明 → 暗 → 跟随系统 → 明。
 * 三态都走到，用户点两下就能看出「跟随系统」存在，不用进二级层才知道有这一档。
 */
const THEME_CYCLE: MobileThemeMode[] = ['light', 'dark', 'system'];

function toggleThemeShortcut(): void {
  const index = THEME_CYCLE.indexOf(themeMode.value);
  const next = THEME_CYCLE[(index + 1) % THEME_CYCLE.length] ?? 'light';
  applyTheme(next);
}

// ── 团队 ──
const teamBusyId = ref<number | null>(null);

const activeTeamName = computed(() => {
  const team = teams.value.find((item) => item.id === teamId.value) ?? null;
  return team ? displayName(team) : '';
});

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
    closePanel();
  } catch (error) {
    console.error('[mobile][settings] switch team failed', error);
    showNotice(t('settings.feedback.teamFailed', { reason: reasonOf(error) }), 'error');
  } finally {
    teamBusyId.value = null;
  }
}

// ── 团队卡片：主机 + 真实连接状态 ──
/**
 * 主机与端口取自 `location.host`：就是浏览器当前实际访问的地址（生产/局域网/反代后各是各的），
 * 不是写死的常量。
 */
const hostLabel = computed(() => (typeof window === 'undefined' ? '' : window.location.host));

/**
 * 连接状态映射（**不使用任何默认"已连接"**）：
 * - `connected` 仅当 `isRealtimeConnected()` 为真（socket 已 open 且已收到鉴权确认）；
 * - `offline` 仅当 `connectionState === 'disconnected'`（连接已断且不在重连中）；
 * - 其余（`connecting` / `reconnecting` / `waiting_reconnect`，以及尚未建立连接的初始态）算 `connecting`。
 *
 * 注意 `appUiState.connectionState` 的初值是 `'connected'`（PC 侧的历史默认），所以**不能**直接拿它
 * 当「已连接」用；这里以 `isRealtimeConnected()` 为准，正是为了不把初始态误报成绿点。
 */
const connectionStatus = computed<'connected' | 'connecting' | 'offline'>(() => {
  if (isRealtimeConnected()) {
    return 'connected';
  }
  return connectionState.value === 'disconnected' ? 'offline' : 'connecting';
});

const connectionText = computed(() => {
  switch (connectionStatus.value) {
    case 'connected':
      return t('settings.connection.connected');
    case 'offline':
      return t('settings.connection.offline');
    default:
      return t('settings.connection.connecting');
  }
});

// ── 账号 ──
const identityTitle = computed(() => (
  authRequired.value ? t('settings.account.tokenAuth') : t('settings.account.noAuth')
));

const accountValue = computed(() => (
  authRequired.value ? t('settings.account.signedIn') : t('settings.account.noAuth')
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

// ── 版本 & 模型服务状态（同一份 `/system/status.json`）──
const appVersion = ref('');
const versionFailed = ref(false);
const modelConfigured = ref<boolean | null>(null);
const defaultModelName = ref('');
/** 未初始化时后端给的原话（`status.message`），用来替代任何写死的「未配置」文案。 */
const backendMessage = ref('');

const modelValue = computed(() => {
  if (modelConfigured.value === null) {
    return '';
  }
  if (!modelConfigured.value) {
    // 优先用后端原话：它才是「真实状态」。`settings.modelStatus.notConfigured` 只在
    // 后端没给 message 时兜底（例如更老的后端），否则等于把「未配置」写死。
    return backendMessage.value || t('settings.modelStatus.notConfigured');
  }
  return defaultModelName.value
    ? t('settings.modelStatus.configured', { model: defaultModelName.value })
    : t('settings.modelStatus.configured', { model: '-' });
});

onMounted(async () => {
  try {
    const status = await getSystemStatus();
    appVersion.value = status.version ?? '';
    sharedAppVersion.value = appVersion.value;
    if (typeof status.auto_check_update === 'boolean') {
      sharedAutoCheckUpdate.value = status.auto_check_update;
    }
    versionFailed.value = !appVersion.value;
    // `initialized` 是后端「是否已配置可用 LLM 服务」的权威布尔量
    // （`configUtil.is_initialized()`），不是从提示文案里猜的。
    modelConfigured.value = status.initialized === true;
    defaultModelName.value = status.default_llm_server ?? '';
    backendMessage.value = status.message ?? '';
  } catch (error) {
    console.error('[mobile][settings] load system status failed', error);
    versionFailed.value = true;
    modelConfigured.value = null;
    backendMessage.value = '';
  }
});
  useKeyboardViewport(useTemplateRef<HTMLElement>('pageRef'));
</script>

<template>
  <section ref="pageRef" class="mx-page" :class="{ 'mx-page--detail': panel !== 'root' }">
    <!-- 二级层：返回按钮 + 该面板标题 -->
    <header v-if="panel !== 'root'" class="mx-page__header mx-page__header--detail">
      <MobileBackButton @click="handleTopBack" />
      <h1 class="mx-page__title mx-page__title--detail">{{ effectivePanelTitle }}</h1>
    </header>

    <!-- 首页：标题 + 主题快捷按钮 -->
    <header v-else class="mx-page__header">
      <div class="mx-page__title-block">
        <h1 class="mx-page__title">{{ t('settings.title') }}</h1>
      </div>
      <SettingsThemeShortcut
        class="mx-page__theme-shortcut"
        :mode="themeMode"
        :resolved="resolvedTheme"
        :label="themeShortcutLabel"
        @toggle="toggleThemeShortcut"
      />
    </header>

    <div class="mx-page__body">
      <!-- ── 二级层内容 ── -->
      <template v-if="panel === 'theme'">
        <SettingsSection :hint="t('settings.theme.hint')">
          <SettingsOptionGroup :model-value="themeMode" :options="themeOptions" @select="chooseTheme" />
        </SettingsSection>

        <!-- #512：PC `appearance` 分区的两组预设（浅色 / 深色），写后端，跨端同源 -->
        <SettingsSection
          :title="t('settings.appearance.lightGroupTitle')"
          :hint="t('settings.appearance.lightGroupDesc')"
        >
          <ThemePresetPicker
            :presets="lightPresets"
            :selected-id="lightTheme"
            :disabled="presetBusy"
            @select="choosePreset"
          />
        </SettingsSection>

        <SettingsSection
          :title="t('settings.appearance.darkGroupTitle')"
          :hint="t('settings.appearance.darkGroupDesc')"
        >
          <ThemePresetPicker
            :presets="darkPresets"
            :selected-id="darkTheme"
            :disabled="presetBusy"
            @select="choosePreset"
          />
        </SettingsSection>
      </template>

      <template v-else-if="panel === 'language'">
        <SettingsSection :hint="t('settings.language.hint')">
          <SettingsOptionGroup
            :model-value="String(locale)"
            :options="languageOptions"
            :disabled="languageBusy"
            @select="chooseLanguage"
          />
        </SettingsSection>
      </template>

      <template v-else-if="panel === 'team'">
        <SettingsSection :hint="t('settings.team.hint')">
          <SettingsTeamList
            :teams="teams"
            :active-id="teamId"
            :busy-id="teamBusyId"
            @select="chooseTeam"
          >
            <template #meta="{ team }">
              {{ team.id === teamId ? t('settings.team.current') : '' }}
            </template>
          </SettingsTeamList>
        </SettingsSection>
      </template>

      <template v-else-if="panel === 'models'">
        <ModelsPanel ref="modelsPanelRef" @notify="showNotice" @subpage-title="subPanelTitle = $event" />
      </template>

      <template v-else-if="panel === 'thirdParty'">
        <ThirdPartyPanel ref="thirdPartyPanelRef" @notify="showNotice" @subpage-title="subPanelTitle = $event" />
      </template>

      <template v-else-if="panel === 'mcp'">
        <McpServersPanel ref="mcpPanelRef" @notify="showNotice" @subpage-title="subPanelTitle = $event" />
      </template>

      <template v-else-if="panel === 'roles'">
        <RolesPanel ref="rolesPanelRef" @notify="showNotice" @subpage-title="subPanelTitle = $event" />
      </template>

      <template v-else-if="panel === 'teams'">
        <TeamsPanel ref="teamsPanelRef" @notify="showNotice" @subpage-title="subPanelTitle = $event" />
      </template>

      <template v-else-if="panel === 'advanced'">
        <AdvancedPanel @notify="showNotice" />
      </template>

      <template v-else-if="panel === 'tokenUsage'">
        <TokenUsagePanel />
      </template>

      <template v-else-if="panel === 'skills'">
        <SkillsPanel ref="skillsPanelRef" @subpage-title="subPanelTitle = $event" />
      </template>

      <template v-else-if="panel === 'resources'">
        <ResourcesPanel @notify="showNotice" />
      </template>

      <template v-else-if="panel === 'maintenance'">
        <MaintenancePanel @notify="showNotice" />
      </template>

      <template v-else-if="panel === 'account'">
        <SettingsSection>
          <SettingsAccountCard
            :avatar-url="operatorAvatar"
            :title="identityTitle"
            :details="accountDetails"
            :can-logout="authRequired === true"
            @logout="logout"
          />
        </SettingsSection>
      </template>

      <!-- ── 首页 ── -->
      <template v-else>
        <SettingsTeamCard
          :team-name="activeTeamName"
          :host="hostLabel"
          :status="connectionStatus"
          :status-text="connectionText"
          :placeholder="t('settings.team.empty')"
          :busy="teamBusyId !== null"
          @select="openPanel('team')"
        />

        <SettingsSection :title="t('settings.section.appearance')">
          <SettingsRow
            icon="appearance"
            :label="t('settings.theme.title')"
            :value="themeValue"
            @select="openPanel('theme')"
          />
          <SettingsRow
            icon="language"
            tone="green"
            :label="t('settings.language.title')"
            :value="languageValue"
            :disabled="languageBusy"
            @select="openPanel('language')"
          />
        </SettingsSection>

        <SettingsSection :title="t('settings.section.ai')">
          <!-- #512 P2：PC 导航第二项「大模型服务管理」；「三方服务」「MCP 服务」随后补 -->
          <SettingsRow
            icon="server"
            tone="violet"
            :label="t('settings.nav.models')"
            :value="t('settings.nav.modelsNote')"
            @select="openPanel('models')"
          />
          <SettingsRow
            icon="thirdParty"
            tone="blue"
            :label="t('settings.nav.thirdPartyServices')"
            :value="t('settings.nav.thirdPartyServicesNote')"
            @select="openPanel('thirdParty')"
          />
          <SettingsRow
            icon="mcp"
            tone="green"
            :label="t('settings.nav.mcpServers')"
            :value="t('settings.nav.mcpServersNote')"
            @select="openPanel('mcp')"
          />
          <!-- 参考图该组的三项（LLM Providers & API Keys / Default Model / Agent Sandbox & Runtime）
               本轮#507 明确不做；这里只放一行**只读**的真实状态，不可点、无箭头。 -->
          <SettingsRow
            icon="server"
            tone="violet"
            :label="t('settings.modelStatus.title')"
            :value="modelValue"
            :interactive="false"
          />
        </SettingsSection>

        <SettingsSection :title="t('settings.section.collab')">
          <!-- #512 P3：按 PC 导航顺序落位（teams → roles → skills → resources）；
               尚未实现的项不上入口，避免「点了没反应」的空壳 -->
          <SettingsRow
            icon="team"
            tone="blue"
            :label="t('settings.nav.teams')"
            :value="t('settings.nav.teamsNote')"
            @select="openPanel('teams')"
          />
          <SettingsRow
            icon="roles"
            tone="violet"
            :label="t('settings.nav.roles')"
            :value="t('settings.nav.rolesNote')"
            @select="openPanel('roles')"
          />
          <SettingsRow
            icon="skills"
            tone="amber"
            :label="t('settings.nav.skills')"
            :value="t('settings.nav.skillsNote')"
            @select="openPanel('skills')"
          />
          <SettingsRow
            icon="resources"
            tone="green"
            :label="t('settings.nav.resources')"
            :value="t('settings.nav.resourcesNote')"
            data-test="open-resources"
            @select="openPanel('resources')"
          />
        </SettingsSection>

        <SettingsSection :title="t('settings.section.system')">
          <!-- #512：按 PC 导航顺序落位（tokenUsage → maintenance → advanced） -->
          <SettingsRow
            icon="token"
            tone="blue"
            :label="t('settings.nav.tokenUsage')"
            :value="t('settings.nav.tokenUsageNote')"
            @select="openPanel('tokenUsage')"
          />
          <SettingsRow
            icon="maintenance"
            tone="amber"
            :label="t('settings.nav.maintenance')"
            :value="t('settings.nav.maintenanceNote')"
            @select="openPanel('maintenance')"
          />
          <SettingsRow
            icon="advanced"
            tone="gray"
            :label="t('settings.nav.advanced')"
            :value="t('settings.nav.advancedNote')"
            @select="openPanel('advanced')"
          />
          <!-- #512 / PC 导航第 12 项 `quickInit`。
               PC 侧 `useSettingsRouting.openSection()` 对 `quickInit` 有单独分支：不路由、
               直接 `openQuickInit()` 弹 `QuickInitModal`（宿主挂在 PC 的 `App.vue`）。
               手机是独立 UI 树（`MobileApp.vue`），没有那个宿主，硬搬即「PC 布局硬塞」。
               所以这里给**等价入口**：未初始化（后端 `is_initialized()` 为 false）时出现，
               点进去落到「大模型服务管理」—— 新增服务商 + 填 Key + 选默认模型 + 保存，
               正是向导要完成的同一件事（同一份 `saveLlmConfig` 落库）。
               已初始化时不出现：不在正常用户眼前摆一个「一键初始化」的迷惑入口。 -->
          <SettingsRow
            v-if="modelConfigured === false"
            icon="models"
            tone="violet"
            :label="t('settings.nav.quickInit')"
            :value="t('settings.nav.quickInitNote')"
            data-test="quick-init-row"
            @select="openPanel('models')"
          />
          <SettingsRow
            icon="account"
            tone="amber"
            :label="t('settings.account.title')"
            :value="accountValue"
            @select="openPanel('account')"
          />
          <SettingsRow
            icon="version"
            tone="gray"
            :label="t('settings.general.version')"
            :value="appVersion || t('common.notSet')"
            :value-tone="versionFailed ? 'danger' : 'muted'"
            :interactive="false"
          />
        </SettingsSection>
      </template>
    </div>

    <SettingsToast v-if="notice" :message="notice.message" :tone="notice.tone" />
  </section>
</template>

<style scoped>
/* 标题行右侧的快捷按钮：靠右推，不与标题块抢宽度 */
.mx-page__theme-shortcut {
  margin-left: auto;
}

/* 团队卡片不属于任何分组（参考图里它独立在分组之上），而 `SettingsSection` 的首个分组
   `margin-top` 是 0，所以间距由卡片自己补，避免卡片与「外观与通用」标头贴在一起。 */
.mx-page__body > .mx-set-teamcard {
  margin-bottom: 18px;
}
</style>
