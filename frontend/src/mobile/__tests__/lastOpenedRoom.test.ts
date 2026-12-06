import { describe, expect, it } from 'vitest';
import { useLastOpenedRoom } from '../composables/useLastOpenedRoom';

describe('useLastOpenedRoom（列表页 ↔ 聊天页返回后的选中行）', () => {
  it('状态跨「组件重新挂载」存活：第二次取到的就是同一个 ref', () => {
    const first = useLastOpenedRoom();
    first.clearLastOpenedRoom();
    first.markRoomOpened(38);
    // 列表页从聊天页 back 回来会重新挂载，`useLastOpenedRoom()` 再调一次
    const second = useLastOpenedRoom();
    expect(second.lastOpenedRoomId.value).toBe(38);
  });

  it('clear 之后读到 null（切团队 / 首屏不高亮）', () => {
    const a = useLastOpenedRoom();
    a.markRoomOpened(7);
    const b = useLastOpenedRoom();
    b.clearLastOpenedRoom();
    expect(a.lastOpenedRoomId.value).toBeNull();
    expect(b.lastOpenedRoomId.value).toBeNull();
  });

  it('模块作用域不是数组/对象副本：两次调用共享同一引用', () => {
    expect(useLastOpenedRoom().lastOpenedRoomId).toBe(useLastOpenedRoom().lastOpenedRoomId);
  });
});
