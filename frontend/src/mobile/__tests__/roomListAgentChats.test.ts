import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { createMemoryHistory, createRouter } from 'vue-router';
import { nextTick, ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { AgentInfo, RoomState } from '../../types';
import { clearRuntimeStore, seedTeamAgents, seedTeamRooms } from '../../realtime/runtimeStore';
import MobileRoomListPage from '../pages/MobileRoomListPage.vue';
import MobileTabBar from '../components/MobileTabBar.vue';

/**
 * #513 的两条交付判据：
 * 1. 底部 tab 文案「聊天室」→「消息」（中英）；
 * 2. 手机端有与 PC **同源同口径**的「隐藏 Agent 间对话」开关。
 *
 * 判据刻意钉「用户看得见的东西」（文案、列表里还有哪些房间、localStorage 里的实际值），
 * 不钉内部 ref 名与实现细节 —— 这样换实现方式时判据不会假红，而语义被改坏时会红。
 *
 * 「与 PC 同源」在本文件里是**用 PC 的读写方式模拟另一端**来证的：
 * 直接往 `console-show-agent-chats` 写值（PC 端 `ConsoleSidebarPanel` 就是写这一项），
 * 再挂载手机端页面看它是否读到同一状态；反方向则断言手机端点完开关后该键变成什么。
 */
const TEAM_ID = 1;
const STORAGE_KEY = 'console-show-agent-chats';

vi.mock('../../realtime/runtimeActions', () => ({
  loadTeamRooms: vi.fn(async () => []),
}));

vi.mock('../composables/useMobileRuntime', async () => {
  const { ref: vueRef } = await import('vue');
  return {
    useMobileRuntime: () => ({
      teamId: vueRef<number | null>(1),
      ready: vueRef(true),
      error: vueRef(''),
      bootstrap: vi.fn(),
      switchTeam: vi.fn(),
      teardown: vi.fn(),
    }),
  };
});

vi.mock('../../teamStore', () => ({
  teams: ref([
    {
      id: 1,
      name: 'core',
      i18n: { display_name: { 'zh-CN': '内核组' } },
      working_directory: '',
      config: {},
      max_function_calls: null,
      enabled: true,
      created_at: '2026-12-09T09:00:00',
      updated_at: '2026-12-09T09:00:00',
    },
  ]),
}));

function makeRoom(overrides: Partial<RoomState> = {}): RoomState {
  const roomId = overrides.room_id ?? 1;
  return {
    room_id: roomId,
    room_name: `room-${roomId}`,
    i18n: { display_name: { 'zh-CN': `房间 ${roomId}` } },
    room_type: 'group',
    state: 'IDLE',
    need_scheduling: false,
    agents: [-1, 3],
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
    ...overrides,
  };
}

function makeAgent(id: number, name: string): AgentInfo {
  return {
    id,
    name,
    display_name: name,
    i18n: {},
    status: 'active',
    special: false,
    employ_status: 'ON_BOARD',
  } as unknown as AgentInfo;
}

/** `-1` 是人类（当前用户）；没有 `-1` 的房间 = Agent 之间的对话（与 PC 同口径）。 */
const humanRoomA = makeRoom({ room_id: 11, room_name: 'human-a', agents: [-1, 3], unread: 2 });
const humanRoomB = makeRoom({ room_id: 12, room_name: 'human-b', agents: [-1, 4, 5], unread: 0 });
const agentRoomX = makeRoom({ room_id: 21, room_name: 'agent-x', agents: [3, 4] });
const agentRoomY = makeRoom({ room_id: 22, room_name: 'agent-y', agents: [5] });

function mountPage(locale: 'zh-CN' | 'en' = 'zh-CN') {
  const i18n = createI18n({ legacy: false, locale, messages: { 'zh-CN': zhCN, en } });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'mobile-rooms', component: { template: '<div />' } },
      { path: '/chat/:roomId', name: 'mobile-chat', component: { template: '<div />' } },
    ],
  });
  const wrapper = mount(MobileRoomListPage, {
    global: { plugins: [i18n, router] },
  });
  return { wrapper, t: i18n.global.t };
}

function mountBar(locale: 'zh-CN' | 'en' = 'zh-CN') {
  const i18n = createI18n({ legacy: false, locale, messages: { 'zh-CN': zhCN, en } });
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'mobile-rooms', component: { template: '<div />' } },
      { path: '/tasks', name: 'mobile-tasks', component: { template: '<div />' } },
      { path: '/settings', name: 'mobile-settings', component: { template: '<div />' } },
    ],
  });
  const wrapper = mount(MobileTabBar, {
    props: { active: 'rooms' },
    global: { plugins: [i18n, router] },
  });
  return { wrapper, t: i18n.global.t };
}

function listRoomNames(wrapper: ReturnType<typeof mountPage>['wrapper']): string[] {
  return wrapper.findAll('.mx-rooms > li').map((li) => li.text());
}

/**
 * 顶栏上的切换图标（与 + / 主题同一排）：`aria-pressed` 表达状态、`aria-label` 承载文案。
 * 图标是纯 SVG，没有可见文字，所以文案断言一律走 aria-label / title。
 */
function toggleButton(wrapper: ReturnType<typeof mountPage>['wrapper']) {
  return wrapper.get('[data-testid="agent-chat-toggle"]');
}

/** 图标的可读文案（aria-label 与 title 是同一个值）。 */
function toggleLabel(wrapper: ReturnType<typeof mountPage>['wrapper']): string {
  return toggleButton(wrapper).attributes('aria-label') ?? '';
}

beforeEach(() => {
  clearRuntimeStore();
  window.localStorage.clear();
  seedTeamAgents(TEAM_ID, [makeAgent(3, '小马哥'), makeAgent(4, '阿张'), makeAgent(5, '小美')]);
  seedTeamRooms(TEAM_ID, [humanRoomA, humanRoomB, agentRoomX, agentRoomY]);
});

describe('#513 底部 tab 文案：聊天室 → 消息', () => {
  it('中文：tab 显示「消息」，不再出现「聊天室」', () => {
    const { wrapper } = mountBar('zh-CN');

    expect(wrapper.text()).toContain('消息');
    expect(wrapper.text()).not.toContain('聊天室');
  });

  it('英文：tab 显示 Messages', () => {
    const { wrapper } = mountBar('en');

    expect(wrapper.text()).toContain('Messages');
  });

  it('不改 PC 的 `room.chatRooms` 文案（手机上换词不连带改 PC 标题）', () => {
    // 嵌套 i18n 对象的类型断言要走 unknown：直接断言会因「部分子级不是 string」被判不重叠。
    const zhMessages = zhCN as unknown as Record<string, Record<string, string>>;
    expect(zhMessages.room.chatRooms).toBe('聊天室');
    expect(zhMessages.mobile.messagesTab).toBe('消息');
  });
});

describe('#513 隐藏 Agent 间对话：默认与 PC 一致', () => {
  it('没存过值时默认显示全部房间（与 PC `read() ?? true` 一致）', () => {
    const { wrapper } = mountPage();

    expect(listRoomNames(wrapper)).toHaveLength(4);
    // #513 追加：手机端是**切换图标**（`aria-pressed`），不是「点一下执行一次」的菜单行。
    // 未隐藏：图标不按下，文案是「接下来做什么」——隐藏 Agent 间对话。
    expect(toggleButton(wrapper).attributes('aria-pressed')).toBe('false');
    expect(toggleLabel(wrapper)).toContain('隐藏 Agent 间对话');
  });

  it('PC 端存过 `false`（隐藏中）→ 手机端进入即按隐藏呈现，读到的是同一个键', () => {
    window.localStorage.setItem(STORAGE_KEY, 'false');
    const { wrapper } = mountPage();

    const names = listRoomNames(wrapper);
    expect(names).toHaveLength(2);
    expect(wrapper.text()).not.toContain('agent-x');
    expect(wrapper.text()).not.toContain('agent-y');
    // 落盘值来自 PC 端，手机端进页面就应把图标画成「已隐藏」，并带上计数。
    expect(toggleButton(wrapper).attributes('aria-pressed')).toBe('true');
    expect(toggleLabel(wrapper)).toContain('已隐藏 2 个');
  });

  it('落盘值不可信时按「没存过」处理（与 PC 的 parse 一致，不让脏值把列表锁死）', () => {
    window.localStorage.setItem(STORAGE_KEY, '1');
    const { wrapper } = mountPage();

    expect(listRoomNames(wrapper)).toHaveLength(4);
  });
});

describe('#513 开关行为：开启隐藏 / 关闭恢复', () => {
  it('点一次：全机器人房间从列表消失、人类房间保留，并显示「已隐藏 2 个」', async () => {
    const { wrapper } = mountPage();
    await toggleButton(wrapper).trigger('click');

    const names = listRoomNames(wrapper);
    expect(names).toHaveLength(2);
    expect(names.join(' ')).toContain('human-a');
    expect(names.join(' ')).toContain('human-b');
    expect(wrapper.text()).not.toContain('agent-x');
    expect(wrapper.text()).not.toContain('agent-y');

    expect(toggleButton(wrapper).attributes('aria-pressed')).toBe('true');
    expect(toggleLabel(wrapper)).toContain('已隐藏 2 个');
  });

  it('再点一次：立刻恢复全部房间（不需要刷新/重进页面）', async () => {
    const { wrapper } = mountPage();
    await toggleButton(wrapper).trigger('click');
    expect(listRoomNames(wrapper)).toHaveLength(2);

    await toggleButton(wrapper).trigger('click');
    expect(listRoomNames(wrapper)).toHaveLength(4);
    expect(toggleButton(wrapper).attributes('aria-pressed')).toBe('false');
    expect(toggleLabel(wrapper)).toContain('隐藏 Agent 间对话');
  });

  it('开关状态写回 PC 用的同一个 localStorage 键（另一端读到的一致）', async () => {
    const { wrapper } = mountPage();
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();

    await toggleButton(wrapper).trigger('click');
    expect(window.localStorage.getItem(STORAGE_KEY)).toBe('false');

    await toggleButton(wrapper).trigger('click');
    expect(window.localStorage.getItem(STORAGE_KEY)).toBe('true');
  });

  it('全部房间都是 Agent 间对话时，隐藏后给出可读提示（不是误报「还没有聊天室」）', async () => {
    clearRuntimeStore();
    seedTeamAgents(TEAM_ID, [makeAgent(3, '小马哥')]);
    seedTeamRooms(TEAM_ID, [agentRoomX, agentRoomY]);

    const { wrapper } = mountPage();
    await toggleButton(wrapper).trigger('click');

    expect(listRoomNames(wrapper)).toHaveLength(0);
    expect(wrapper.text()).toContain('已隐藏 2 个 Agent 间对话');
    expect(wrapper.text()).not.toContain('当前团队还没有聊天室');
  });

  it('隐藏不影响保留房间的未读数与相对顺序（不因过滤错乱既有行为）', async () => {
    const { wrapper } = mountPage();
    // 置顶的人类房间 + 置顶的 Agent 房间各一：隐藏后人类那条仍应在首位。
    const pinnedHuman = { ...humanRoomB, pin_order: 0 };
    const pinnedAgent = { ...agentRoomX, pin_order: 1 };
    clearRuntimeStore();
    seedTeamAgents(TEAM_ID, [makeAgent(3, '小马哥'), makeAgent(4, '阿张')]);
    seedTeamRooms(TEAM_ID, [pinnedHuman, pinnedAgent, humanRoomA]);
    // store 变更后的 DOM 更新是异步的，等一拍再取「过滤前」的快照。
    await nextTick();

    const before = listRoomNames(wrapper);
    expect(before).toHaveLength(3);
    // 置顶段在前：human-b(pin 0) → agent-x(pin 1) → human-a
    expect(before[0]).toContain('human-b');

    await toggleButton(wrapper).trigger('click');
    const after = listRoomNames(wrapper);

    expect(after).toHaveLength(2);
    // 保留项的相对顺序与过滤前一致（过滤只删行、不重排）。
    const keptBefore = before.filter((row) => after.includes(row));
    expect(after).toEqual(keptBefore);
    // 未读数没被这次过滤改写：human-a 仍带 2。
    expect(after.join(' ')).toContain('2');
  });
});
