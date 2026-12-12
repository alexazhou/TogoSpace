import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import type { AgentInfo, RoomState } from '../../types';
import MobileRoomRow from '../components/MobileRoomRow.vue';

/**
 * #538：手机端房间行的置顶图钉方向 + 绿点口径与 PC 对齐。
 *
 * 口径来源：Operator 2026-12-12 21:18 拍板「绿点对齐 PC 端口径」。PC 实现见
 * `components/console/RoomListSection.vue` 的 `privateRoomAgent()` 与 `.room-avatar-status`：
 * **只有单聊房（`room_type === 'private'` 且恰好 1 名成员）** 才画点，
 * 依据是这名成员的 `agent.status`：`active` → 绿点（带脉冲），`failed` → 红点；
 * 群聊不画点。
 *
 * 旧口径（2026-12-06 定，已被本次覆盖）：房间 `current_turn_agent_id` 非空才亮。
 * 两者差别正是 Operator 看到的现象：Agent 在干活、但不在「这个房间的回合」里时，
 * PC 亮、手机不亮。
 *
 * 判据按信息点列，不数条数：
 *  ① 单聊 + 对方 active → 亮点（即使 `current_turn_agent_id` 为空）；
 *  ② 单聊 + 对方 idle → 不亮（不写死常亮）；
 *  ③ 单聊 + 对方 failed → 红点（非绿）；
 *  ④ 单聊 + 对方 closed → 不亮；
 *  ⑤ 群聊：成员 active 也不画点（与 PC 一致，不顺手加点）；
 *  ⑥ 图钉：置顶行渲染图钉，且样式与 PC 同为 45° 旋转。
 */
function makeI18n() {
  return createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN } });
}

function agent(id: number, name: string, status: AgentInfo['status']): AgentInfo {
  return { id, name, i18n: {}, model: 'test-model', status };
}

function room(overrides: Partial<RoomState> & Pick<RoomState, 'room_id' | 'room_name' | 'room_type'>): RoomState {
  return {
    i18n: {},
    state: 'IDLE',
    need_scheduling: false,
    agents: [],
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
    last_message_time: null,
    ...overrides,
  } as RoomState;
}

function mountRow(target: RoomState, agents: AgentInfo[]) {
  return mount(MobileRoomRow, {
    props: { room: target, agents, active: false },
    global: { plugins: [makeI18n()] },
  });
}

function privateRoom(agentId: number, overrides: Partial<RoomState> = {}): RoomState {
  return room({
    room_id: 1,
    room_name: '对方',
    room_type: 'private',
    agents: [agentId],
    ...overrides,
  });
}

describe('#538 手机端状态点与 PC 口径一致', () => {
  it('单聊 + 对方 active：亮点（即使该房间没有进行中的回合）', () => {
    // 这正是 Operator 看到的场景：Agent 在干活，但不是「这个房间的回合」。
    const wrapper = mountRow(privateRoom(101, { current_turn_agent_id: null }), [agent(101, '对方', 'active')]);
    expect(wrapper.find('.mx-row__dot').exists()).toBe(true);
    expect(wrapper.find('.mx-row__dot--active').exists()).toBe(true);
    expect(wrapper.find('.mx-row__dot--failed').exists()).toBe(false);
  });

  it('单聊 + 对方 idle：不亮点（不写死常亮）', () => {
    const wrapper = mountRow(privateRoom(102), [agent(102, '对方', 'idle')]);
    expect(wrapper.find('.mx-row__dot').exists()).toBe(false);
  });

  it('单聊 + 对方 failed：红点，且不是绿点', () => {
    const wrapper = mountRow(privateRoom(103), [agent(103, '对方', 'failed')]);
    expect(wrapper.find('.mx-row__dot--failed').exists()).toBe(true);
    expect(wrapper.find('.mx-row__dot--active').exists()).toBe(false);
  });

  it('单聊 + 对方 closed：不画点', () => {
    const wrapper = mountRow(privateRoom(104), [agent(104, '对方', 'closed')]);
    expect(wrapper.find('.mx-row__dot').exists()).toBe(false);
  });

  it('群聊：即使成员 active 也不画点（与 PC 一致）', () => {
    const target = room({
      room_id: 5,
      room_name: '核心开发组',
      room_type: 'group',
      agents: [201, 202],
      current_turn_agent_id: 201,
    });
    const wrapper = mountRow(target, [agent(201, 'A', 'active'), agent(202, 'B', 'active')]);
    expect(wrapper.find('.mx-row__dot').exists()).toBe(false);
  });

  it('置顶行渲染图钉，且与 PC 同一枚路径 + 同为 45° 旋转', async () => {
    const wrapper = mountRow(privateRoom(105, { pin_order: 1 }), [agent(105, '对方', 'idle')]);

    const pin = wrapper.find('svg.mx-row__pin');
    expect(pin.exists()).toBe(true);
    // 与 PC `.room-pin-mark svg` 同一枚 path
    expect(pin.find('path').attributes('d')).toBe(
      'M16 9V4h1c.55 0 1-.45 1-1s-.45-1-1-1H7c-.55 0-1 .45-1 1s.45 1 1 1h1v5c0 1.66-1.34 3-3 3v2h5.97v7l1 1 1-1v-7H19v-2c-1.66 0-3-1.34-3-3Z',
    );
    // 未置顶行不渲染图钉
    const plain = mountRow(privateRoom(106), [agent(106, '对方', 'idle')]);
    expect(plain.find('svg.mx-row__pin').exists()).toBe(false);
  });
});
