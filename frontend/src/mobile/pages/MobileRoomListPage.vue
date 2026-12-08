<script setup lang="ts">
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import MobileNewRoomSheet from '../components/MobileNewRoomSheet.vue';
import MobileRoomRow from '../components/MobileRoomRow.vue';
import MobileTopBar from '../components/MobileTopBar.vue';
import { useLastOpenedRoom } from '../composables/useLastOpenedRoom';
import { useMobileRuntime } from '../composables/useMobileRuntime';
import { useLocalStorageState } from '../../composables/useLocalStorageState';
import { useTeamAgents, useTeamRooms } from '../../realtime/selectors';
import { loadTeamRooms } from '../../realtime/runtimeActions';
import { sortRoomsForSidebar } from '../../realtime/roomOrdering';
import { i18nText } from '../../utils';
import { teams } from '../../teamStore';
import type { RoomState } from '../../types';

/**
 * 「隐藏 Agent 间对话」开关（#513，对齐 PC）。
 *
 * 三处刻意与 PC **同源**，而不是各写一套：
 * 1. **存储键**：`console-show-agent-chats`，与 `ConsoleSidebarPanel.vue` 是同一个 localStorage 项
 *    （PC 的开关就是纯本地存储，没有后端字段）⇒ 任一端改过，另一端进入页面即读到同一值；
 *    本单不新增后端字段，也不做「跨设备同步」（PC 本来也没有）。
 * 2. **解析规则**：只有 `'true'` / `'false'` 是可用的落盘值，其它一律当没存过（默认显示）——
 *    与 PC 的 `parse` 逐字一致，避免两端对脏值判定不同。
 * 3. **「全机器人房间」口径**：`!room.agents.includes(-1)`，即成员里没有 `-1`（当前用户）的房间。
 *    PC 的 `ConsoleSidebarPanel.hiddenAgentChatCount` 与 `ConsoleRoomListPanel` 的过滤都用这一条。
 */
const SHOW_AGENT_CHATS_STORAGE_KEY = 'console-show-agent-chats';

/**
 * 手机端会话列表（#492）。
 *
 * 结构：紧凑顶栏（团队切换 / 搜索 / 新建 / 主题）→ 通栏列表行 → 底部 tab（由 MobileApp 渲染）。
 * 视觉规格唯一来源是 `docs/design/2026-12-06-mobile-ui-redesign/`；数据、排序、成员解析全部
 * 复用 PC 同一套（`sortRoomsForSidebar` / `useTeamRooms` / `useTeamAgents`），这里不做二次派生。
 */
const router = useRouter();
const { t } = useI18n();
const { teamId, ready, error, switchTeam } = useMobileRuntime();

const rooms = useTeamRooms(teamId);
const agents = useTeamAgents(teamId);

const orderedRooms = computed<RoomState[]>(() => sortRoomsForSidebar(rooms.value, agents.value));

const showAgentChatsStorage = useLocalStorageState<boolean>(SHOW_AGENT_CHATS_STORAGE_KEY, {
  parse: (raw) => (raw === 'true' ? true : raw === 'false' ? false : null),
});
const showAgentChats = ref(showAgentChatsStorage.read() ?? true);

/** 与 PC 同口径：成员里没有 `-1`（当前用户）的房间 = Agent 之间的对话。 */
const hiddenAgentChatCount = computed(() => rooms.value.filter((room) => !room.agents.includes(-1)).length);

/**
 * 开关文案直接复用 PC 的两个键，且语义与 PC 一致：
 * - 显示中（`showAgentChats=true`）→ 显示「隐藏 Agent 间对话」（下一步动作是隐藏）；
 * - 隐藏中（`false`）→ 显示「显示 Agent 间对话（已隐藏 N 个）」。
 * 手机端没有 hover title，所以这段文案是**可见**的——正好承担「已隐藏 N 个」的可读反馈。
 */
const agentChatToggleLabel = computed(() =>
  showAgentChats.value
    ? t('console.hideAgentChats')
    : t('console.showAgentChats', { count: hiddenAgentChatCount.value }),
);

function toggleAgentChats(): void {
  showAgentChats.value = !showAgentChats.value;
  showAgentChatsStorage.write(showAgentChats.value);
}

/**
 * 开关过滤与搜索是**两级**：先按「是否隐藏 Agent 间对话」筛，再按关键词筛。
 * 顺序不能反——搜索的「无匹配」提示只该在用户输了关键词时出现，而「全被隐藏」是开关态的结果。
 */
const agentChatFilteredRooms = computed<RoomState[]>(() =>
  showAgentChats.value
    ? orderedRooms.value
    : orderedRooms.value.filter((room) => room.agents.includes(-1)),
);

const query = ref('');
const normalizedQuery = computed(() => query.value.trim().toLowerCase());

/**
 * 搜索：**本地过滤房间名**（口径由小马哥定：不加后端接口）。`/rooms/list.json` 已把当前团队
 * 的全部房间放在 store 里，这里只在内存里过一遍 `i18nText(room.i18n, 'room_name')`。
 * 不搜消息正文——那是另一个量级的检索，需要后端接口，另单。
 */
const visibleRooms = computed<RoomState[]>(() => {
  const needle = normalizedQuery.value;
  if (!needle) {
    return agentChatFilteredRooms.value;
  }
  return agentChatFilteredRooms.value.filter((room) => (
    i18nText(room.i18n, 'room_name', room.room_name).toLowerCase().includes(needle)
  ));
});

const searching = computed(() => normalizedQuery.value.length > 0);

/**
 * 刚打开的会话：列表 ↔ 聊天之间来回时高亮该行（对应设计稿里首行的选中底色）。
 * **状态在模块作用域**（见 `useLastOpenedRoom`）——列表页从聊天页 back 回来会重新挂载，
 * 放组件 ref 里会归零、高亮永远不出现（#492 李哥实测钉死）。
 * 整页刷新后仍清空：没有「当前会话」语义就不高亮，不落盘、不伪造。
 */
const { lastOpenedRoomId, markRoomOpened, clearLastOpenedRoom } = useLastOpenedRoom();

const sheetOpen = ref(false);

const teamAgents = computed(() => agents.value.filter((agent) => typeof agent.id === 'number' && agent.id > 0));

function openRoom(room: RoomState): void {
  markRoomOpened(room.room_id);
  void router.push({ name: 'mobile-chat', params: { roomId: String(room.room_id) } });
}

async function onTeamSwitch(nextTeamId: number): Promise<void> {
  clearLastOpenedRoom();
  await switchTeam(nextTeamId);
}

async function onRoomCreated(roomName: string): Promise<void> {
  sheetOpen.value = false;
  if (teamId.value === null) {
    return;
  }
  // 房间 id 只有重拉列表后才拿得到（创建接口只回 room_name），与 PC CreateRoomDialog 同一做法。
  const nextRooms = await loadTeamRooms(teamId.value);
  const created = nextRooms.find((room) => room.room_name === roomName) ?? null;
  if (created) {
    openRoom(created);
  }
}

// 供模板判断用（避免在模板里写业务条件表达式）
function rowActive(room: RoomState): boolean {
  return room.room_id === lastOpenedRoomId.value;
}

</script>

<template>
  <section class="mx-page">
    <MobileTopBar
      v-model:query="query"
      :teams="teams"
      :team-id="teamId"
      :result-count="searching ? visibleRooms.length : null"
      @switch-team="onTeamSwitch"
      @new-room="sheetOpen = true"
    />

    <div class="mx-page__body mx-page__body--flush">
      <!-- #513「隐藏 Agent 间对话」：一条整行可点的开关，文案与 PC 的 title 同源
           （显示中 = 「隐藏 Agent 间对话」；隐藏中 = 「显示 Agent 间对话（已隐藏 N 个）」）。 -->
      <button
        v-if="ready && !error"
        type="button"
        class="mx-agent-chat-toggle"
        :class="{ 'mx-agent-chat-toggle--on': !showAgentChats }"
        :aria-pressed="!showAgentChats"
        :aria-label="agentChatToggleLabel"
        data-testid="agent-chat-toggle"
        @click="toggleAgentChats"
      >
        <span class="mx-agent-chat-toggle__icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="17" height="17">
            <path
              d="M4 5.5A2.5 2.5 0 0 1 6.5 3h11A2.5 2.5 0 0 1 20 5.5v8A2.5 2.5 0 0 1 17.5 16H9l-5 4v-4.2A2.5 2.5 0 0 1 4 13.5z"
              fill="none"
              stroke="currentColor"
              stroke-width="1.6"
              stroke-linejoin="round"
            />
            <path v-if="!showAgentChats" d="M4 20 20 4" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
          </svg>
        </span>
        <span class="mx-agent-chat-toggle__label">{{ agentChatToggleLabel }}</span>
      </button>

      <p v-if="!ready && !error" class="mx-hint">{{ t('room.syncing') }}</p>
      <p v-else-if="error" class="mx-hint mx-hint--error">{{ error }}</p>
      <p v-else-if="visibleRooms.length === 0 && searching" class="mx-hint">{{ t('console.noMatchingRooms') }}</p>
      <p v-else-if="visibleRooms.length === 0 && !showAgentChats" class="mx-hint">
        {{ t('mobile.agentChatsAllHidden', { count: hiddenAgentChatCount }) }}
      </p>
      <p v-else-if="orderedRooms.length === 0" class="mx-hint">{{ t('room.noRooms') }}</p>

      <ul v-else class="mx-rooms">
        <li v-for="room in visibleRooms" :key="room.room_id">
          <MobileRoomRow
            :room="room"
            :agents="teamAgents"
            :active="rowActive(room)"
            @open="openRoom"
          />
        </li>
      </ul>
    </div>

    <MobileNewRoomSheet
      v-if="sheetOpen"
      :team-id="teamId"
      :agents="teamAgents"
      @close="sheetOpen = false"
      @created="onRoomCreated"
    />
  </section>
</template>

<style scoped>
/* 列表自带左右内边距（行要通栏、分割线通栏），所以这里把 .mx-page__body 的 padding 归零。 */
.mx-page__body--flush {
  padding: 0 0 8px;
}

.mx-rooms {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}

/* #513 开关行：整行可点（触控区足够大），底色与列表区分但不抢眼。
 * 隐藏态（--on）用 info 色描边提示「列表被筛过」，避免用户以为房间消失了。 */
.mx-agent-chat-toggle {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 11px 16px;
  border: 0;
  border-bottom: 1px solid var(--mx-row-divider);
  background: transparent;
  color: var(--text-tertiary);
  font-family: inherit;
  font-size: 0.8rem;
  text-align: left;
  -webkit-tap-highlight-color: transparent;
}

.mx-agent-chat-toggle:active {
  background: var(--surface-panel-muted);
}

.mx-agent-chat-toggle--on {
  color: var(--state-info);
}

.mx-agent-chat-toggle__icon {
  display: flex;
  flex: 0 0 auto;
}

.mx-agent-chat-toggle__label {
  flex: 1 1 auto;
  min-width: 0;
}

/* 行间 1px 分割线（设计稿要点 1；色值见 `styles/mobile.css` 的 `--mx-row-divider`）。
 *
 * 两条容易踩的坑，都按实测钉住了：
 * 1. **不能写在 `.mx-row` 上**：`<li><button class="mx-row">` 里 `.mx-row` 是每个 li 的
 *    唯一子元素，行上任何 `:last-child` 都会命中全部行（= 一条线都不显示）；放 `<li>` 上才对。
 * 2. **左侧要内缩到文字列**：设计稿实测分割线从 x=108 设计 px 起（≈87 CSS px），
 *    正好等于 左内边距16 + 头像58 + 间距14 = 88px，也就是"线从文字列开始、不穿过头像"。
 *    所以用 li 的 `::after` 画线（绝对定位，不影响行高）：left 88px、right 0。
 */
.mx-rooms > li {
  position: relative;
}

.mx-rooms > li::after {
  content: '';
  position: absolute;
  right: 0;
  bottom: 0;
  left: 88px;
  height: 1px;
  background: var(--mx-row-divider);
}

.mx-rooms > li:last-child::after {
  display: none;
}

/* 选中行是卡片（内缩 + 圆角），它自己就是分隔符，不画细线。 */
.mx-rooms > li:has(.mx-row--active)::after {
  display: none;
}
</style>
