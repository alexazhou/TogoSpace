import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import ConsoleRoomListPanel from '../ConsoleRoomListPanel.vue';
import i18n from '../../../i18n';
import { clearRuntimeStore, getTeamRooms, seedTeamRooms } from '../../../realtime/runtimeStore';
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

describe('ConsoleRoomListPanel 置顶段内移动（#472）', () => {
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

  it('只有已置顶房间渲染上下箭头，段首禁上移、段尾禁下移', () => {
    const wrapper = mountPanel();

    const pinnedCard = cardByName(wrapper, 'A');
    const pinnedCardTail = cardByName(wrapper, 'B');
    const unpinnedCard = cardByName(wrapper, 'C');

    expect(pinnedCard.find('[data-testid="room-pin-move-up"]').exists()).toBe(true);
    expect(pinnedCardTail.find('[data-testid="room-pin-move-down"]').exists()).toBe(true);
    expect(unpinnedCard.find('[data-testid="room-pin-move"]').exists()).toBe(false);

    expect(pinnedCard.find('[data-testid="room-pin-move-up"]').attributes('aria-disabled')).toBe('true');
    expect(pinnedCard.find('[data-testid="room-pin-move-down"]').attributes('aria-disabled')).toBe('false');
    expect(pinnedCardTail.find('[data-testid="room-pin-move-down"]').attributes('aria-disabled')).toBe('true');
  });

  it('点段首的下移箭头：调用 move 接口，to_index = pin_order + 1，本地顺序随之交换', async () => {
    mockedMove.mockResolvedValue({ status: 'moved', room_id: 1, pin_order: 1 });
    const wrapper = mountPanel();

    await cardByName(wrapper, 'A').find('[data-testid="room-pin-move-down"]').trigger('click');
    await flushPromises();

    expect(mockedMove).toHaveBeenCalledWith(TEAM_ID, 1, 1);
    expect(pinnedSequence()).toEqual([2, 1]);
    // 交换后 A 落到段尾：它的上移可用、下移变禁用（箭头禁用态跟着 pin_order 走）
    expect(cardByName(wrapper, 'A').find('[data-testid="room-pin-move-up"]').attributes('aria-disabled')).toBe('false');
    expect(cardByName(wrapper, 'A').find('[data-testid="room-pin-move-down"]').attributes('aria-disabled')).toBe('true');
  });

  it('点段尾的上移箭头：to_index = pin_order - 1，整段重编号不留空洞', async () => {
    mockedMove.mockResolvedValue({ status: 'moved', room_id: 2, pin_order: 0 });
    const wrapper = mountPanel();

    await cardByName(wrapper, 'B').find('[data-testid="room-pin-move-up"]').trigger('click');
    await flushPromises();

    expect(mockedMove).toHaveBeenCalledWith(TEAM_ID, 2, 0);
    expect(pinnedSequence()).toEqual([2, 1]);
    expect(getTeamRooms(TEAM_ID).find((room) => room.room_id === 1)?.pin_order).toBe(1);
  });

  it('边界处不调接口（按钮禁用后点击是空操作）', async () => {
    const wrapper = mountPanel();

    await cardByName(wrapper, 'A').find('[data-testid="room-pin-move-up"]').trigger('click');
    await cardByName(wrapper, 'B').find('[data-testid="room-pin-move-down"]').trigger('click');
    await flushPromises();

    expect(mockedMove).not.toHaveBeenCalled();
  });

  it('未置顶房间点置顶：走 pin 接口，本地把它插到置顶段最前', async () => {
    mockedPin.mockResolvedValue({ status: 'pinned', room_id: 3, pin_order: 0 });
    const wrapper = mountPanel();

    await cardByName(wrapper, 'C').find('[data-testid="room-pin-toggle"]').trigger('click');
    await flushPromises();

    expect(mockedPin).toHaveBeenCalledWith(TEAM_ID, 3, true);
    expect(pinnedSequence()).toEqual([3, 1, 2]);
  });
});
