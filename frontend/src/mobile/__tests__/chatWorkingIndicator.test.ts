import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { ref } from 'vue';
import MobileChatPage from '../pages/MobileChatPage.vue';
import i18n from '../../i18n';
import {
  applyRealtimeEvent,
  clearRuntimeStore,
  seedRoomMessages,
  seedTeamAgents,
  seedTeamRooms,
} from '../../realtime/runtimeStore';
import { getAgentAvatarIndex } from '../../avatar';
import { readFileSync } from 'node:fs';
import type { AgentInfo, MessageInfo, RoomState } from '../../types';

/**
 * #536：手机端对话页的「处理中」标记。
 *
 * 判定口径必须与 PC `ChatPanel.workingAgent` 一致：
 *   房间 `state === 'scheduling'` + `current_turn_agent_id` 指向某成员 + 该 Agent 状态为 `active`。
 *
 * 判据要求「出现」和「消失」各有读数（只截一张"出现了"不算验过），所以下面每条都成对断言：
 * 条件成立 → 标记在；任一条件撤销 → 标记消失。
 */
const TEAM_ID = 1;
const ROOM_ID = 5;
const AGENT_ID = 3;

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

describe('#536 手机端「处理中」标记', () => {
  it('调度中 + 轮到该 Agent + active：标记出现，带名字与头像', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: AGENT_ID })]);
    setAgentStatus('active');

    const wrapper = await mountPage();
    const indicator = wrapper.find('.mx-working');

    expect(indicator.exists()).toBe(true);
    // 文案：{name} 处理中（name 用展示名，与 PC 同一句 i18n 文案）
    expect(indicator.text()).toContain('处理中');
    expect(indicator.text()).toContain('小马哥');
    // 头像：按内部名取图（成员表 stableName = agent.name）
    const avatar = indicator.find('.mx-working__avatar');
    expect(avatar.exists()).toBe(true);
  });

  it('Agent 处理完（status 变 idle）：标记消失', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: AGENT_ID })]);
    setAgentStatus('active');
    const wrapper = await mountPage();
    expect(wrapper.find('.mx-working').exists()).toBe(true);

    setAgentStatus('idle');
    await flushPromises();
    expect(wrapper.find('.mx-working').exists()).toBe(false);
  });

  it('房间不在调度中：即使轮到该 Agent 且 active 也不显示', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'idle', current_turn_agent_id: AGENT_ID })]);
    setAgentStatus('active');

    const wrapper = await mountPage();
    expect(wrapper.find('.mx-working').exists()).toBe(false);
  });

  it('没有当前轮次（current_turn_agent_id 为 null）：不显示', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: null })]);
    setAgentStatus('active');

    const wrapper = await mountPage();
    expect(wrapper.find('.mx-working').exists()).toBe(false);
  });

  it('轮到的 Agent 不在成员表里：不显示（与 PC memberProfiles.find 取不到即 null 一致）', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: 999 })]);
    applyRealtimeEvent({
      type: 'agent_status',
      teamId: TEAM_ID,
      agentId: 999,
      agentName: 'ghost',
      status: 'active',
    } as never);

    const wrapper = await mountPage();
    expect(wrapper.find('.mx-working').exists()).toBe(false);
  });

  it('点标记 → 进该 Agent 的信息页（与 PC「点开 Agent 卡片」等价）', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: AGENT_ID })]);
    setAgentStatus('active');
    const wrapper = await mountPage();

    await wrapper.find('.mx-working').trigger('click');
    expect(pushMock).toHaveBeenCalledWith({
      name: 'mobile-agent-card',
      params: { agentId: String(AGENT_ID) },
    });
  });

  it('标记不进滚动内容：位置在消息流之外、输入条之前', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: AGENT_ID })]);
    setAgentStatus('active');
    const wrapper = await mountPage();

    const page = wrapper.find('.mx-chat-page').element as HTMLElement;
    const indicator = wrapper.find('.mx-working').element as HTMLElement;
    const stream = wrapper.find('.mx-stream').element as HTMLElement;
    const composer = wrapper.find('.mx-composer').element as HTMLElement;

    // 不是消息流容器内部的后代（不会随列表滚动被卷走）
    expect(stream.contains(indicator)).toBe(false);
    // 与列表、输入条同属页面 flex 列，且排在列表之后、输入条之前
    expect(indicator.parentElement).toBe(page);
    const order = [...page.children];
    expect(order.indexOf(indicator)).toBeGreaterThan(order.indexOf(stream));
    expect(order.indexOf(indicator)).toBeLessThan(order.indexOf(composer));
  });

  it('头像编号与该 Agent 的内部名一致（#535 口径）', async () => {
    seedTeamRooms(TEAM_ID, [room({ state: 'scheduling', current_turn_agent_id: AGENT_ID })]);
    setAgentStatus('active');
    const wrapper = await mountPage();

    const src = wrapper.find('.mx-working__avatar').attributes('src') ?? '';
    expect(src).toBe(`/avatars/${String(getAgentAvatarIndex('小马哥')).padStart(3, '0')}.png`);
  });

  it('判定口径与 PC 同源（静态对照：三个条件逐一对应 ChatPanel.workingAgent）', () => {
    const page = readFileSync('src/mobile/pages/MobileChatPage.vue', 'utf8');
    const pc = readFileSync('src/components/chat/ChatPanel.vue', 'utf8');

    // PC：isScheduling / currentTurnAgentId / useAgentStatus + 'active' / memberProfiles.find
    expect(pc).toContain("const isScheduling = computed(() => props.currentRoom?.state === 'scheduling')");
    expect(pc).toContain('turnAgentStatus.value === \'active\'');

    // 手机端必须用同一组数据源，不得另发明一套判定
    expect(page).toContain("room.value?.state === 'scheduling'");
    expect(page).toContain('room.value?.current_turn_agent_id');
    expect(page).toContain('useAgentStatus(currentTurnAgentId)');
    expect(page).toContain('turnAgentStatus.value !== \'active\'');
    expect(page).toContain('roomMembers.value.find((member) => member.id === agentId)');
  });
});
