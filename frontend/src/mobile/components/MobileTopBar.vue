<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { displayName } from '../../utils';
import type { TeamSummary } from '../../types';
import MobileThemeButton from './MobileThemeButton.vue';

/**
 * 手机端会话页紧凑顶栏（#492 标准 3）：团队切换下拉 + 搜索 + 隐藏 Agent 间对话 + 新建对话 + 日/夜主题切换。
 *
 * 设计取舍：
 * - 入口挤在一行里，宽度只够放「图标」；搜索展开时**整行让给输入框**（占位替换），
 *   否则 393px 上输入框会被挤到只剩几个字。
 * - 团队切换用自绘下拉而不是原生 `<select>`：原生 select 在 iOS 上是全屏滚轮，
 *   与设计稿的紧凑弹出层差得远。
 * - **不放团队头像**（#510，Operator 定）：头像占 30px 却只承担装饰，去掉后团队名直接
 *   从行首起、留给名字的宽度更多；它的占位底色块一并删掉，不靠空白撑位置。
 * - 只有会话列表页用它。任务页的头部把标题、条数、筛选 chips 与主题按钮合成一条
 *   （见 `MobileTasksPage`），不再叠两层栏，所以不在这里开「关掉某入口」的开关。
 */
const props = withDefaults(defineProps<{
  teams: TeamSummary[];
  teamId: number | null;
  /** 搜索结果条数，给输入框右侧一个计数（让「搜了但没结果」与「列表为空」区分开）。 */
  resultCount?: number | null;
  /** 是否给搜索入口。 */
  showSearch?: boolean;
  /** 是否给「新建对话」入口。 */
  showNewRoom?: boolean;
  /**
   * #513「隐藏 Agent 间对话」的切换图标：只在会话列表页出现。
   * 形态与 PC 顶栏一致——**隐藏中时图标压一道灰斜杠**，颜色不额外高亮。
   */
  showAgentChatFilter?: boolean;
  /** 当前是否显示 Agent 间对话（false = 隐藏中，图标带斜杠）。 */
  showAgentChats?: boolean;
  /** 被隐藏的房间数，只用于图标的可读文案。 */
  hiddenAgentChatCount?: number;
  /** 当前团队正在活动（status === 'active'）的 Agent 数量与展示名，对齐 PC 顶栏。 */
  activeAgentCount?: number;
  activeAgentNames?: string[];
}>(), {
  resultCount: null,
  showSearch: true,
  showNewRoom: true,
  showAgentChatFilter: false,
  showAgentChats: true,
  hiddenAgentChatCount: 0,
  activeAgentCount: 0,
  activeAgentNames: () => [],
});

const emit = defineEmits<{
  (event: 'switch-team', teamId: number): void;
  (event: 'new-room'): void;
  (event: 'toggle-agent-chats'): void;
}>();

const query = defineModel<string>('query', { default: '' });

const { t } = useI18n();

const menuOpen = ref(false);
const searchOpen = ref(false);
const statusOpen = ref(false);

const activeTeam = computed(() => props.teams.find((team) => team.id === props.teamId) ?? null);
const activeTeamName = computed(() => (activeTeam.value ? displayName(activeTeam.value) : ''));

/** 与 PC 同一套文案：显示中 = 「隐藏 Agent 间对话」；隐藏中 = 「显示 Agent 间对话（已隐藏 N 个）」。 */
const agentChatLabel = computed(() => (
  props.showAgentChats
    ? t('console.hideAgentChats')
    : t('console.showAgentChats', { count: props.hiddenAgentChatCount })
));

function chooseTeam(teamId: number): void {
  menuOpen.value = false;
  if (teamId !== props.teamId) {
    emit('switch-team', teamId);
  }
}

function openSearch(): void {
  menuOpen.value = false;
  statusOpen.value = false;
  searchOpen.value = true;
}

function closeSearch(): void {
  searchOpen.value = false;
  query.value = '';
}

// 关掉下拉时不保留展开态：下次点开总是从干净状态开始。
watch(menuOpen, (open) => {
  if (open) {
    searchOpen.value = false;
    statusOpen.value = false;
  }
});

watch(
  () => props.activeAgentNames.length,
  (count) => {
    if (count === 0) {
      statusOpen.value = false;
    }
  },
);
</script>

<template>
  <header class="mx-topbar">
    <template v-if="searchOpen">
      <label class="mx-topbar__search-field">
        <svg viewBox="0 0 24 24" class="mx-topbar__icon" aria-hidden="true">
          <circle cx="11" cy="11" r="6.2" fill="none" stroke="currentColor" stroke-width="1.8" />
          <path d="M15.6 15.6 20 20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
        </svg>
        <input
          v-model="query"
          class="mx-topbar__input"
          type="search"
          :placeholder="t('console.searchRoomsPlaceholder')"
          :aria-label="t('console.searchRoomsPlaceholder')"
          autocomplete="off"
          autocapitalize="off"
          spellcheck="false"
          enterkeyhint="search"
        >
        <span v-if="resultCount !== null && resultCount !== undefined" class="mx-topbar__count">{{ resultCount }}</span>
        <button type="button" class="mx-topbar__icon-btn" :aria-label="t('mobile.closeSearch')" @click="closeSearch">
          <svg viewBox="0 0 24 24" class="mx-topbar__icon" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
          </svg>
        </button>
      </label>
    </template>

    <template v-else>
      <button
        type="button"
        class="mx-topbar__team"
        :aria-label="t('topbar.selectTeam')"
        :aria-expanded="menuOpen"
        @click="menuOpen = !menuOpen"
      >
        <span class="mx-topbar__team-name">{{ activeTeamName }}</span>
        <svg viewBox="0 0 24 24" class="mx-topbar__chevron" aria-hidden="true">
          <path d="M7 10l5 5 5-5" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>

      <div class="mx-topbar__status-wrap">
        <button
          type="button"
          class="mx-topbar__status-pill"
          :class="{ 'mx-topbar__status-pill--active': activeAgentCount > 0 }"
          :aria-expanded="activeAgentNames.length > 0 ? statusOpen : undefined"
          :aria-label="t('topbar.activeAgentsCount', { count: activeAgentCount })"
          @click="activeAgentNames.length > 0 && (statusOpen = !statusOpen)"
        >
          <span v-if="activeAgentCount > 0" class="mx-topbar__status-dot" aria-hidden="true" />
          <span>{{ t('topbar.activeAgentsCount', { count: activeAgentCount }) }}</span>
        </button>
        <div v-if="statusOpen && activeAgentNames.length > 0" class="mx-topbar__status-popover" role="status">
          <p class="mx-topbar__status-label">{{ t('topbar.activeAgentsLabel') }}</p>
          <ul class="mx-topbar__status-list">
            <li v-for="(name, index) in activeAgentNames" :key="`${name}-${index}`" class="mx-topbar__status-item">
              <span class="mx-topbar__status-dot" aria-hidden="true" />
              <span>{{ name }}</span>
            </li>
          </ul>
        </div>
      </div>

      <div class="mx-topbar__actions">
        <button
          v-if="showSearch"
          type="button"
          class="mx-topbar__icon-btn"
          :aria-label="t('console.searchRoomsPlaceholder')"
          @click="openSearch"
        >
          <svg viewBox="0 0 24 24" class="mx-topbar__icon" aria-hidden="true">
            <circle cx="11" cy="11" r="6.2" fill="none" stroke="currentColor" stroke-width="1.8" />
            <path d="M15.6 15.6 20 20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
          </svg>
        </button>
        <!-- #513「隐藏 Agent 间对话」：顶栏切换图标（与 + / 主题同一排），不再占列表上方一整行。
             状态只靠那道斜杠表达，颜色保持与其他工具图标一致的灰色，不做高亮。 -->
        <button
          v-if="showAgentChatFilter"
          type="button"
          class="mx-topbar__icon-btn"
          :aria-pressed="!showAgentChats"
          :aria-label="agentChatLabel"
          :title="agentChatLabel"
          data-testid="agent-chat-toggle"
          @click="emit('toggle-agent-chats')"
        >
          <svg viewBox="0 0 24 24" class="mx-topbar__icon" aria-hidden="true">
            <path
              fill="currentColor"
              d="M16 11c1.66 0 2.99-1.34 2.99-3S17.66 5 16 5s-3 1.34-3 3 1.34 3 3 3Zm-8 0c1.66 0 2.99-1.34 2.99-3S9.66 5 8 5 5 6.34 5 8s1.34 3 3 3Zm0 2c-2.33 0-7 1.17-7 3.5V19h14v-2.5C15 14.17 10.33 13 8 13Zm8 0c-.29 0-.62.02-.97.05 1.16.84 1.97 1.97 1.97 3.45V19h6v-2.5c0-2.33-4.67-3.5-7-3.5Z"
            />
            <!-- 斜杠：先垫一道顶栏底色的「挖槽」，再画灰线——否则同色的线压在实心
                 人像上没有对比，看着像图标被切成两半，而不是「被划掉」。 -->
            <template v-if="!showAgentChats">
              <path class="mx-topbar__slash-halo" d="M5 21 19 3" fill="none" stroke-linecap="round" />
              <path class="mx-topbar__slash" d="M5 21 19 3" fill="none" stroke-linecap="round" />
            </template>
          </svg>
        </button>
        <button
          v-if="showNewRoom"
          type="button"
          class="mx-topbar__icon-btn"
          :aria-label="t('room.newRoom')"
          @click="emit('new-room')"
        >
          <svg viewBox="0 0 24 24" class="mx-topbar__icon" aria-hidden="true">
            <path d="M12 5v14M5 12h14" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" />
          </svg>
        </button>
        <!-- 主题按钮与任务页头部共用同一个组件，避免两处各画一套日/月图标。 -->
        <MobileThemeButton />
      </div>
    </template>

    <div v-if="menuOpen" class="mx-topbar__menu" role="menu">
      <button
        v-for="team in teams"
        :key="team.id"
        type="button"
        class="mx-topbar__menu-item"
        :class="{ 'mx-topbar__menu-item--active': team.id === teamId }"
        role="menuitem"
        @click="chooseTeam(team.id)"
      >
        <span class="mx-topbar__menu-name">{{ displayName(team) }}</span>
        <svg v-if="team.id === teamId" viewBox="0 0 24 24" class="mx-topbar__check" aria-hidden="true">
          <path d="M5 12.5 10 17l9-9.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>
  </header>
</template>

<style scoped>
.mx-topbar {
  position: relative;
  z-index: 5;
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  min-height: 52px;
  padding: calc(8px + var(--mx-safe-top)) 14px 8px;
  border-bottom: 1px solid var(--border-subtle);
  /* 与 html/body 及 theme-color 保持同色，避免 iOS 状态栏下方出现色差带 */
  background: var(--mx-page-bg);
}

.mx-topbar__team {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 8px;
  min-width: 0;
  /* 左内边距 2px：去掉头像后要跟页面内容 16px 对齐（14px 栏边距 + 2px），
     否则团队名会缩在 18px 处、与下方列表行差一格。 */
  padding: 4px 6px 4px 2px;
  border: 0;
  border-radius: 12px;
  background: transparent;
  color: inherit;
  font-family: inherit;
  -webkit-tap-highlight-color: transparent;
}

.mx-topbar__team:active {
  background: var(--surface-panel-muted);
}

.mx-topbar__team-name {
  overflow: hidden;
  color: var(--text-primary);
  font-size: 1.06rem;
  font-weight: 700;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-topbar__chevron {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  color: var(--text-secondary);
}

.mx-topbar__status-wrap {
  position: relative;
  flex: 0 0 auto;
}

.mx-topbar__status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 26px;
  padding: 2px 8px;
  border: 1px solid var(--border-subtle);
  border-radius: 999px;
  background: var(--surface-pill, var(--surface-panel-muted));
  color: var(--text-secondary);
  font-family: inherit;
  font-size: 0.72rem;
  font-weight: 500;
  line-height: 1.2;
  white-space: nowrap;
  -webkit-tap-highlight-color: transparent;
}

.mx-topbar__status-pill--active {
  border-color: color-mix(in srgb, var(--state-success) 32%, var(--border-subtle) 68%);
  color: color-mix(in srgb, var(--state-success) 82%, var(--text-primary) 18%);
}

.mx-topbar__status-dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--state-success);
}

.mx-topbar__status-popover {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 20;
  min-width: 150px;
  max-width: 220px;
  padding: 8px 10px;
  border: 1px solid var(--border-subtle);
  border-radius: 10px;
  background: var(--surface-elevated);
  box-shadow: 0 10px 24px rgba(0, 0, 0, 0.22);
}

.mx-topbar__status-label {
  margin: 0 0 6px;
  font-size: 0.72rem;
  color: var(--text-secondary);
}

.mx-topbar__status-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: grid;
  gap: 4px;
}

.mx-topbar__status-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 0.78rem;
  color: var(--text-primary);
}

.mx-topbar__actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  /* #523：2px 会让相邻两个 44×44 命中区重叠 4px（38 视觉 + 2 间距）。
     调到 6px 后中心距正好 44，命中区相切不重叠。 */
  gap: 6px;
}

.mx-topbar__icon-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 38px;
  height: 38px;
  border: 0;
  border-radius: 11px;
  background: transparent;
  color: var(--text-secondary);
  -webkit-tap-highlight-color: transparent;
}

.mx-topbar__icon-btn:active {
  background: var(--surface-panel-muted);
  color: var(--text-primary);
}

.mx-topbar__icon {
  width: 21px;
  height: 21px;
}

/* 「隐藏 Agent 间对话」的斜杠：底色挖槽 + 灰色斜线（见模板里的说明）。 */
.mx-topbar__slash-halo {
  stroke: var(--mx-page-bg);
  stroke-width: 4.6px;
}

.mx-topbar__slash {
  stroke: currentColor;
  stroke-width: 2px;
}

.mx-topbar__search-field {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 8px;
  padding: 0 6px 0 10px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--surface-input);
  color: var(--text-secondary);
}

.mx-topbar__input {
  flex: 1 1 auto;
  min-width: 0;
  height: 36px;
  border: 0;
  background: transparent;
  color: var(--text-primary);
  /* 16px：iOS 上小于 16px 的输入框聚焦会整页放大 */
  font-size: 16px;
  font-family: inherit;
  outline: none;
}

.mx-topbar__input::-webkit-search-cancel-button {
  display: none;
}

.mx-topbar__count {
  flex: 0 0 auto;
  color: var(--text-tertiary);
  font-size: 0.72rem;
}

.mx-topbar__menu {
  position: absolute;
  top: calc(100% - 2px);
  left: 12px;
  min-width: 200px;
  max-width: calc(100% - 24px);
  padding: 6px;
  border: 1px solid var(--border-default);
  border-radius: 14px;
  background: var(--surface-elevated);
  box-shadow: var(--shadow-panel);
}

.mx-topbar__menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 9px 10px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: var(--text-primary);
  font-family: inherit;
  font-size: 0.9rem;
  text-align: left;
  -webkit-tap-highlight-color: transparent;
}

.mx-topbar__menu-item--active {
  background: var(--surface-panel-muted);
  font-weight: 600;
}

.mx-topbar__menu-name {
  flex: 1 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-topbar__check {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
  color: var(--state-success);
}
</style>
