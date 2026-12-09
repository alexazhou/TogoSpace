<script setup lang="ts">
import { computed } from 'vue';
import { getAgentAvatarUrl } from '../../avatar';
import type { AgentInfo } from '../../types';
import { displayName } from '../../utils';

/**
 * 群聊组合头像：把最多 4 个成员头像拼成一张室内头像。
 *
 * PC 房间列表（`RoomListSection`）与手机列表（`MobileRoomRow`）**共用这一份实现**：
 * 之前两端各写一套拼图规则，2 人时 PC 是对角拼、手机是左右切，3 人的跨行规则也不一致，
 * 同一间群聊在两端长得不一样。拼法（1/2/3/4 人的排布、缝宽、裁切方式）只在这里定义。
 *
 * 尺寸与形状由使用方用 prop 覆盖（默认值就是 PC 列表的规格：36px 圆角方形）：
 * 写成 inline 的 CSS 变量而不是让使用方改 class —— 后者要赌父组件 scoped 样式与
 * 子组件自带样式的先后顺序，这里不留这个不确定性。
 */
const props = withDefaults(defineProps<{
  /** 群成员（按 `room.agents` 顺序）。超过 4 个只取前 4 个：再多也看不出来。 */
  members: AgentInfo[];
  /** 容器边长，写进 `--collage-size`。 */
  size?: string;
  /** 容器圆角，写进 `--collage-radius`（手机列表传 `50%` 变圆形）。 */
  radius?: string;
}>(), {
  members: () => [],
  size: '36px',
  radius: '8px',
});

const tiles = computed<AgentInfo[]>(() => props.members.slice(0, 4));
</script>

<template>
  <span
    class="room-avatar-collage"
    :data-count="tiles.length"
    :style="{ '--collage-size': size, '--collage-radius': radius }"
  >
    <span v-for="member in tiles" :key="member.id ?? member.name" class="collage-cell">
      <img
        class="collage-tile"
        :src="getAgentAvatarUrl(member.name)"
        :alt="displayName(member)"
      >
    </span>
  </span>
</template>

<style scoped>
.room-avatar-collage {
  /* 默认值 = PC 列表的规格；使用方通过 prop 以 inline 变量覆盖（见 script 里的说明）。 */
  --collage-size: 36px;
  --collage-radius: 8px;
  display: grid;
  grid-template-columns: 1fr;
  grid-template-rows: 1fr;
  gap: 2px;
  box-sizing: border-box;
  width: var(--collage-size);
  height: var(--collage-size);
  padding: 1px;
  border-radius: var(--collage-radius);
  overflow: hidden;
  background: var(--surface-panel-muted);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--border-strong) 28%, transparent);
}

/* 2 人：两张头像各占一个对角，沿对角线裁开（不是左右/上下对半切）。 */
.room-avatar-collage[data-count='2'] {
  position: relative;
  display: block;
}

.room-avatar-collage[data-count='2'] .collage-cell {
  position: absolute;
  inset: 0;
  display: block;
  width: 100%;
  height: 100%;
}

.room-avatar-collage[data-count='2'] .collage-cell:first-child {
  clip-path: polygon(0 0, calc(100% - 1px) 0, 0 calc(100% - 1px));
}

.room-avatar-collage[data-count='2'] .collage-cell:last-child {
  clip-path: polygon(100% 1px, 100% 100%, 1px 100%);
}

/*
 * 对角两张头像各占约 70%（PC 36px 容器里的 24px 就是这一比例），按百分比写才能随
 * `--collage-size` 一起缩放，不把尺寸钉死在 PC 的那一档上。
 */
.room-avatar-collage[data-count='2'] .collage-cell:first-child .collage-tile {
  position: absolute;
  top: 0;
  left: 0;
  width: 70.6%;
  height: 70.6%;
}

.room-avatar-collage[data-count='2'] .collage-cell:last-child .collage-tile {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 70.6%;
  height: 70.6%;
}

/* 3 人：左列一张跨两行（自身保持正方形、垂直居中），右列上下各一张。 */
.room-avatar-collage[data-count='3'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}

.room-avatar-collage[data-count='3'] .collage-cell:first-child {
  grid-row: 1 / -1;
  align-self: center;
}

/* 4 人：2×2。 */
.room-avatar-collage[data-count='4'] {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
}

.collage-cell {
  display: flex;
  align-items: flex-end;
  justify-content: center;
  width: 100%;
  aspect-ratio: 1;
  overflow: hidden;
}

.collage-tile {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  object-position: center bottom;
}
</style>
