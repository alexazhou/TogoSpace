import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import type { AgentInfo, RoomState } from '../../types';
import MobileRoomRow from '../components/MobileRoomRow.vue';

/**
 * #492 标准 1/3 的列表行判据（挂真组件，不测实现细节）：
 * 通栏行的头像/组合头像、在线点、群角标、「单」字胶囊已移除、未读、置顶。
 */
function makeI18n() {
  return createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN } });
}

function agent(id: number, name: string, status: AgentInfo['status']): AgentInfo {
  return {
    id,
    name,
    i18n: {},
    model: 'test-model',
    status,
  };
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

function mountRow(target: RoomState, agents: AgentInfo[], active = false) {
  return mount(MobileRoomRow, {
    props: { room: target, agents, active },
    global: { plugins: [makeI18n()] },
  });
}

describe('mobile 列表行', () => {
  it('单聊：显示圆形头像，且没有「单」字胶囊', () => {
    const target = room({ room_id: 1, room_name: '产品负责人', room_type: 'private', agents: [101] });
    const wrapper = mountRow(target, [agent(101, '产品负责人', 'idle')]);

    const img = wrapper.find('img.mx-row__avatar-img');
    expect(img.exists()).toBe(true);
    expect(img.attributes('src')).toMatch(/^\/avatars\/\d{3}\.png$/);
    // 设计要点 3：私聊行不再出现「单」字胶囊
    expect(wrapper.text()).not.toContain('单');
    expect(wrapper.find('.mx-row__group-badge').exists()).toBe(false);
  });

  // 口径（#538 起**与 PC 一致**，Operator 2026-12-12 拍板；旧口径是 2026-12-06 的
  // 「房间 current_turn_agent_id 非空才亮」，已被覆盖——详见 roomRowStatusDotPcParity.test.ts）。
  // 这三条断言本身在新口径下依然成立，未放宽：active→绿、idle→不亮、failed→红。
  it('单聊对方 active（房间恰好在跑回合）→ 绿点', () => {
    const target = room({
      room_id: 2,
      room_name: '前端',
      room_type: 'private',
      agents: [102],
      current_turn_agent_id: 102,
    });
    const wrapper = mountRow(target, [agent(102, '前端', 'active')]);
    expect(wrapper.find('.mx-row__dot--active').exists()).toBe(true);
  });

  it('单聊对方 idle → 不亮点（不写死常亮）', () => {
    const target = room({ room_id: 3, room_name: '空闲成员', room_type: 'private', agents: [103], current_turn_agent_id: null });
    const wrapper = mountRow(target, [agent(103, '空闲成员', 'idle')]);
    expect(wrapper.find('.mx-row__dot').exists()).toBe(false);
  });

  it('单聊对方失败 → 红点', () => {
    const target = room({ room_id: 31, room_name: '异常成员', room_type: 'private', agents: [104], current_turn_agent_id: null });
    const wrapper = mountRow(target, [agent(104, '异常成员', 'failed')]);
    expect(wrapper.find('.mx-row__dot--failed').exists()).toBe(true);
    expect(wrapper.find('.mx-row__dot--active').exists()).toBe(false);
  });

  it('群聊：组合头像最多 4 张 + 群角标；群聊行不画点', () => {
    const members = [201, 202, 203, 204, 205];
    const target = room({ room_id: 4, room_name: '核心开发组', room_type: 'group', agents: members });
    const wrapper = mountRow(target, members.map((id) => agent(id, `成员${id}`, 'idle')));

    // 组合头像的每一格由共用组件 `RoomAvatarCollage` 渲染（与 PC 列表同一份拼图规则）。
    expect(wrapper.findAll('.collage-tile').length).toBe(4);
    expect(wrapper.find('.mx-row__group-badge').text()).toBe('群组');
    // 群聊即使有活动回合也不画点（设计稿群聊行无点）
    const busy = mountRow(
      { ...target, current_turn_agent_id: 201 },
      members.map((id) => agent(id, `成员${id}`, 'active')),
    );
    expect(busy.find('.mx-row__dot').exists()).toBe(false);
  });

  it('部门群用「部门群」角标（与 PC 同一判定：tags 含 DEPT）', () => {
    const target = room({
      room_id: 5,
      room_name: '研发部',
      room_type: 'group',
      agents: [301, 302],
      tags: ['DEPT'],
    });
    const wrapper = mountRow(target, [agent(301, 'A', 'idle'), agent(302, 'B', 'idle')]);
    expect(wrapper.find('.mx-row__group-badge').text()).toBe('部门群');
  });

  it('未读红点显示数量，超过 99 显示 99+', () => {
    const target = room({ room_id: 6, room_name: 'x', room_type: 'private', agents: [401], unread: 120 });
    const wrapper = mountRow(target, [agent(401, 'x', 'idle')]);
    expect(wrapper.find('.mx-row__unread').text()).toBe('99+');
  });

  it('置顶标记只在 pin_order 非空时出现', () => {
    const agents = [agent(501, 'y', 'idle')];
    const unpinned = mountRow(room({ room_id: 7, room_name: 'y', room_type: 'private', agents: [501] }), agents);
    expect(unpinned.find('.mx-row__pin').exists()).toBe(false);

    const pinned = mountRow(
      room({ room_id: 8, room_name: 'y', room_type: 'private', agents: [501], pin_order: 0 }),
      agents,
    );
    expect(pinned.find('.mx-row__pin').exists()).toBe(true);
  });

  it('私聊行：摘要清洗 Markdown 且**去掉**「发送者:」前缀（头像已表明是谁）', () => {
    const target = room({
      room_id: 9,
      room_name: 'z',
      room_type: 'private',
      agents: [601],
      preview: '阿张: **已合并** `feat` 分支',
    });
    const wrapper = mountRow(target, [agent(601, '阿张', 'idle')]);
    const preview = wrapper.find('.mx-row__preview').text();
    expect(preview).toBe('已合并 feat 分支');
    expect(preview).not.toContain('阿张:');
    expect(preview).not.toContain('**');
  });

  it('群聊行：摘要**保留**「发送者:」前缀（多成员要知道谁说的）', () => {
    const target = room({
      room_id: 91,
      room_name: '总部',
      room_type: 'group',
      agents: [602, 603],
      preview: 'Mock 开发: #491 已交李哥验收',
    });
    const wrapper = mountRow(target, [agent(602, 'Mock 开发', 'idle'), agent(603, '李哥', 'idle')]);
    expect(wrapper.find('.mx-row__preview').text()).toBe('Mock 开发: #491 已交李哥验收');
  });
});
