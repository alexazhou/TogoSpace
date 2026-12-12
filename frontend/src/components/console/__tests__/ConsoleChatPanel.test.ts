import { describe, it, expect, vi, beforeEach } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import ConsoleChatPanel from '../ConsoleChatPanel.vue';
import i18n from '../../../i18n';
import { clearRuntimeStore, seedTeamAgents } from '../../../realtime/runtimeStore';
import type { RoomState } from '../../../types';

const {
  postRoomMessageMock,
  escalateMessageToImmediateMock,
} = vi.hoisted(() => ({
  postRoomMessageMock: vi.fn(),
  escalateMessageToImmediateMock: vi.fn(),
}));

vi.mock('../../../api', () => ({
  postRoomMessage: postRoomMessageMock,
  escalateMessageToImmediate: escalateMessageToImmediateMock,
}));

function createRoom(overrides: Partial<RoomState> = {}): RoomState {
  return {
    room_id: 9,
    room_name: 'Team大群',
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    agents: [-1, 101, 102, 103],
    tags: [],
    biz_id: null,
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
    ...overrides,
  };
}

describe('ConsoleChatPanel', () => {
  beforeEach(() => {
    clearRuntimeStore();
    postRoomMessageMock.mockReset();
    escalateMessageToImmediateMock.mockReset();
  });

  it('renders composer for group rooms when operator is a member', () => {
    const wrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom(),
        agents: [],
        deptTree: null,
        roleTemplates: [],
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: {
        plugins: [i18n],
      },
    });

    expect(wrapper.find('textarea').exists()).toBe(true);
    expect(wrapper.find('.composer-drag-zone').exists()).toBe(true);
    expect(wrapper.text()).not.toContain('当前为观察模式');
  });

  it('shows observe mode when operator is not a member of the room', () => {
    const wrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom({ agents: [101, 102, 103] }),
        agents: [],
        deptTree: null,
        roleTemplates: [],
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: {
        plugins: [i18n],
      },
    });

    expect(wrapper.find('textarea').exists()).toBe(false);
    expect(wrapper.find('.composer-drag-zone').exists()).toBe(false);
    expect(wrapper.text()).toContain('当前为观察模式');
  });

  it('submits messages to group rooms when operator is a member', async () => {
    const wrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom(),
        agents: [],
        deptTree: null,
        roleTemplates: [],
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: {
        plugins: [i18n],
      },
    });

    await wrapper.find('textarea').setValue('hello group');
    await wrapper.find('form').trigger('submit.prevent');
    await flushPromises();

    // #527：签名扩展为 (roomId, content, insertImmediately, resourceIds)；无图时 resourceIds 为空数组。
    expect(postRoomMessageMock).toHaveBeenCalledWith(9, 'hello group', false, []);
  });

  it('shows working indicator when room is scheduling and turn agent is active even if need_scheduling is false', () => {
    const activeAgent = {
      id: 101,
      name: 'Alice',
      i18n: {},
      status: 'active' as const,
      model: 'gpt-4o',
    };
    seedTeamAgents(1, [activeAgent]);

    const wrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom({
          state: 'scheduling',
          need_scheduling: false,
          current_turn_agent_id: 101,
          agents: [-1, 101],
        }),
        agents: [activeAgent],
        deptTree: null,
        roleTemplates: [],
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: {
        plugins: [i18n],
      },
    });

    expect(wrapper.find('.working-indicator').exists()).toBe(true);
    expect(wrapper.find('.working-indicator').text()).toContain('Alice');
  });

  it('shows agent department and role tags in header for control rooms only', () => {
    const operator = {
      id: -1,
      name: 'Operator',
      i18n: {},
      status: 'idle' as const,
      model: '',
      special: 'operator' as const,
    };
    const agent = {
      id: 101,
      name: 'Alice',
      i18n: {},
      status: 'idle' as const,
      model: 'gpt-4o',
      role_template_id: 7,
    };
    const deptTree = {
      id: 1,
      name: '总部',
      responsibility: '',
      manager_id: null,
      agent_ids: [],
      children: [
        {
          id: 2,
          name: 'ToGo开发部',
          responsibility: '',
          manager_id: 101,
          agent_ids: [101],
          children: [],
        },
      ],
    };
    const roleTemplates = [
      {
        id: 7,
        name: '总架构师',
        i18n: {},
        description: '',
        category: 'arch',
      },
    ];

    const controlWrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom({
          room_type: 'private',
          room_name: 'Alice',
          agents: [-1, 101],
        }),
        agents: [operator, agent],
        deptTree,
        roleTemplates,
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: { plugins: [i18n] },
    });

    const tags = controlWrapper.findAll('.chat-head-meta-tag');
    expect(tags).toHaveLength(2);
    expect(tags[0].text()).toBe('总架构师');
    expect(tags[1].text()).toBe('总部 / ToGo开发部');

    const groupWrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom({
          room_type: 'group',
          agents: [-1, 101],
        }),
        agents: [operator, agent],
        deptTree,
        roleTemplates,
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: { plugins: [i18n] },
    });

    expect(groupWrapper.find('.chat-head-agent-meta').exists()).toBe(false);

    const deptGroupWrapper = mount(ConsoleChatPanel, {
      props: {
        currentRoom: createRoom({
          room_type: 'group',
          room_name: 'ToGo开发部',
          tags: ['DEPT'],
          biz_id: 'DEPT:2',
          agents: [-1, 101],
        }),
        agents: [operator, agent],
        deptTree,
        roleTemplates,
        messages: [],
        hasMoreHistory: false,
        loadingOlderMessages: false,
        errorMessage: '',
        reloadingMessages: false,
        teamEnabled: true,
      },
      global: { plugins: [i18n] },
    });

    const deptTags = deptGroupWrapper.findAll('.chat-head-meta-tag');
    expect(deptTags).toHaveLength(2);
    expect(deptTags[0].text()).toBe('部门群');
    expect(deptTags[1].text()).toBe('总部 / ToGo开发部');
  });
});
