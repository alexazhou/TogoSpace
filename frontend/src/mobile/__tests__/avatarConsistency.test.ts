import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { readFileSync } from 'node:fs';
import ChatMessageItem from '../components/chat/ChatMessageItem.vue';
import MobileMessageList from '../components/chat/MobileMessageList.vue';
import { __resetAgentAvatarOverrides, getAgentAvatarIndex, getAgentAvatarUrl } from '../../avatar';
import { resolveSenderAvatarName } from '../components/chat/senderAvatarName';
import i18n from '../../i18n';
import type { MessageInfo } from '../../types';

/**
 * #535：手机端与 PC 端头像必须同一张。
 *
 * 根因：头像按名字哈希取图（`avatar.ts`），PC 传**内部名** `agent.name`，
 * 手机端原先传**展示名**（`sender_display_name` / `displayName(agent)`）⇒ 内部名 ≠ 展示名的
 * 成员两端不同图。修法只能改手机端**传参**，不能改哈希输入（那会让存量头像整体洗牌）。
 *
 * 判据写法遵守两条：
 *  1. 不看「手机端算出来是 21」，而是**两端同一成员取到同一 URL**；
 *  2. 每条判据都配**阳性对照**（改前会不等），否则「两端一致」可能只是恒真。
 */

const stubs = {
  MarkdownContent: { props: ['content'], template: '<div class="md">{{ content }}</div>' },
};

/**
 * 仓内真实成员（内部名 → 展示名）。`id` 是测试占位：判据只看名字与解析路径，不看 id 数值。
 * 展示名取自 i18n 表（`gtsp 开发` / `二部开发` / `小美` …）；`阿张`/`李哥` 两端相同，用作对照。
 */
const MEMBERS = [
  { id: 101, name: 'gtsp_dev', displayName: 'gtsp 开发' },
  { id: 102, name: 'togo2_dev', displayName: '二部开发' },
  { id: 103, name: 'xiao_mei', displayName: '小美' },
  { id: 104, name: 'xiao_cheng', displayName: '小程' },
  { id: 105, name: '阿张', displayName: '阿张' },
  { id: 106, name: '李哥', displayName: '李哥' },
] as const;

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 101,
    sender_display_name: 'gtsp 开发',
    content: 'hello',
    time: '2026-12-12 21:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

function mountItem(overrides: Partial<MessageInfo> = {}, extraProps: Record<string, unknown> = {}) {
  return mount(ChatMessageItem, {
    props: { message: message(overrides), ...extraProps },
    global: { plugins: [i18n], stubs },
  });
}

function avatarSrcOf(wrapper: { find: (selector: string) => { exists: () => boolean; attributes: (name: string) => unknown } }): string {
  const img = wrapper.find('.mx-msg__avatar-btn img');
  return img.exists() ? String(img.attributes('src')) : '';
}

beforeEach(() => {
  // 显式设置的头像会覆盖哈希，先清空，保证测的是哈希这条默认路径。
  __resetAgentAvatarOverrides();
});

describe('#535 两端头像一致性（手机端改用内部名）', () => {
  it('每个真实成员：手机端解析出的名字与 PC 传入的名字取到同一张图', () => {
    for (const member of MEMBERS) {
      // PC：MessageStream 传 agent.name
      const pcUrl = getAgentAvatarUrl(member.name);
      // 手机端：sender_id → 内部名（#535 的解析函数）
      const mobileName = resolveSenderAvatarName(member.id, member.name);
      const mobileUrl = getAgentAvatarUrl(mobileName);
      expect(mobileUrl, `${member.name} / ${member.displayName}`).toBe(pcUrl);
    }
  });

  it('阳性对照：内部名 ≠ 展示名的成员，按展示名取图确实是另一张（证明上一条不是恒真）', () => {
    const renamed = MEMBERS.filter((member) => member.name !== member.displayName);
    expect(renamed.length).toBeGreaterThan(0);
    for (const member of renamed) {
      expect(getAgentAvatarUrl(member.displayName), member.name).not.toBe(
        getAgentAvatarUrl(member.name),
      );
    }
    // 内部名 = 展示名的成员本来就一致，作为反向对照
    const same = MEMBERS.filter((member) => member.name === member.displayName);
    for (const member of same) {
      expect(getAgentAvatarUrl(member.displayName)).toBe(getAgentAvatarUrl(member.name));
    }
  });

  it('哈希编号黄金值未被改动（PC 侧存量头像不洗牌）', () => {
    // 期望值 = 用 avatar.ts 的哈希规则自行复算；本轮改动不涉及 avatar.ts。
    const golden: Array<[string, number]> = [
      ['gtsp_dev', 70],
      ['gtsp 开发', 21],
      ['togo2_dev', 37],
      ['二部开发', 19],
      ['xiao_mei', 29],
      ['小美', 73],
      ['阿张', 51],
      ['李哥', 57],
      ['togo2_test', 10],
    ];
    for (const [name, expected] of golden) {
      expect(getAgentAvatarIndex(name), name).toBe(expected);
    }
  });

  it('兜底口径与 PC 一致：-1 → OPERATOR、-2 → SYSTEM、查不到 → 字符串 id', () => {
    expect(resolveSenderAvatarName(-1)).toBe('OPERATOR');
    expect(resolveSenderAvatarName(-2)).toBe('SYSTEM');
    expect(resolveSenderAvatarName(999)).toBe('999');
    expect(resolveSenderAvatarName(999, '')).toBe('999');
    expect(resolveSenderAvatarName(999, '   ')).toBe('999');
    // 查得到就用内部名，且不做任何大小写/空白改写
    expect(resolveSenderAvatarName(101, 'gtsp_dev')).toBe('gtsp_dev');
    expect(resolveSenderAvatarName(101, '  gtsp_dev  ')).toBe('gtsp_dev');
  });
});

describe('#535 气泡头像取图', () => {
  it('传了 avatar-name：按内部名取图（gtsp_dev → 070），而不是展示名（gtsp 开发 → 021）', () => {
    const wrapper = mountItem({ sender_id: 101, sender_display_name: 'gtsp 开发' }, { avatarName: 'gtsp_dev' });
    expect(avatarSrcOf(wrapper)).toBe('/avatars/070.png');
  });

  it('没传 avatar-name：维持原行为（退回展示名），不影响其它调用点', () => {
    const wrapper = mountItem({ sender_id: 101, sender_display_name: 'gtsp 开发' });
    expect(avatarSrcOf(wrapper)).toBe('/avatars/021.png');
  });
});

describe('#535 接线（防回退的静态断言 + 列表渲染）', () => {
  it('消息列表渲染时按成员内部名取图（不是展示名）', () => {
    const wrapper = mount(MobileMessageList, {
      props: {
        messages: [message({ sender_id: 101, sender_display_name: 'gtsp 开发' })],
        memberNames: [{ id: 101, name: 'gtsp_dev' }],
      },
      global: { plugins: [i18n], stubs },
    });
    expect(avatarSrcOf(wrapper)).toBe('/avatars/070.png');
  });

  it('成员表里查不到时退回字符串 id（与 PC 兜底一致）', () => {
    const wrapper = mount(MobileMessageList, {
      props: {
        messages: [message({ sender_id: 101, sender_display_name: 'gtsp 开发' })],
        memberNames: [],
      },
      global: { plugins: [i18n], stubs },
    });
    // 101 的哈希编号固定，作为「兜底走的是 String(senderId)」的可核读数
    expect(avatarSrcOf(wrapper)).toBe(getAgentAvatarUrl('101'));
  });

  it('消息列表把内部名解析结果交给气泡', () => {
    const list = readFileSync('src/mobile/components/chat/MobileMessageList.vue', 'utf8');
    expect(list).toContain(':avatar-name="avatarNameFor(row.message.sender_id)"');
    expect(list).toContain('resolveSenderAvatarName(senderId, memberNameById.value.get(senderId))');
    expect(list).toContain('memberNames');
  });

  it('对话页把「id → 内部名」传给消息列表，成员表里保留原始 name', () => {
    const page = readFileSync('src/mobile/pages/MobileChatPage.vue', 'utf8');
    expect(page).toContain(':member-names="memberNames"');
    expect(page).toContain('stableName: agent.name');
  });

  it('房间列表头像按内部名取（不再用 displayName 当哈希输入）', () => {
    const row = readFileSync('src/mobile/components/MobileRoomRow.vue', 'utf8');
    expect(row).toContain('return getAgentAvatarUrl(agent.name);');
    expect(row).not.toContain('getAgentAvatarUrl(avatarTitle(');
  });

  it('手机端设置页的操作者头像用 PC 同款大写 OPERATOR', () => {
    const settings = readFileSync('src/mobile/pages/MobileSettingsPage.vue', 'utf8');
    expect(settings).toContain("getAgentAvatarUrl('OPERATOR')");
    expect(settings).not.toContain("getAgentAvatarUrl('operator')");
  });
});
