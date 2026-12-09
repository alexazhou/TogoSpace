import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import ConsoleSidebarPanel from '../ConsoleSidebarPanel.vue';
import i18n from '../../../i18n';
import {
  clearRuntimeStore,
  seedDeptTree,
  seedTeamAgents,
  seedTeamRooms,
} from '../../../realtime/runtimeStore';
import type { AgentInfo, DeptTreeNode, RoomState } from '../../../types';

const TEAM_ID = 11;

function createAgent(overrides: Partial<AgentInfo>): AgentInfo {
  return {
    id: 1,
    name: 'Agent',
    i18n: {},
    model: 'gpt-4o',
    status: 'idle',
    ...overrides,
  };
}

function createRoom(overrides: Partial<RoomState>): RoomState {
  return {
    room_id: 1,
    room_name: 'Room',
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    current_turn_agent_id: null,
    agents: [1, 2],
    preview: 'hello',
    unread: 0,
    ...overrides,
  };
}

function createDeptTree(): DeptTreeNode {
  return {
    id: 1,
    name: 'ToGo开发部',
    responsibility: '',
    manager_id: 1,
    agent_ids: [1, 2, 3],
    children: [],
  };
}

function mountPanel(currentRoomId: number | null = 101) {
  return mount(ConsoleSidebarPanel, {
    props: {
      teamId: TEAM_ID,
      loading: false,
      currentRoomId,
    },
    global: { plugins: [i18n] },
  });
}

/**
 * 按房间名定位卡片。
 *
 * #465 起会话列表**不再按 store 顺序渲染**（三段排序：置顶 / 忙碌控制房 / 其余），
 * 所以这里不能再靠索引取卡片 —— 索引断言会把「排序」和「渲染细节」两件事绑死，
 * 任何调整顺序的改动都会让这个只关心渲染的用例误红。按名字取，判据意图不变。
 */
function roomCardByName(wrapper: ReturnType<typeof mountPanel>, roomName: string) {
  const card = wrapper
    .findAll('.room-card')
    .find((item) => item.find('.room-title strong').text() === roomName);
  expect(card, `找不到房间卡片：${roomName}`).toBeTruthy();
  return card!;
}

describe('ConsoleSidebarPanel', () => {
  beforeEach(() => {
    localStorage.clear();
    clearRuntimeStore();
    seedDeptTree(TEAM_ID, createDeptTree());
    seedTeamAgents(TEAM_ID, [
      createAgent({ id: 1, name: 'Alice', status: 'idle' }),
      createAgent({ id: 2, name: 'Bob', status: 'active' }),
      createAgent({ id: 3, name: 'Carol', status: 'failed' }),
    ]);
    seedTeamRooms(TEAM_ID, [
      createRoom({
        room_id: 101,
        room_name: 'ToGo开发部',
        room_type: 'group',
        agents: [-1, 1, 2, 3],
        unread: 5,
        last_message_time: '2025-11-30 11:30:00.000000',
      }),
      createRoom({
        room_id: 102,
        room_name: 'Bob',
        room_type: 'private',
        agents: [-1, 2],
        preview: 'Bob: 收到，马上处理',
        last_message_time: '2025-12-01 19:07:00.000000',
      }),
      createRoom({
        room_id: 103,
        room_name: 'Alice_Carol',
        room_type: 'private',
        agents: [1, 3],
        last_message_time: '2025-12-01 20:00:00.000000',
      }),
    ]);
  });

  it('renders group collage and private agent avatar, hides member count on private rooms, and emits room/agent actions', async () => {
    const wrapper = mountPanel(101);

    const filterButton = wrapper.find('.agent-chat-filter-button');
    // #513：按下 = 已隐藏（与手机端顶栏同一语义），默认显示中 → 未按下。
    expect(filterButton.attributes('aria-pressed')).toBe('false');
    expect(filterButton.find('.contacts-status-dot.status-active').exists()).toBe(true);

    expect(wrapper.findAll('.room-card')).toHaveLength(3);

    // #465：排序已接入容器（判据在 roomOrdering.test.ts 里做全口径，这里只钉「接线正确」）。
    // Bob 的控制房（agents 含 -1，且 Bob 是 active）应排在最前 —— 段 2 只有它一间。
    const orderedNames = wrapper.findAll('.room-card .room-title strong').map((item) => item.text());
    expect(orderedNames).toEqual(['Bob', 'Alice_Carol', 'ToGo开发部']);

    const groupCard = roomCardByName(wrapper, 'ToGo开发部');
    const bobCard = roomCardByName(wrapper, 'Bob');
    const aliceCarolCard = roomCardByName(wrapper, 'Alice_Carol');

    // 群聊显示多人拼图头像 + 人数 + 右上角时间后未读气泡
    expect(groupCard.find('.room-avatar-collage').exists()).toBe(true);
    expect(groupCard.findAll('.collage-tile')).toHaveLength(3);
    expect(groupCard.find('.room-head-right .room-unread-badge').text()).toBe('5');
    expect(groupCard.find('.room-time').text()).toBe('2025/11/30');
    expect(groupCard.find('.room-meta').exists()).toBe(true);

    // 单聊（1 个 AI 成员）显示 Agent 头像 + 状态点 + 右上角时间，不显示人数和发送者前缀
    expect(bobCard.find('.room-avatar-single').exists()).toBe(true);
    expect(bobCard.find('.room-avatar-status.status-active').exists()).toBe(true);
    expect(bobCard.find('.room-time').text()).toBe('2025/12/1');
    expect(bobCard.find('.room-preview').text()).toBe('收到，马上处理');
    expect(bobCard.find('.room-meta').exists()).toBe(false);

    // 两个 AI 成员的 private 房间显示双人拼图头像 + 人数
    expect(aliceCarolCard.find('.room-avatar-collage').exists()).toBe(true);
    expect(aliceCarolCard.findAll('.collage-tile')).toHaveLength(2);
    expect(aliceCarolCard.find('.room-meta').exists()).toBe(true);

    // 点击单聊头像只打开 Agent 详情，不触发切房间
    await bobCard.find('[data-testid="room-agent-avatar"]').trigger('click');
    expect(wrapper.emitted('selectAgent')).toEqual([[2]]);
    expect(wrapper.emitted('selectRoom')).toBeUndefined();

    // 点击卡片触发切房间
    await bobCard.trigger('click');
    expect(wrapper.emitted('selectRoom')).toEqual([[102]]);

    // 点击新建按钮
    await wrapper.find('.room-add-button').trigger('click');
    expect(wrapper.emitted('createRoom')).toEqual([[]]);
  });

  it('filters conversations by search keyword and toggles agent-to-agent rooms', async () => {
    const wrapper = mountPanel(101);
    const filterButton = wrapper.find('.agent-chat-filter-button');

    await wrapper.find('.sidebar-search-input').setValue('Bob');
    expect(wrapper.findAll('.room-card')).toHaveLength(1);
    expect(wrapper.find('.room-card .room-title strong').text()).toBe('Bob');

    await wrapper.find('.sidebar-search-clear').trigger('click');
    expect(wrapper.findAll('.room-card')).toHaveLength(3);

    await filterButton.trigger('click');
    expect(filterButton.attributes('aria-pressed')).toBe('true');
    expect(wrapper.findAll('.room-card')).toHaveLength(2);

    await filterButton.trigger('click');
    expect(filterButton.attributes('aria-pressed')).toBe('false');
    expect(wrapper.findAll('.room-card')).toHaveLength(3);
  });

  it('shows failed status dot on the filter button when no agents are active', () => {
    seedTeamAgents(TEAM_ID, [
      createAgent({ id: 1, name: 'Alice', status: 'idle' }),
      createAgent({ id: 2, name: 'Carol', status: 'failed' }),
    ]);

    const wrapper = mountPanel();
    const filterButton = wrapper.find('.agent-chat-filter-button');
    expect(filterButton.find('.contacts-status-dot.status-active').exists()).toBe(false);
    expect(filterButton.find('.contacts-status-dot.status-failed').exists()).toBe(true);
  });
});
