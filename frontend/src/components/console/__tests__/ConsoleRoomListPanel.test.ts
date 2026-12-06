import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import ConsoleRoomListPanel from '../ConsoleRoomListPanel.vue';
import i18n from '../../../i18n';
import { clearRuntimeStore, getTeamRooms, seedTeamAgents, seedTeamRooms } from '../../../realtime/runtimeStore';
import type { RoomState } from '../../../types';

vi.mock('../../../api/rooms', () => ({
  setTeamRoomPinned: vi.fn(),
  moveTeamRoomPin: vi.fn(),
}));

import { moveTeamRoomPin, setTeamRoomPinned } from '../../../api/rooms';

const TEAM_ID = 21;
const mockedPin = vi.mocked(setTeamRoomPinned);
const mockedMove = vi.mocked(moveTeamRoomPin);

function createRoom(overrides: Partial<RoomState> & { room_id: number }): RoomState {
  return {
    room_name: `room-${overrides.room_id}`,
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    current_turn_agent_id: null,
    agents: [-1, 1],
    preview: 'hello',
    unread: 0,
    ...overrides,
  };
}

function mountPanel() {
  return mount(ConsoleRoomListPanel, {
    props: { teamId: TEAM_ID, loading: false, currentRoomId: null },
    global: { plugins: [i18n] },
  });
}

/** 按房间名定位卡片（排序是组件职责，索引断言会把两件事绑死）。 */
function cardByName(wrapper: ReturnType<typeof mountPanel>, name: string) {
  const card = wrapper.findAll('.room-card').find((item) => item.find('.room-title strong').text() === name);
  expect(card, `找不到房间卡片：${name}`).toBeTruthy();
  return card!;
}

/** 当前 store 里置顶段的顺序（按 pin_order 升序）。 */
function pinnedSequence(): number[] {
  return getTeamRooms(TEAM_ID)
    .filter((room) => typeof room.pin_order === 'number')
    .sort((a, b) => (a.pin_order ?? 0) - (b.pin_order ?? 0))
    .map((room) => room.room_id);
}

/**
 * 说明：`happy-dom` 不跑 SFC 的 scoped 样式，所以本文件**不假装验证视觉**
 * （无边框、hover 才展开、三操作同色板这些由构建 + 截图佐证）。
 * 这里钉的是**结构**：一行只有一枚置顶标记、三个操作同属一个展开容器、
 * 禁用/键盘/接口参数这些行为。
 */
describe('ConsoleRoomListPanel 置顶标记收敛（#475）', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clearRuntimeStore();
    // A/B 已置顶（A 在段首），C 未置顶
    seedTeamRooms(TEAM_ID, [
      createRoom({ room_id: 1, room_name: 'A', pin_order: 0, last_message_time: '2025-12-01 10:00:00' }),
      createRoom({ room_id: 2, room_name: 'B', pin_order: 1, last_message_time: '2025-12-03 10:00:00' }),
      createRoom({ room_id: 3, room_name: 'C', last_message_time: '2025-12-04 10:00:00' }),
    ]);
  });

  it('已置顶行只有一枚置顶标记（不再同时渲染「标记 + 图钉按钮」两个图标）', () => {
    const wrapper = mountPanel();
    const pinnedCard = cardByName(wrapper, 'A');

    expect(pinnedCard.findAll('[data-testid="room-pin-mark"]')).toHaveLength(1);
    // 旧的重复入口（已置顶态下第二个金色图钉）必须不存在 —— 这是 #475 的核心判据
    expect(pinnedCard.find('[data-testid="room-pin-toggle"]').exists()).toBe(false);
    // 三个操作挂在同一个展开容器里，「hover 出一组」才有落点
    const actions = pinnedCard.find('[data-testid="room-pin-actions"]');
    expect(actions.exists()).toBe(true);
    expect(actions.find('[data-testid="room-pin-unpin"]').exists()).toBe(true);
    expect(actions.find('[data-testid="room-pin-move-up"]').exists()).toBe(true);
    expect(actions.find('[data-testid="room-pin-move-down"]').exists()).toBe(true);
    // 顺序固定为「取消置顶 → 上移 → 下移」：拔钉紧挨着收起态那枚图钉，原地换形，视线不用横跳
    expect(actions.findAll('.room-pin-action').map((el) => el.attributes('data-testid'))).toEqual([
      'room-pin-unpin',
      'room-pin-move-up',
      'room-pin-move-down',
    ]);
  });

  it('未置顶行只有「置顶」入口：没有标记、没有展开容器、没有上下移', () => {
    const wrapper = mountPanel();
    const unpinnedCard = cardByName(wrapper, 'C');

    expect(unpinnedCard.find('[data-testid="room-pin-toggle"]').exists()).toBe(true);
    expect(unpinnedCard.find('[data-testid="room-pin-mark"]').exists()).toBe(false);
    expect(unpinnedCard.find('[data-testid="room-pin-cluster"]').exists()).toBe(false);
    expect(unpinnedCard.find('[data-testid="room-pin-move-up"]').exists()).toBe(false);
    expect(unpinnedCard.find('[data-testid="room-pin-move-down"]').exists()).toBe(false);
  });

  it('段首禁上移、段尾禁下移（禁用态 + 键盘不落焦），未禁用的一侧可聚焦', () => {
    const wrapper = mountPanel();
    const head = cardByName(wrapper, 'A');
    const tail = cardByName(wrapper, 'B');

    expect(head.find('[data-testid="room-pin-move-up"]').attributes('aria-disabled')).toBe('true');
    expect(head.find('[data-testid="room-pin-move-up"]').attributes('tabindex')).toBe('-1');
    expect(head.find('[data-testid="room-pin-move-down"]').attributes('aria-disabled')).toBe('false');
    expect(head.find('[data-testid="room-pin-move-down"]').attributes('tabindex')).toBe('0');
    expect(tail.find('[data-testid="room-pin-move-down"]').attributes('aria-disabled')).toBe('true');
    expect(tail.find('[data-testid="room-pin-move-up"]').attributes('aria-disabled')).toBe('false');
  });

  it('键盘可达：展开容器本身可聚焦，取消置顶与上下移都能用 Enter 触发', async () => {
    mockedPin.mockResolvedValue({ status: 'unpinned', room_id: 2, pin_order: null });
    mockedMove.mockResolvedValue({ status: 'moved', room_id: 1, pin_order: 1 });
    const wrapper = mountPanel();

    // 收起态只有标记，键盘用户要先能聚焦到 cluster 才会展开
    expect(cardByName(wrapper, 'A').find('[data-testid="room-pin-cluster"]').attributes('tabindex')).toBe('0');

    // 先测下移（此时 A 后面还有 B，下移可用）；顺序不能反 —— 取消 B 之后 A 就是段尾，下移本就该禁用
    await cardByName(wrapper, 'A').find('[data-testid="room-pin-move-down"]').trigger('keydown.enter');
    await flushPromises();
    expect(mockedMove).toHaveBeenCalledWith(TEAM_ID, 1, 1);

    await cardByName(wrapper, 'B').find('[data-testid="room-pin-unpin"]').trigger('keydown.enter');
    await flushPromises();
    expect(mockedPin).toHaveBeenCalledWith(TEAM_ID, 2, false);
  });

  it('取消置顶：走 pin(false)，本地回落后该行只剩「置顶」入口', async () => {
    mockedPin.mockResolvedValue({ status: 'unpinned', room_id: 2, pin_order: null });
    const wrapper = mountPanel();

    await cardByName(wrapper, 'B').find('[data-testid="room-pin-unpin"]').trigger('click');
    await flushPromises();

    expect(mockedPin).toHaveBeenCalledWith(TEAM_ID, 2, false);
    expect(pinnedSequence()).toEqual([1]);
    const card = cardByName(wrapper, 'B');
    expect(card.find('[data-testid="room-pin-toggle"]').exists()).toBe(true);
    expect(card.find('[data-testid="room-pin-mark"]').exists()).toBe(false);
  });

  it('点段首的下移：调用 move 接口，to_index = pin_order + 1，本地顺序随之交换', async () => {
    mockedMove.mockResolvedValue({ status: 'moved', room_id: 1, pin_order: 1 });
    const wrapper = mountPanel();

    await cardByName(wrapper, 'A').find('[data-testid="room-pin-move-down"]').trigger('click');
    await flushPromises();

    expect(mockedMove).toHaveBeenCalledWith(TEAM_ID, 1, 1);
    expect(pinnedSequence()).toEqual([2, 1]);
    // 交换后 A 落到段尾：上移可用、下移禁用（禁用态跟着 pin_order 走）
    expect(cardByName(wrapper, 'A').find('[data-testid="room-pin-move-up"]').attributes('aria-disabled')).toBe('false');
    expect(cardByName(wrapper, 'A').find('[data-testid="room-pin-move-down"]').attributes('aria-disabled')).toBe('true');
  });

  it('边界处不调接口（禁用后点击是空操作）', async () => {
    const wrapper = mountPanel();

    await cardByName(wrapper, 'A').find('[data-testid="room-pin-move-up"]').trigger('click');
    await cardByName(wrapper, 'B').find('[data-testid="room-pin-move-down"]').trigger('click');
    await flushPromises();

    expect(mockedMove).not.toHaveBeenCalled();
  });

  it('未置顶房间点置顶：入口行为不变（走 pin(true)，插到置顶段最前）', async () => {
    mockedPin.mockResolvedValue({ status: 'pinned', room_id: 3, pin_order: 0 });
    const wrapper = mountPanel();

    await cardByName(wrapper, 'C').find('[data-testid="room-pin-toggle"]').trigger('click');
    await flushPromises();

    expect(mockedPin).toHaveBeenCalledWith(TEAM_ID, 3, true);
    expect(pinnedSequence()).toEqual([3, 1, 2]);
  });
});

/**
 * 私聊行里，头像和卡片是两个不同的去处：头像 → Agent 状态页，卡片 → 进入对话。
 *
 * hover 的视觉（卡片不点亮、头像浮起）由样式承担，`happy-dom` 不跑 SFC 样式，
 * 所以那部分不在这里假装验证。这里钉的是**两个热区各自成立**：
 * 头像带「查看状态」的动作提示、点击去 Agent；卡片点击去房间；群聊行没有这个第二热区。
 */
describe('ConsoleRoomListPanel 私聊行双热区', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clearRuntimeStore();
    seedTeamAgents(TEAM_ID, [
      { id: 7, name: 'mock_dev', i18n: {}, model: 'gpt-4o', status: 'active' },
      { id: 8, name: 'mock_qa', i18n: {}, model: 'gpt-4o', status: 'active' },
    ]);
    seedTeamRooms(TEAM_ID, [
      // 真实数据里控制房都含 Operator（-1）；不含 Operator 的私聊房会被「只看控制房」过滤掉。
      createRoom({ room_id: 11, room_name: 'mock_dev', room_type: 'private', agents: [-1, 7] }),
      createRoom({ room_id: 12, room_name: '研发群', room_type: 'group', agents: [-1, 7, 8] }),
    ]);
  });

  it('头像的提示文案指向「查看状态」，卡片指向进入房间', async () => {
    const wrapper = mountPanel();
    const card = cardByName(wrapper, 'mock_dev');
    const avatar = card.find('[data-testid="room-agent-avatar"]');

    expect(avatar.exists()).toBe(true);
    expect(avatar.attributes('title')).toContain('mock_dev');
    // title 与 aria-label 同源：鼠标悬停与读屏拿到的是同一句动作说明
    expect(avatar.attributes('aria-label')).toBe(avatar.attributes('title'));

    await avatar.trigger('click');
    expect(wrapper.emitted('selectAgent')).toEqual([[7]]);
    expect(wrapper.emitted('selectRoom')).toBeUndefined();

    await card.trigger('click');
    expect(wrapper.emitted('selectRoom')).toEqual([[11]]);
  });

  it('群聊行没有头像热区：点击整行只有「进入房间」一个去处', async () => {
    const wrapper = mountPanel();
    const card = cardByName(wrapper, '研发群');

    expect(card.find('[data-testid="room-agent-avatar"]').exists()).toBe(false);

    await card.trigger('click');
    expect(wrapper.emitted('selectRoom')).toEqual([[12]]);
  });
});
