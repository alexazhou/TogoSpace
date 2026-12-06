import { ref, type Ref } from 'vue';

/**
 * 「刚打开过的会话」——列表页与聊天页之间来回时用来给该行加选中底色（设计稿首行的淡蓝底）。
 *
 * **为什么放在模块作用域、而不是列表页组件的 `ref`**：`MobileApp.vue` 是裸 `<RouterView />`
 * （没有 `KeepAlive`），从聊天页 `history.back()` 回来时列表页会**重新挂载**，组件内的 ref
 * 归零 —— 那样写出来的高亮是**不可达代码**（实测 back 后 `.mx-row--active` 恒为 0 个）。
 * 模块作用域随 SPA 生命周期存活，页面级状态不因路由切换丢失。
 *
 * **仍然不伪造冷启动高亮**：模块作用域只在整页刷新时清空，刷新后没有「当前会话」语义，
 * 也就不高亮——这是刻意的（不落盘、不臆造选中态）。
 */
const lastOpenedRoomId = ref<number | null>(null);

export function useLastOpenedRoom(): {
  lastOpenedRoomId: Ref<number | null>;
  markRoomOpened: (roomId: number) => void;
  clearLastOpenedRoom: () => void;
} {
  return {
    lastOpenedRoomId,
    markRoomOpened: (roomId: number) => { lastOpenedRoomId.value = roomId; },
    clearLastOpenedRoom: () => { lastOpenedRoomId.value = null; },
  };
}
