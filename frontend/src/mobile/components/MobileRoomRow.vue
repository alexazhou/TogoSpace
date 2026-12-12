<script setup lang="ts">
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { getAgentAvatarUrl } from '../../avatar';
import RoomAvatarCollage from '../../components/ui/RoomAvatarCollage.vue';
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
 * 状态点口径**与 PC 一致**（#538，Operator 2026-12-12 21:18 拍板「绿点对齐 PC 端口径」）。
 *
 * 参照实现：`components/console/RoomListSection.vue` 的 `privateRoomAgent()` +
 * 模板里的 `.room-avatar-status`，即**只认单聊房（`room_type === 'private'` 且恰好 1 名成员）**，
 * 按这名成员自身的 `agent.status` 决定：
 * - `active` → 绿点（带脉冲）；
 * - `failed` → 红点；
 * - 其余（`idle` / `closed`）→ 不画点；
 * - 群聊无论成员什么状态都不画点（PC 群聊也不画）。
 *
 * 旧口径（2026-12-06 定，本单已覆盖）：房间 `current_turn_agent_id` 非空才亮。它的语义是
 * 「这个房间正在跑回合」，比 PC 的「这名 Agent 在干活」窄一层——Agent 在别的房间/任务上
 * 干活时 PC 亮、手机不亮，就是 Operator 报的现象。
 *
 * **已知风险（本单要求照实上报，不许自行折中）**：`active` 的语义是「该 Agent 的消费循环
 * 正在处理 job」，不是「网络在线」。已核后端 `agentService/jobConsumer.py`：循环体每次迭代
 * 先 `_set_status(ACTIVE)`，退出（含 `job is None` break）后走「清理逻辑」`_set_status(IDLE)`，
 * 异常路径置 `FAILED` 后 break ⇒ **不会常亮**。`failed` 则会一直保持到该 Agent 下次开跑或
 * 状态被更新，这是 PC 现有表现，手机对齐后同样如此（不是本单引入）。
 */
const statusDot = computed<'active' | 'failed' | null>(() => {
  // 与 PC `privateRoomAgent()` 同口径：非单聊房（含群聊）一律不画点。
  if (props.room.room_type !== 'private' || members.value.length !== 1) {
    return null;
  }
  const agent = members.value[0];
  if (!agent) {
    return null;
  }
  if (agent.status === 'active') {
    return 'active';
  }
  return agent.status === 'failed' ? 'failed' : null;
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

/**
 * #535：头像按**内部名** `agent.name` 取，与 PC 同口径。
 * 原先传的是 `avatarTitle()`（展示名，随语言变）⇒ 内部名 ≠ 展示名的成员两端头像不同；
 * 展示名仍用于 `alt`（可读性），不影响取图。
 */
function avatarUrl(agent: AgentInfo): string {
  return getAgentAvatarUrl(agent.name);
}
</script>

<template>
  <button
    type="button"
    class="mx-row"
    :class="{ 'mx-row--active': active }"
    @click="emit('open', room)"
  >
    <span class="mx-row__avatar">
      <!-- 组合头像与 PC 列表共用一份实现（`ui/RoomAvatarCollage.vue`），拼法不再两端各写一套；
           这里只把规格覆盖成手机列表的 58px 圆形。 -->
      <RoomAvatarCollage
        v-if="isGroup && collageMembers.length > 0"
        :members="collageMembers"
        size="100%"
        radius="50%"
      />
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
        <!-- 置顶图标与 PC 列表（`RoomListSection` 的 `.room-pin-mark`）用同一枚图钉，
             不再各画一套（之前的手机版是自绘的细针，形状对不上）。 -->
        <svg v-if="pinned" class="mx-row__pin" viewBox="0 0 24 24" aria-hidden="true">
          <path
            d="M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3Z"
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

/* 单聊头像：头像图本身就是「底色 + 半身像」的方形图，直接铺满圆形头像位即可。
   之前给它加了 `padding: 10px 5px 0` + `--surface-chip` 底色 + `contain`，
   结果方块图缩小后在圆里露出一圈灰边，看着像「奇怪的填充」。 */
.mx-row__avatar-img {
  display: block;
  width: 100%;
  height: 100%;
  border-radius: 50%;
  object-fit: cover;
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

/* 状态点：#538 起来与 PC `.room-avatar-status` 对齐规格。
 *
 * **尺寸 7px + 2.5px 光环**（改前是本端自己定的 13px + 2px 行底色描边）：Operator 明确要求
 * 「点位、大小、颜色语义（7px + 2.5px 光环 + active 脉冲）也要对齐 PC」，所以描边不再是
 * `border`（会把 7px 吃成 3px 芯），改用 PC 那套外扩 `box-shadow` 光环。
 *
 * 点位**保留本端的头像右下角贴边（absolute）**，没有复制 PC 的流内定位：PC 的
 * `.room-avatar-status` 在 `.room-avatar-slot` 里是**流式子元素**（`position` 未声明），
 * 会换行落到 36px 头像**下方**——那是布局副产品，不是可复用的设计规格；手机端头像是 58px
 * 圆形，右下角贴边才是设计稿要的效果。这一条属「保留本端点位」，已在交付说明里写明。 */
.mx-row__dot {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

/* 与 PC 完全同参：绿 + 24% 绿光环 + `room-avatar-pulse` 1.6s（opacity 1→0.65 / scale 1→0.86）。 */
.mx-row__dot--active {
  background: var(--state-success);
  box-shadow: 0 0 0 2.5px color-mix(in srgb, var(--state-success) 24%, transparent);
  animation: mx-row-dot-pulse 1.6s ease-in-out infinite;
}

@keyframes mx-row-dot-pulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }

  50% {
    opacity: 0.65;
    transform: scale(0.86);
  }
}

.mx-row__dot--failed {
  background: var(--state-danger);
  box-shadow: 0 0 0 2.5px color-mix(in srgb, var(--state-danger) 24%, transparent);
}

@media (prefers-reduced-motion: reduce) {
  .mx-row__dot--active {
    animation: none;
  }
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

/* #538：与 PC `.room-pin-mark svg` 同为 45°（正视图钉像「向上箭头」，转成斜插进桌面的样子
   才读得出「被钉住了」；PC 那侧的完整理由写在 `RoomListSection.vue` 的 `.room-pin-mark` 注释里）。
   尺寸/颜色沿用本端：13px / `--text-tertiary`（PC 是 12px / `--text-secondary`，本单只对齐倾角）。 */
.mx-row__pin {
  flex: 0 0 auto;
  width: 13px;
  height: 13px;
  color: var(--text-tertiary);
  transform: rotate(45deg);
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
