import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { ref } from 'vue';
import MobileChatPage from '../pages/MobileChatPage.vue';
import i18n from '../../i18n';
import {
  applyRealtimeEvent,
  clearRuntimeStore,
  getRoomEntry,
  seedRoomMessages,
  seedTeamRooms,
} from '../../realtime/runtimeStore';
import type { MessageInfo, RoomState } from '../../types';

/**
 * 对话页集成测试（#501）。
 *
 * 只 mock「外部世界」：后端接口（`api`）、数据装配（`runtimeActions`）、团队上下文
 * （`useMobileRuntime`）。**store / selectors / 组件全是真的**——这样下面这些断言证明的是
 * 「页面真的接在这套运行时上」：
 * - 历史消息来自 `loadRoomMessagesState`，实时消息来自 store 的 `applyRealtimeEvent`
 *   （页面没有把消息快照进本地 ref，所以「无需刷新即可见」是接线正确性的结果）；
 * - 发送走 `postRoomMessage`，失败保留草稿并可重试。
 */
const TEAM_ID = 1;
const ROOM_ID = 5;

const postRoomMessageMock = vi.fn();
const loadRoomMessagesStateMock = vi.fn();
const loadOlderRoomMessagesStateMock = vi.fn();

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  postRoomMessage: (...args: unknown[]) => postRoomMessageMock(...args),
}));

vi.mock('../../realtime/runtimeActions', () => ({
  loadRoomMessagesState: (...args: unknown[]) => loadRoomMessagesStateMock(...args),
  loadOlderRoomMessagesState: (...args: unknown[]) => loadOlderRoomMessagesStateMock(...args),
}));

const teamIdRef = ref<number | null>(TEAM_ID);
vi.mock('../composables/useMobileRuntime', () => ({
  useMobileRuntime: () => ({
    teamId: teamIdRef,
    ready: ref(true),
    error: ref(null),
    bootstrap: vi.fn(),
    switchTeam: vi.fn(),
    teardown: vi.fn(),
  }),
}));

const stubs = {
  MarkdownContent: { props: ['content'], template: '<div class="md">{{ content }}</div>' },
};

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 3,
    sender_display_name: '小马哥',
    content: '历史消息一',
    time: '2026-12-06 17:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

function room(overrides: Partial<RoomState> = {}): RoomState {
  return {
    room_id: ROOM_ID,
    room_name: '研发群',
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    agents: [3],
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
    ...overrides,
  };
}

async function mountPage() {
  const wrapper = mount(MobileChatPage, {
    props: { roomId: ROOM_ID },
    global: { plugins: [i18n], stubs },
  });
  await flushPromises();
  return wrapper;
}

const renderedContents = (wrapper: Awaited<ReturnType<typeof mountPage>>) => (
  wrapper.findAll('.mx-msg__bubble').map((node) => node.text())
);

beforeEach(() => {
  clearRuntimeStore();
  postRoomMessageMock.mockReset();
  loadRoomMessagesStateMock.mockReset();
  loadOlderRoomMessagesStateMock.mockReset();
  teamIdRef.value = TEAM_ID;

  seedTeamRooms(TEAM_ID, [room()]);

  loadRoomMessagesStateMock.mockImplementation(async (_teamId: number, roomId: number) => {
    const messages = [
      message({ db_id: 1, content: '历史消息一', seq: 1, time: '2026-12-06 17:00:00' }),
      message({ db_id: 2, content: '历史消息二', seq: 2, time: '2026-12-06 17:00:30' }),
    ];
    seedRoomMessages(roomId, messages, { hasMoreHistory: true });
    return messages;
  });
});

describe('mobile/pages/MobileChatPage', () => {
  it('进房间即装载历史消息，按顺序渲染真实内容', async () => {
    const wrapper = await mountPage();

    expect(loadRoomMessagesStateMock).toHaveBeenCalledWith(TEAM_ID, ROOM_ID);
    expect(renderedContents(wrapper)).toEqual(['历史消息一', '历史消息二']);
    // 有消息就不能出现空态（交付标准 6）。
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(false);
  });

  it('实时消息由 store 推进，页面不刷新即可见（交付标准 3/4）', async () => {
    const wrapper = await mountPage();
    expect(renderedContents(wrapper)).toHaveLength(2);

    // 模拟 WS 推来一条别人的消息：走真实的 store 入口，不碰页面内部状态。
    applyRealtimeEvent({
      type: 'message',
      teamId: TEAM_ID,
      roomId: ROOM_ID,
      roomName: '研发群',
      message: message({
        db_id: 3,
        sender_id: 4,
        sender_display_name: '李哥',
        content: '实时到达的一条',
        seq: 3,
        time: '2026-12-06 17:01:00',
      }),
    });
    await flushPromises();

    expect(renderedContents(wrapper)).toEqual(['历史消息一', '历史消息二', '实时到达的一条']);
    // 只是新增，不重载：证明「无需手动刷新」不是靠重新拉接口。
    expect(loadRoomMessagesStateMock).toHaveBeenCalledTimes(1);
  });

  it('连续多条实时消息全部落地且顺序正确（交付标准 4）', async () => {
    const wrapper = await mountPage();

    for (let index = 0; index < 5; index += 1) {
      applyRealtimeEvent({
        type: 'message',
        teamId: TEAM_ID,
        roomId: ROOM_ID,
        roomName: '研发群',
        message: message({
          db_id: 100 + index,
          sender_id: 4,
          sender_display_name: '李哥',
          content: `连发 ${index}`,
          seq: 10 + index,
          time: `2026-12-06 17:0${index + 1}:00`,
        }),
      });
    }
    await flushPromises();

    expect(renderedContents(wrapper).slice(2)).toEqual([
      '连发 0', '连发 1', '连发 2', '连发 3', '连发 4',
    ]);
  });

  it('发送成功：调用接口、清空草稿，消息经实时通道出现在列表末尾', async () => {
    postRoomMessageMock.mockImplementation(async () => {
      applyRealtimeEvent({
        type: 'message',
        teamId: TEAM_ID,
        roomId: ROOM_ID,
        roomName: '研发群',
        message: message({
          db_id: 9,
          sender_id: -1,
          sender_display_name: '我',
          content: '我发的一条',
          seq: 20,
          time: '2026-12-06 17:05:00',
        }),
      });
    });

    const wrapper = await mountPage();
    const textarea = wrapper.find('textarea');
    await textarea.setValue('我发的一条');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(postRoomMessageMock).toHaveBeenCalledWith(ROOM_ID, '我发的一条', false, []);
    expect((textarea.element as HTMLTextAreaElement).value).toBe('');
    expect(renderedContents(wrapper)[renderedContents(wrapper).length - 1]).toBe('我发的一条');
  });

  it('发送失败：显示提示、草稿不丢、再按一次就是重试（交付标准 5）', async () => {
    postRoomMessageMock.mockRejectedValueOnce(new Error('network down'));

    const wrapper = await mountPage();
    const textarea = wrapper.find('textarea');
    await textarea.setValue('会失败的一条');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(wrapper.find('.mx-composer__error').exists()).toBe(true);
    // 草稿保留：用户可以再按一次发送重试，不会静默丢消息。
    expect((textarea.element as HTMLTextAreaElement).value).toBe('会失败的一条');

    postRoomMessageMock.mockResolvedValueOnce(undefined);
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(postRoomMessageMock).toHaveBeenCalledTimes(2);
    expect(postRoomMessageMock).toHaveBeenLastCalledWith(ROOM_ID, '会失败的一条', false, []);
    expect(wrapper.find('.mx-composer__error').exists()).toBe(false);
    expect((textarea.element as HTMLTextAreaElement).value).toBe('');
  });

  it('真空房间才显示空态', async () => {
    loadRoomMessagesStateMock.mockImplementation(async (_teamId: number, roomId: number) => {
      seedRoomMessages(roomId, [], { hasMoreHistory: false });
      return [];
    });

    const wrapper = await mountPage();
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(true);
    expect(wrapper.findAll('.mx-msg')).toHaveLength(0);
  });

  it('上翻到顶向页面要更早一页，页面转调 loadOlderRoomMessagesState', async () => {
    const wrapper = await mountPage();
    loadOlderRoomMessagesStateMock.mockImplementation(async () => []);

    const viewport = wrapper.find('.mx-stream').element as HTMLElement;
    Object.defineProperty(viewport, 'scrollHeight', { configurable: true, get: () => 800 });
    Object.defineProperty(viewport, 'clientHeight', { configurable: true, get: () => 400 });
    Object.defineProperty(viewport, 'scrollTop', { configurable: true, get: () => 0, set: () => {} });

    await wrapper.find('.mx-stream').trigger('scroll');
    await flushPromises();

    expect(loadOlderRoomMessagesStateMock).toHaveBeenCalledWith(TEAM_ID, ROOM_ID);
    expect(getRoomEntry(ROOM_ID).hasMoreHistory).toBe(true);
  });

  it('软键盘弹起时把页面压到可见区域高度，收起后清掉（判据 7 的接线部分）', async () => {
    const listeners = new Map<string, () => void>();
    const viewport = {
      height: 852,
      addEventListener: (type: string, handler: () => void) => listeners.set(type, handler),
      removeEventListener: (type: string) => listeners.delete(type),
    };
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 852 });
    Object.defineProperty(window, 'visualViewport', { configurable: true, value: viewport });

    const wrapper = await mountPage();
    const page = wrapper.find('.mx-chat-page').element as HTMLElement;
    expect(listeners.has('resize')).toBe(true);

    // 键盘弹起：可见高度 532（少了 320px）→ 页面收紧并写进 CSS 变量。
    viewport.height = 532;
    listeners.get('resize')?.();
    expect(page.style.getPropertyValue('--mx-vv-height')).toBe('532px');
    // 同时把输入条底部安全区压成 0：键盘已盖住 home indicator，
    // PWA standalone 下 env(safe-area-inset-bottom) 仍是 34px，会白撑一段空隙。
    expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('0px');

    // 键盘收起：变量清掉，交回 100%，安全区还回去（走 --mx-safe-bottom 兜底）。
    viewport.height = 852;
    listeners.get('resize')?.();
    expect(page.style.getPropertyValue('--mx-vv-height')).toBe('');
    expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('');

    wrapper.unmount();
    // 卸载时监听与房间上下文都要摘掉，避免离开页面还在收事件。
    expect(listeners.size).toBe(0);
    expect(window.visualViewport).toBe(viewport);
    Reflect.deleteProperty(window, 'visualViewport');
  });

  it('装载失败给可见错误与刷新入口，且不谎报空房间', async () => {
    loadRoomMessagesStateMock.mockRejectedValueOnce(new Error('boom'));

    const wrapper = await mountPage();

    expect(wrapper.find('.mx-stream__hint.mx-hint--error').exists()).toBe(true);
    expect(wrapper.find('.mx-stream__empty').exists()).toBe(false);

    await wrapper.find('.mx-stream__retry').trigger('click');
    await flushPromises();
    expect(loadRoomMessagesStateMock).toHaveBeenCalledTimes(2);
    expect(renderedContents(wrapper)).toHaveLength(2);
  });

  it('键盘动画期间同一可见高度反复派发 resize/scroll：只写一次变量（#533 防抖动）', async () => {
    const listeners = new Map<string, () => void>();
    const viewport = {
      height: 852,
      addEventListener: (type: string, handler: () => void) => listeners.set(type, handler),
      removeEventListener: (type: string) => listeners.delete(type),
    };
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 852 });
    Object.defineProperty(window, 'visualViewport', { configurable: true, value: viewport });

    const wrapper = await mountPage();
    const page = wrapper.find('.mx-chat-page').element as HTMLElement;
    const setSpy = vi.spyOn(page.style, 'setProperty');

    // iOS 键盘动画期间 resize/scroll 每帧都派发一次，但可见高度可能还是同一档。
    viewport.height = 532;
    listeners.get('resize')?.();
    listeners.get('scroll')?.();
    listeners.get('resize')?.();
    // 弹起这一档只写一轮（高度 + 输入条底部安全区两个变量），后续同高度的帧不再写。
    expect(setSpy).toHaveBeenCalledTimes(2);
    const afterKeyboardOpen = setSpy.mock.calls.length;
    expect(page.style.getPropertyValue('--mx-vv-height')).toBe('532px');
    expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('0px');

    // 高度真的变了（键盘还在弹/收）就必须跟进。
    viewport.height = 500;
    listeners.get('resize')?.();
    expect(setSpy).toHaveBeenCalledTimes(afterKeyboardOpen + 2);
    expect(page.style.getPropertyValue('--mx-vv-height')).toBe('500px');

    // 收起：清变量（removeProperty）不再写 setProperty，重复事件也不重复清。
    viewport.height = 852;
    listeners.get('resize')?.();
    listeners.get('scroll')?.();
    expect(page.style.getPropertyValue('--mx-vv-height')).toBe('');
    expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('');
    expect(setSpy).toHaveBeenCalledTimes(afterKeyboardOpen + 2);

    wrapper.unmount();
    Reflect.deleteProperty(window, 'visualViewport');
  });

  it('iOS PWA 真机场景：innerHeight 随键盘同缩时仍能识别展开态并复位外层 scrollY', async () => {
    const listeners = new Map<string, () => void>();
    const viewport = {
      height: 896,
      offsetTop: 0,
      pageTop: 0,
      addEventListener: (type: string, handler: () => void) => listeners.set(type, handler),
      removeEventListener: (type: string) => listeners.delete(type),
    };
    const origClientHeight = Object.getOwnPropertyDescriptor(document.documentElement, 'clientHeight');
    const origOffsetHeight = Object.getOwnPropertyDescriptor(document.documentElement, 'offsetHeight');
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 896 });
    Object.defineProperty(window, 'scrollY', { configurable: true, value: 0 });
    Object.defineProperty(document.documentElement, 'clientHeight', { configurable: true, get: () => 848 });
    Object.defineProperty(document.documentElement, 'offsetHeight', { configurable: true, get: () => 896 });
    Object.defineProperty(window, 'visualViewport', { configurable: true, value: viewport });
    const scrollToSpy = vi.spyOn(window, 'scrollTo').mockImplementation(() => {
      Object.defineProperty(window, 'scrollY', { configurable: true, value: 0 });
      viewport.offsetTop = 0;
      viewport.pageTop = 0;
    });

    try {
      const wrapper = await mountPage();
      const page = wrapper.find('.mx-chat-page').element as HTMLElement;
      const setSpy = vi.spyOn(page.style, 'setProperty');

      // 复现真机读数：键盘弹起时 innerHeight 与 visualViewport.height 一同缩到 480，
      // 同时 WebKit 把外层滚偏到 scrollY=416 / offsetTop=368。
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: 480 });
      Object.defineProperty(window, 'scrollY', { configurable: true, value: 416 });
      viewport.height = 480;
      viewport.offsetTop = 368;
      viewport.pageTop = 416;
      listeners.get('resize')?.();

      expect(page.style.getPropertyValue('--mx-vv-height')).toBe('480px');
      expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('0px');
      expect(scrollToSpy).toHaveBeenCalledWith(0, 0);
      expect(setSpy).toHaveBeenCalledTimes(2);

      // 后续动画帧高度仍为 480 但 WebKit 再次尝试滚偏外层：不重写 CSS 变量，但仍拉回 (0, 0)。
      Object.defineProperty(window, 'scrollY', { configurable: true, value: 120 });
      viewport.pageTop = 120;
      listeners.get('scroll')?.();
      expect(setSpy).toHaveBeenCalledTimes(2);
      expect(scrollToSpy).toHaveBeenCalledTimes(2);

      // 键盘收起：恢复全屏并清掉两个变量。
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: 896 });
      viewport.height = 896;
      listeners.get('resize')?.();
      expect(page.style.getPropertyValue('--mx-vv-height')).toBe('');
      expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('');

      wrapper.unmount();
    } finally {
      scrollToSpy.mockRestore();
      Reflect.deleteProperty(window, 'visualViewport');
      Object.defineProperty(window, 'scrollY', { configurable: true, value: 0 });
      if (origClientHeight) {
        Object.defineProperty(document.documentElement, 'clientHeight', origClientHeight);
      } else {
        Reflect.deleteProperty(document.documentElement, 'clientHeight');
      }
      if (origOffsetHeight) {
        Object.defineProperty(document.documentElement, 'offsetHeight', origOffsetHeight);
      } else {
        Reflect.deleteProperty(document.documentElement, 'offsetHeight');
      }
    }
  });

  it('双指放大导致 visualViewport.height 减半时（scale > 1），不误判为键盘展开', async () => {
    const listeners = new Map<string, () => void>();
    const viewport = {
      height: 852,
      scale: 1,
      addEventListener: (type: string, handler: () => void) => listeners.set(type, handler),
      removeEventListener: (type: string) => listeners.delete(type),
    };
    Object.defineProperty(window, 'innerHeight', { configurable: true, value: 852 });
    Object.defineProperty(window, 'visualViewport', { configurable: true, value: viewport });
    const scrollToSpy = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});

    try {
      const wrapper = await mountPage();
      const page = wrapper.find('.mx-chat-page').element as HTMLElement;

      // 用户双指放大 2x：visualViewport.height 减半到 426，但 scale = 2。
      viewport.scale = 2;
      viewport.height = 426;
      listeners.get('resize')?.();

      expect(page.style.getPropertyValue('--mx-vv-height')).toBe('');
      expect(page.style.getPropertyValue('--mx-composer-inset-bottom')).toBe('');
      expect(scrollToSpy).not.toHaveBeenCalled();

      wrapper.unmount();
    } finally {
      scrollToSpy.mockRestore();
      Reflect.deleteProperty(window, 'visualViewport');
    }
  });
});
