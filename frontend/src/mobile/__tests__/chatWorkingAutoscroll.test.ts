import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { nextTick, ref } from 'vue';
import { readFileSync } from 'node:fs';
import MobileChatPage from '../pages/MobileChatPage.vue';
import i18n from '../../i18n';
import {
  applyRealtimeEvent,
  clearRuntimeStore,
  seedRoomMessages,
  seedTeamAgents,
  seedTeamRooms,
} from '../../realtime/runtimeStore';
import type { AgentInfo, MessageInfo, RoomState } from '../../types';

/**
 * #539：手机端「处理中」标记出现/消失时，**原本贴底**的用户要跟着贴底。
 *
 * #536 把标记放在消息流之外（列表与输入条之间），它一出现列表可视高度就少 36px；
 * 原本停在底部的人最后一条会被裁掉，直到再滚动或收到新消息。PC 的
 * `MessageStream.vue` 有 `watch(() => props.workingAgent)` 做这件事，手机端没有。
 *
 * 判据要求成对读数，所以四条场景都同时给出「该跟随」与「不该跟随」两侧：
 *   1. 贴底 + 标记出现 → 跟随（最终仍贴底）；
 *   2. 翻历史 + 标记出现 → **不许**强制滚动（scrollTo 一次都不许调）；
 *   3. 边界：距底 96px 内算贴底（跟随）、97px 不算（不跟随）——与列表自身跟手口径一致；
 *   4. 键盘展开态（列表更矮）同样跟随；
 *   5. 标记消失：贴底仍贴底、不跳回顶部；翻历史的不动。
 */
const TEAM_ID = 1;
const ROOM_ID = 5;
const AGENT_ID = 3;

/** 标记实测高度（#536 真页面读数 36px）。列表可视高度一出现就少这么多。 */
const INDICATOR_HEIGHT = 36;
/** 内容高度：整个用例里不变（标记在滚动容器之外，不参与 scrollHeight）。 */
const CONTENT_HEIGHT = 800;

const pushMock = vi.fn();

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
}));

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
    time: '2026-12-12 21:00:00',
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
    agents: [AGENT_ID],
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
    ...overrides,
  };
}

function agent(overrides: Partial<AgentInfo> = {}): AgentInfo {
  return {
    id: AGENT_ID,
    name: '小马哥',
    i18n: {},
    model: 'gpt-4o',
    team_id: TEAM_ID,
    status: 'idle',
    ...overrides,
  } as AgentInfo;
}

async function mountPage() {
  const wrapper = mount(MobileChatPage, {
    props: { roomId: ROOM_ID },
    global: { plugins: [i18n], stubs },
  });
  await flushPromises();
  return wrapper;
}

/** 让 store 认为「该 Agent 正在执行」。 */
function setAgentStatus(status: 'active' | 'idle') {
  applyRealtimeEvent({
    type: 'agent_status',
    teamId: TEAM_ID,
    agentId: AGENT_ID,
    agentName: '小马哥',
    status,
  } as never);
}

/** 让页面进入「处理中」：调度中 + 轮到该 Agent（配上 active 才会出标记）。 */
function setScheduling(turnAgentId: number | null) {
  seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: turnAgentId })]);
}

/** DOM 更新 + 滚动 promise 都跑完。 */
async function settle() {
  await flushPromises();
  await nextTick();
  await flushPromises();
}

/**
 * 给 `.mx-stream` 装上可测的滚动几何（happy-dom 里 scrollHeight/clientHeight 恒为 0）。
 *
 * - `clientHeight` 随标记是否存在而变：标记在消息流之外，出现即把列表压矮 36px
 *   —— 这正是本单要修的那 36px；
 * - `scrollTo` 按浏览器语义把 top 夹到 `[0, scrollHeight - clientHeight]`
 *   （实现里传的是 `scrollHeight`，不做夹取就测不出真实落点）。
 */
function fakeScrollMetrics(
  element: HTMLElement,
  metrics: {
    scrollHeight: number | (() => number);
    clientHeight: number | (() => number);
    scrollTop: number;
  },
) {
  const read = (value: number | (() => number)) => (typeof value === 'function' ? value() : value);
  let scrollTop = metrics.scrollTop;

  Object.defineProperty(element, 'scrollHeight', {
    configurable: true,
    get: () => read(metrics.scrollHeight),
  });
  Object.defineProperty(element, 'clientHeight', {
    configurable: true,
    get: () => read(metrics.clientHeight),
  });
  Object.defineProperty(element, 'scrollTop', {
    configurable: true,
    get: () => scrollTop,
    set: (value: number) => {
      scrollTop = value;
    },
  });

  const scrollTo = vi.fn((options: ScrollToOptions) => {
    const max = Math.max(0, read(metrics.scrollHeight) - read(metrics.clientHeight));
    const top = typeof options.top === 'number' ? options.top : scrollTop;
    scrollTop = Math.min(Math.max(top, 0), max);
  });
  element.scrollTo = scrollTo as unknown as typeof element.scrollTo;

  return {
    scrollTo,
    getScrollTop: () => scrollTop,
    setScrollTop: (value: number) => {
      scrollTop = value;
    },
    /** 距底多少像素（0 = 贴底；等于「最后一条完整可见」）。 */
    distanceToBottom: () => read(metrics.scrollHeight) - scrollTop - read(metrics.clientHeight),
    maxScrollTop: () => Math.max(0, read(metrics.scrollHeight) - read(metrics.clientHeight)),
  };
}

/** 装几何桩：`idleClientHeight` = **没有**标记时的列表可视高度。 */
function attachMetrics(wrapper: Awaited<ReturnType<typeof mountPage>>, idleClientHeight: number, scrollTop: number) {
  const viewport = wrapper.find('.mx-stream').element as HTMLElement;
  const metrics = fakeScrollMetrics(viewport, {
    scrollHeight: CONTENT_HEIGHT,
    clientHeight: () => (wrapper.find('.mx-working').exists() ? idleClientHeight - INDICATOR_HEIGHT : idleClientHeight),
    scrollTop,
  });
  // 挂载时的「初次贴底」不算本单的行为，清掉调用记录。
  metrics.scrollTo.mockClear();
  return metrics;
}

beforeEach(() => {
  clearRuntimeStore();
  pushMock.mockReset();
  postRoomMessageMock.mockReset();
  loadRoomMessagesStateMock.mockReset();
  loadOlderRoomMessagesStateMock.mockReset();
  teamIdRef.value = TEAM_ID;

  seedTeamAgents(TEAM_ID, [agent()]);
  seedTeamRooms(TEAM_ID, [room()]);
  loadRoomMessagesStateMock.mockImplementation(async (_teamId: number, roomId: number) => {
    const messages = [message()];
    seedRoomMessages(roomId, messages, { hasMoreHistory: false });
    return messages;
  });
});

describe('#539 处理中标记出现/消失时的贴底跟随', () => {
  it('原本贴底：标记出现 → 自动跟随，最终仍贴底（最后一条不被那 36px 裁掉）', async () => {
    const wrapper = await mountPage();
    // 视口 400、内容 800，停在底部 ⇒ scrollTop = 400。
    const metrics = attachMetrics(wrapper, 400, 400);
    expect(metrics.distanceToBottom()).toBe(0);

    setScheduling(AGENT_ID);
    setAgentStatus('active');
    await settle();

    expect(wrapper.find('.mx-working').exists()).toBe(true);
    // 跟随发生了：scrollTo 被调用，且落点是**标记出现后**新可视高度下的底部（800-364=436）。
    expect(metrics.scrollTo).toHaveBeenCalled();
    expect(metrics.getScrollTop()).toBe(metrics.maxScrollTop());
    expect(metrics.getScrollTop()).toBe(CONTENT_HEIGHT - (400 - INDICATOR_HEIGHT));
    // 且确实补了那 36px：比出现前的 scrollTop 多 36。
    expect(metrics.getScrollTop()).toBe(400 + INDICATOR_HEIGHT);
    expect(metrics.distanceToBottom()).toBe(0);
  });

  it('正在往上翻历史：标记出现 → 一次都不许滚（不打断阅读）', async () => {
    const wrapper = await mountPage();
    // 距底 800-120-400 = 280px ⇒ 明确「不在底部」。
    const metrics = attachMetrics(wrapper, 400, 120);
    expect(metrics.distanceToBottom()).toBe(280);

    setScheduling(AGENT_ID);
    setAgentStatus('active');
    await settle();

    expect(wrapper.find('.mx-working').exists()).toBe(true);
    expect(metrics.scrollTo).not.toHaveBeenCalled();
    expect(metrics.getScrollTop()).toBe(120);
    // 可视区少了 36px（280 → 316），但**位置一点没动**：这是刻意的取舍。
    // 正在翻历史的人被打断阅读比「列表底部少 36px 可视区」更糟，PC 同样不动。
    expect(metrics.distanceToBottom()).toBe(280 + INDICATOR_HEIGHT);
  });

  it('边界：距底 96px 算「贴底」跟随、97px 不算（与列表自身跟手口径一致，PC 用 2px）', async () => {
    // 96px：跟随
    const stickyNear = await mountPage();
    const nearMetrics = attachMetrics(stickyNear, 400, 400 - 96);
    expect(nearMetrics.distanceToBottom()).toBe(96);
    setScheduling(AGENT_ID);
    setAgentStatus('active');
    await settle();
    expect(nearMetrics.scrollTo).toHaveBeenCalled();
    expect(nearMetrics.distanceToBottom()).toBe(0);
    stickyNear.unmount();

    // 97px：不跟随
    clearRuntimeStore();
    seedTeamAgents(TEAM_ID, [agent()]);
    seedTeamRooms(TEAM_ID, [room()]);
    const reading = await mountPage();
    const farMetrics = attachMetrics(reading, 400, 400 - 97);
    expect(farMetrics.distanceToBottom()).toBe(97);
    setScheduling(AGENT_ID);
    setAgentStatus('active');
    await settle();
    expect(farMetrics.scrollTo).not.toHaveBeenCalled();
    expect(farMetrics.getScrollTop()).toBe(400 - 97);
  });

  it('键盘展开态（列表只有 260px 高）：标记出现同样跟随，最后一条不被输入条/标记遮住', async () => {
    const wrapper = await mountPage();
    // 键盘态：可视高度 260，停在底部 ⇒ scrollTop = 540；标记出现后可视 224。
    const metrics = attachMetrics(wrapper, 260, CONTENT_HEIGHT - 260);
    expect(metrics.distanceToBottom()).toBe(0);

    setScheduling(AGENT_ID);
    setAgentStatus('active');
    await settle();

    expect(wrapper.find('.mx-working').exists()).toBe(true);
    expect(metrics.scrollTo).toHaveBeenCalled();
    expect(metrics.getScrollTop()).toBe(CONTENT_HEIGHT - (260 - INDICATOR_HEIGHT));
    expect(metrics.getScrollTop()).toBe(540 + INDICATOR_HEIGHT);
    expect(metrics.distanceToBottom()).toBe(0);
  });

  it('标记消失（贴底用户）：仍贴底、不跳回顶部', async () => {
    setScheduling(AGENT_ID);
    setAgentStatus('active');
    const wrapper = await mountPage();
    expect(wrapper.find('.mx-working').exists()).toBe(true);
    // 有标记时的底部：可视 364 ⇒ scrollTop = 436。
    const metrics = attachMetrics(wrapper, 400, CONTENT_HEIGHT - (400 - INDICATOR_HEIGHT));
    expect(metrics.distanceToBottom()).toBe(0);

    setAgentStatus('idle');
    await settle();

    expect(wrapper.find('.mx-working').exists()).toBe(false);
    // 视口变高 36px，最大滚动量回落到 400：贴底对齐到 400，而不是停在 436 或回到 0。
    expect(metrics.getScrollTop()).toBe(CONTENT_HEIGHT - 400);
    expect(metrics.getScrollTop()).not.toBe(0);
    expect(metrics.distanceToBottom()).toBe(0);
  });

  it('标记消失（正在翻历史）：不抖，scrollTop 原样不动', async () => {
    setScheduling(AGENT_ID);
    setAgentStatus('active');
    const wrapper = await mountPage();
    const metrics = attachMetrics(wrapper, 400, 100);
    expect(metrics.distanceToBottom()).toBe(436 - 100);

    setAgentStatus('idle');
    await settle();

    expect(wrapper.find('.mx-working').exists()).toBe(false);
    expect(metrics.scrollTo).not.toHaveBeenCalled();
    expect(metrics.getScrollTop()).toBe(100);
  });

  it('口径与 PC 同源，且「不许一律滚到底」（静态对照 MessageStream 的 workingAgent watch）', () => {
    const page = readFileSync('src/mobile/pages/MobileChatPage.vue', 'utf8');
    const pc = readFileSync('src/components/chat/MessageStream.vue', 'utf8');

    // PC：watch workingAgent → 先取 shouldScroll（原本贴底）→ nextTick → scrollToBottom
    expect(pc).toContain('() => props.workingAgent');
    expect(pc).toContain('const shouldScroll = stickToBottom.value;');
    expect(pc).toContain('if (shouldScroll) scrollToBottom();');

    // 手机端：同一个判定源（workingAgent）、同一个「先判断再滚」的顺序
    expect(page).toContain('() => Boolean(workingAgent.value)');
    expect(page).toContain('const stickToBottom = listRef.value?.isNearBottom() ?? false;');
    expect(page).toContain('if (!stickToBottom) {');
    expect(page).toContain('await listRef.value?.scrollToBottom();');
    // flush 必须是 'pre'：放到 DOM 更新后取值会把贴底的人误判成「不在底部」
    expect(page).toMatch(/watch\(\s*\(\) => Boolean\(workingAgent\.value\),[\s\S]*?\{ flush: 'pre' \}/);
  });
});
