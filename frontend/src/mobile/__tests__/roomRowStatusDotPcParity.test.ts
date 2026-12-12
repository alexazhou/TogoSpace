import { readFileSync } from 'node:fs';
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
 *  ⑥ 图钉：置顶行渲染图钉，且与 PC 同一枚 path；
 *  ⑦ 图钉倾角：两端 SFC 样式块里都写着 `transform: rotate(45deg)`（**静态断言**，
 *     删掉任一端该行即红）。这条是 #540 补的：原先 ⑥ 的标题承诺了「同为 45° 旋转」
 *     却没有任何断言检查它，二部测试把手机端那行删掉后本文件 6/6 依旧全绿 ——
 *     标题承诺与断言覆盖必须一一对应，缺的补断言而不是删承诺。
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

/**
 * 从 SFC 源码 `<style>` 块里取出**某个选择器的规则体**（花括号内文本）。
 *
 * 为什么不用全文 `toContain('rotate(45deg)')`：那样只要文件任何地方出现这串就能过，
 * 规则被删、声明被挪到别的选择器上都不会红 —— 等于用新空洞换旧空洞。
 * 这里只认「该选择器后面紧跟 `{`」的那一处（跳过 template 里的 class 名、
 * 也跳过 `.mx-row__pin--x` 这类前缀更长的选择器），返回其体内声明。
 * 取不到返回 null，由用例显式断言非空，避免选择器改名后静默变绿。
 */
function styleRuleBody(source: string, selector: string): string | null {
  const styleStart = source.indexOf('<style');
  if (styleStart < 0) return null;
  const style = source.slice(styleStart);
  let from = 0;
  for (;;) {
    const at = style.indexOf(selector, from);
    if (at < 0) return null;
    let cursor = at + selector.length;
    while (cursor < style.length && /\s/.test(style[cursor])) cursor += 1;
    if (style[cursor] === '{') {
      const close = style.indexOf('}', cursor);
      return close < 0 ? null : style.slice(cursor + 1, close);
    }
    from = at + selector.length;
  }
}

const ROTATE_45 = /transform\s*:\s*rotate\(45deg\)/;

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

  it('置顶行渲染图钉，且与 PC 同一枚 path（倾角见下条）', async () => {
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

  it('图钉 45° 倾角：两端 SFC 样式块里都在（删任一端该行即红）', () => {
    // 静态断言，与 #535 那批「两端传参同口径」的写法同路子：
    // 这条测的不是「图钉渲染出来了」，而是「视觉倾角这句话在两端样式里都成立」。
    const mobileRule = styleRuleBody(
      readFileSync('src/mobile/components/MobileRoomRow.vue', 'utf8'),
      '.mx-row__pin',
    );
    const pcRule = styleRuleBody(
      readFileSync('src/components/console/RoomListSection.vue', 'utf8'),
      '.room-pin-mark svg',
    );

    // 先自证「选择器还定位得到」：改名/挪位置会在这里红，而不是静默变绿。
    expect(mobileRule, '未在 MobileRoomRow.vue 的 <style> 里定位到 .mx-row__pin 规则').not.toBeNull();
    expect(pcRule, '未在 RoomListSection.vue 的 <style> 里定位到 .room-pin-mark svg 规则').not.toBeNull();

    // 两端都要有：只断言手机端 = 把「与 PC 一致」写成同义反复。
    expect(mobileRule).toMatch(ROTATE_45);
    expect(pcRule).toMatch(ROTATE_45);
  });
});
