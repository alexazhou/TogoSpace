import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { TeamSummary } from '../../types';
import SettingsOptionGroup from '../components/settings/SettingsOptionGroup.vue';
import SettingsTeamList from '../components/settings/SettingsTeamList.vue';
import SettingsAccountCard from '../components/settings/SettingsAccountCard.vue';

/**
 * #503 设置页三个子组件的判据（挂真组件，不测实现细节）：
 * 选项组只发一次选择、团队列表区分当前/停用/切换中、账号卡退出是两步确认。
 */

/** 组件里的标签文案已走 i18n，挂载时必须带插件（真实页面也是这么挂的）。 */
const i18n = createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN, en } });
const global = { plugins: [i18n] };

function team(id: number, name: string, enabled = true): TeamSummary {
  return {
    id,
    name,
    i18n: {},
    working_directory: `/tmp/team-${id}`,
    config: {},
    max_function_calls: null,
    enabled,
    created_at: '2026-12-06T00:00:00Z',
    updated_at: '2026-12-06T00:00:00Z',
  };
}

describe('mobile/components/settings/SettingsOptionGroup', () => {
  const options = [
    { value: 'light', label: '浅色' },
    { value: 'dark', label: '深色' },
    { value: 'system', label: '跟随系统' },
  ];

  it('标出当前选中项，点击其它项只发一次 select', async () => {
    const wrapper = mount(SettingsOptionGroup, { props: { modelValue: 'light', options }, global });
    const buttons = wrapper.findAll('button');
    expect(buttons).toHaveLength(3);
    expect(buttons[0]?.attributes('aria-checked')).toBe('true');
    expect(buttons[2]?.attributes('aria-checked')).toBe('false');

    await buttons[2]?.trigger('click');
    expect(wrapper.emitted('select')).toEqual([['system']]);
  });

  it('重复点当前项不发事件（避免无意义的重复写入）', async () => {
    const wrapper = mount(SettingsOptionGroup, { props: { modelValue: 'dark', options }, global });
    await wrapper.findAll('button')[1]?.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
  });

  it('禁用时点击不发事件', async () => {
    const wrapper = mount(SettingsOptionGroup, { props: { modelValue: 'light', options, disabled: true }, global });
    await wrapper.findAll('button')[1]?.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
    expect(wrapper.find('[role="radiogroup"]').exists()).toBe(true);
  });
});

describe('mobile/components/settings/SettingsTeamList', () => {
  it('列出全部团队，当前团队标 aria-checked', () => {
    const wrapper = mount(SettingsTeamList, {
      props: { teams: [team(1, 'Alpha'), team(2, 'Beta')], activeId: 2 },
      global,
    });
    const rows = wrapper.findAll('button');
    expect(rows).toHaveLength(2);
    expect(rows[0]?.attributes('aria-checked')).toBe('false');
    expect(rows[1]?.attributes('aria-checked')).toBe('true');
  });

  it('点非当前团队发 select；点当前团队不发', async () => {
    const wrapper = mount(SettingsTeamList, {
      props: { teams: [team(1, 'Alpha'), team(2, 'Beta')], activeId: 2 },
      global,
    });
    const rows = wrapper.findAll('button');
    await rows[1]?.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();

    await rows[0]?.trigger('click');
    expect(wrapper.emitted('select')).toEqual([[1]]);
  });

  it('停用团队仍然列出来但不可点（不能让人以为团队丢了）', async () => {
    const wrapper = mount(SettingsTeamList, {
      props: { teams: [team(1, 'Alpha', false), team(2, 'Beta')], activeId: 2 },
      global,
    });
    const disabledRow = wrapper.findAll('button')[0];
    expect(disabledRow?.attributes('disabled')).toBeDefined();
    await disabledRow?.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
    expect(wrapper.text()).toContain('已停用');
  });

  it('切换中禁用其它行，避免并发切换', async () => {
    const wrapper = mount(SettingsTeamList, {
      props: { teams: [team(1, 'Alpha'), team(2, 'Beta'), team(3, 'Gamma')], activeId: 1, busyId: 2 },
      global,
    });
    const rows = wrapper.findAll('button');
    expect(rows[1]?.text()).toContain('切换中');
    await rows[2]?.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
  });
});

describe('mobile/components/settings/SettingsAccountCard', () => {
  const details = [{ label: 'Token', value: 'abcd••••（12）' }];

  it('展示身份与细节，退出是两步确认', async () => {
    const wrapper = mount(SettingsAccountCard, {
      props: { avatarUrl: '/avatars/001.png', title: 'Token 鉴权 · 已登录', details, canLogout: true },
      global,
    });
    expect(wrapper.text()).toContain('Token 鉴权 · 已登录');
    expect(wrapper.text()).toContain('abcd••••（12）');
    expect(wrapper.emitted('logout')).toBeUndefined();

    await wrapper.find('.mx-set-account__logout').trigger('click');
    expect(wrapper.emitted('logout')).toBeUndefined();
    expect(wrapper.text()).toContain('确认退出');

    await wrapper.find('.mx-set-account__logout').trigger('click');
    expect(wrapper.emitted('logout')).toEqual([[]]);
  });

  it('取消后回到未确认状态，不发 logout', async () => {
    const wrapper = mount(SettingsAccountCard, {
      props: { avatarUrl: '/avatars/001.png', title: 'Token 鉴权 · 已登录', details, canLogout: true },
      global,
    });
    await wrapper.find('.mx-set-account__logout').trigger('click');
    await wrapper.find('.mx-set-account__cancel').trigger('click');
    expect(wrapper.emitted('logout')).toBeUndefined();
    expect(wrapper.text()).not.toContain('确认退出');
  });

  it('无鉴权实例不显示退出入口', () => {
    const wrapper = mount(SettingsAccountCard, {
      props: { avatarUrl: '/avatars/001.png', title: '无需鉴权', details: [], canLogout: false },
      global,
    });
    expect(wrapper.find('.mx-set-account__logout').exists()).toBe(false);
  });
});
