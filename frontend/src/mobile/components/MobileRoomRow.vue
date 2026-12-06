<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentAvatarUrl } from '../../avatar';
import { displayName, i18nText, formatRoomListTime } from '../../utils';
import { ROOM_TAG, type AgentInfo, type RoomState } from '../../types';
import { cleanRoomPreview } from '../utils/roomPreview';

/**
 * 手机端列表行（#492 标准 1/3）：通栏行 + 1px 分割线，不要独立卡片。
 *
 * 视觉规格来自 `docs/design/2026-12-06-mobile-ui-redesign/`：
 * 圆形头像（群聊为组合头像）→ 名称 + 置顶标记 + 群角标 → 时间；下一行 摘要 + 未读红点。
 * 「单」字胶囊按设计稿要点 3 移除，只保留群聊角标。
 */
const props = defineProps<{
  room: RoomState;
  /** 当前团队的成员表（用来把 `room.agents` 的 id 还原成头像/状态）。 */
  agents: AgentInfo[];
  /** 刚从聊天页返回时高亮该行（对应设计稿里首行的选中底色）。 */
  active: boolean;
}>();

const emit = defineEmits<{ (event: 'open', room: RoomState): void }>();

const { t } = useI18n();

const agentById = computed(() => {
  const map = new Map<number, AgentInfo>();
  for (const agent of props.agents) {
    if (typeof agent.id === 'number') {
      map.set(agent.id, agent);
    }
  }
  return map;
});

const members = computed<AgentInfo[]>(() => {
  const list: AgentInfo[] = [];
  for (const id of props.room.agents ?? []) {
    if (id <= 0) {
      continue;
    }
    const agent = agentById.value.get(id);
    if (agent) {
      list.push(agent);
    }
  }
  return list;
});

const isGroup = computed(() => props.room.room_type === 'group' || members.value.length > 1);
const isDeptRoom = computed(() => (props.room.tags ?? []).includes(ROOM_TAG.DEPT));
/** 组合头像最多拼 4 个，再多也看不出来（与 PC `groupRoomAvatars` 同一上限）。 */
const collageMembers = computed(() => members.value.slice(0, 4));

/**
 * 状态点 = **当前活动标记**（口径由小马哥 2026-12-06 定，不写死常亮）：
 * - 房间有正在进行的回合（`current_turn_agent_id` 非空，后端内存态、随 WS 实时变）→ 绿点；
 * - 空闲（`current_turn_agent_id === null`）→ **不亮点**；
 * - 单聊对方 `status === 'failed'` 且当前无活动 → 红点（与 PC 同一处语义：`status-failed`）。
 *
 * 为什么不用 `agent.status` 当绿点：仓库里**没有**网络在线字段（`grep online|presence` 在
 * `src/*.py` 0 命中），`idle` 只代表「实例已装载」，拿它当在线会变成一个几乎恒亮的假指示灯。
 * 群聊不画点：一个点无法表达多成员状态（活动是房间维度的，群聊也有 `current_turn_agent_id`，
 * 但设计稿的群聊行本就没有点）。
 */
const statusDot = computed<'active' | 'failed' | null>(() => {
  // 群聊行不画点（设计稿两版群聊行都没有点）：先判群聊，再判活动。
  if (isGroup.value) {
    return null;
  }
  if (props.room.current_turn_agent_id !== null && props.room.current_turn_agent_id !== undefined) {
    return 'active';
  }
  const agent = members.value[0];
  return agent && agent.status === 'failed' ? 'failed' : null;
});

const statusLabel = computed(() => {
  if (statusDot.value === 'active') {
    return t('mobile.agentActive');
  }
  return statusDot.value === 'failed' ? t('mobile.agentFailed') : '';
});

const title = computed(() => i18nText(props.room.i18n, 'room_name', props.room.room_name));

const pinned = computed(() => props.room.pin_order !== null && props.room.pin_order !== undefined);

// 私聊去掉「发送者: 」前缀（头像已表明是谁）；群聊保留（多成员要知道谁说的）。
const preview = computed(() => cleanRoomPreview(
  props.room.preview,
  { empty: t('message.noMessage'), symbolOnly: t('mobile.noPreviewText') },
  { keepSender: isGroup.value },
));

const timeText = computed(() => formatRoomListTime(props.room.last_message_time));

function avatarTitle(agent: AgentInfo): string {
  return displayName(agent);
}

function avatarUrl(agent: AgentInfo): string {
  return getAgentAvatarUrl(avatarTitle(agent));
}
</script>

<template>
  <button
    type="button"
    class="mx-row"
    :class="{ 'mx-row--active': active }"
    @click="emit('open', room)"
  >
    <span
      class="mx-row__avatar"
      :class="{ 'mx-row__avatar--collage': isGroup && collageMembers.length > 0 }"
      :data-count="isGroup ? collageMembers.length : 0"
    >
      <template v-if="isGroup && collageMembers.length > 0">
        <img
          v-for="member in collageMembers"
          :key="member.id ?? member.name"
          class="mx-row__collage-img"
          :src="avatarUrl(member)"
          :alt="avatarTitle(member)"
        >
      </template>
      <img
        v-else-if="members.length === 1"
        class="mx-row__avatar-img"
        :src="avatarUrl(members[0]!)"
        :alt="avatarTitle(members[0]!)"
      >
      <svg v-else class="mx-row__avatar-fallback" viewBox="0 0 24 24" aria-hidden="true">
        <path
          d="M4 6.5A2.5 2.5 0 0 1 6.5 4h7A2.5 2.5 0 0 1 16 6.5v4A2.5 2.5 0 0 1 13.5 13H9l-4 3.2V13A2.5 2.5 0 0 1 4 10.5z"
          fill="none"
          stroke="currentColor"
          stroke-width="1.6"
          stroke-linejoin="round"
        />
        <path
          d="M17.5 8.5h0A2.5 2.5 0 0 1 20 11v3a2.5 2.5 0 0 1-2.5 2.5H17v2.2L14 16"
          fill="none"
          stroke="currentColor"
          stroke-width="1.6"
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
      <span
        v-if="statusDot"
        class="mx-row__dot"
        :class="`mx-row__dot--${statusDot}`"
        role="img"
        :aria-label="statusLabel"
      ></span>
    </span>

    <span class="mx-row__body">
      <span class="mx-row__head">
        <span class="mx-row__name">{{ title }}</span>
        <svg v-if="pinned" class="mx-row__pin" viewBox="0 0 24 24" aria-hidden="true">
          <path
            d="M9.6 3h4.8l-.6 5.1 3.1 3.1v1.7h-4.3v7.4l-.9 1.2-.9-1.2v-7.4H6.5v-1.7l3.1-3.1z"
            fill="currentColor"
          />
        </svg>
        <span v-if="isGroup" class="mx-row__group-badge">
          {{ isDeptRoom ? t('room.deptGroup') : t('mobile.groupBadge') }}
        </span>
        <span class="mx-row__time">{{ timeText }}</span>
      </span>
      <span class="mx-row__sub">
        <span class="mx-row__preview">{{ preview }}</span>
        <span
          v-if="room.unread > 0"
          class="mx-row__unread"
          :aria-label="t('mobile.unreadCount', { count: room.unread })"
        >{{ room.unread > 99 ? '99+' : room.unread }}</span>
      </span>
    </span>
  </button>
</template>

<style scoped>
/* 通栏行：没有卡片边框和圆角，只用 1px 分割线与相邻行分开（设计稿要点 1）。
 *
 * 尺寸全部按设计稿实测换算（`docs/design/2026-12-06-mobile-ui-redesign/mobile_ui_light_concept.jpg`，
 * 屏幕内容宽 490px ↔ 393 CSS px ⇒ 1 CSS px = 1.2468 设计 px）：
 *   行距 102px→82、头像直径 73px→58、头像左内边距 19px→15、头像-文字间距 18px→14、
 *   标题字高 18px→14.4（⇒ 17px 字号）、摘要字高 16px→12.8（⇒ 15px 字号）。
 */
.mx-row {
  display: flex;
  align-items: center;
  gap: 14px;
  width: 100%;
  min-height: 82px;
  padding: 12px 16px;
  border: 0;
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: left;
  -webkit-tap-highlight-color: transparent;
  transition: background 0.12s ease;
}

/* 行与行之间的分割线由列表容器的 `<li>` 负责（见 `MobileRoomListPage` 的 `.mx-rooms > li`）：
   写在这里的 `:last-child` 会命中**每一行**，因为 `.mx-row` 在各自的 `<li>` 里恒为唯一子元素。 */

.mx-row:active {
  background: var(--surface-panel-muted);
}

/* 选中行（设计稿首行那种）：**内缩约 7px 的圆角卡片 + 淡蓝底**，
   不是通栏染色——设计稿实测 x 内缩 9 设计 px（≈7 CSS px）、圆角 ≈16 CSS px、
   底色 #eaf4fe（浅色）/ #28303b（深色）。 */
.mx-row--active {
  /* 不能写 `width: auto`：行内是 nowrap 的摘要，shrink-to-fit 会把按钮撑到内容宽度
     （实测 11394px，右侧时间/未读直接被推出屏幕）。按可用宽度减两侧 7px 内缩。 */
  width: calc(100% - 14px);
  margin: 0 7px;
  border-radius: 16px;
  background: var(--mx-row-selected-bg);
}

.mx-row__avatar {
  position: relative;
  flex: 0 0 auto;
  width: 58px;
  height: 58px;
  border-radius: 50%;
  overflow: visible;
}

.mx-row__avatar-img {
  width: 100%;
  height: 100%;
  box-sizing: border-box;
  padding: 10px 5px 0;
  border-radius: 50%;
  object-fit: contain;
  object-position: center bottom;
  image-rendering: pixelated;
  background: var(--surface-chip);
}

.mx-row__avatar-fallback {
  width: 100%;
  height: 100%;
  padding: 9px;
  box-sizing: border-box;
  border-radius: 50%;
  background: var(--surface-chip);
  color: var(--text-secondary);
}

/* 群聊组合头像：最多 4 个成员头像拼在圆形裁切里。
   网格按人数自适应，避免 2 人时留下两个空格子（截图上会像一条灰底残条）：
   2 人 → 一行两列；3 人 → 左一跨两行 + 右侧两个；4 人 → 2×2。 */
.mx-row__avatar--collage {
  display: grid;
  gap: 2px;
  padding: 0;
  border-radius: 50%;
  overflow: hidden;
  /* 用页面底色填缝，避免圆形头像之间的间隔露出灰色底线 */
  background: var(--mx-page-bg);
  grid-template-columns: repeat(2, 1fr);
  grid-auto-rows: 1fr;
}

.mx-row__avatar--collage[data-count='2'] {
  grid-template-columns: repeat(2, 1fr);
  grid-template-rows: 1fr;
}

.mx-row__avatar--collage[data-count='3'] .mx-row__collage-img:first-child {
  grid-row: span 2;
}

.mx-row__collage-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

/* 状态点：贴头像右下角，描边用**行底色**把点从头像上「抠」出来。
 * 底色必须是 `--mx-page-bg`（页面白/深底）——用 PC 的 `--surface-page` 会在白底行上
 * 画出一圈 #f2f2f2 灰边。选中行是 #eaf4fe 卡片，两者差一点点，这里按页面底色取。 */
.mx-row__dot {
  position: absolute;
  right: -1px;
  bottom: -1px;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 2px solid var(--mx-page-bg);
}

.mx-row__dot--active {
  background: var(--state-success);
  /* 活动标记给一点呼吸感（与 PC `.room-avatar-status.status-active` 同语义） */
  animation: mx-row-dot-pulse 1.8s ease-in-out infinite;
}

@keyframes mx-row-dot-pulse {
  0%,
  100% {
    opacity: 1;
  }

  50% {
    opacity: 0.45;
  }
}

.mx-row__dot--failed {
  background: var(--state-danger);
}

.mx-row__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.mx-row__head {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.mx-row__name {
  overflow: hidden;
  color: var(--text-primary);
  font-size: 1.0625rem; /* 17px */
  font-weight: 600;
  letter-spacing: 0.01em;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mx-row__pin {
  flex: 0 0 auto;
  width: 13px;
  height: 13px;
  color: var(--text-tertiary);
}

.mx-row__group-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 7px;
  background: var(--surface-chip);
  color: var(--text-secondary);
  font-size: 0.64rem;
  font-weight: 600;
  line-height: 1.5;
}

.mx-row__time {
  flex: 0 0 auto;
  margin-left: auto;
  color: var(--text-tertiary);
  font-size: 0.75rem; /* 12px */
  white-space: nowrap;
}

.mx-row__sub {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.mx-row__preview {
  flex: 1 1 auto;
  overflow: hidden;
  color: var(--text-secondary);
  font-size: 0.9375rem; /* 15px */
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 未读红点与时间戳右对齐（设计稿要点 3）：两行右边缘同一列。 */
.mx-row__unread {
  flex: 0 0 auto;
  min-width: 19px;
  padding: 1px 5px;
  border-radius: 10px;
  background: var(--state-danger);
  color: #fff;
  font-size: 0.66rem;
  font-weight: 700;
  line-height: 1.5;
  text-align: center;
}
</style>
