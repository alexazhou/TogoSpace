import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import SettingsIcon from '../components/settings/SettingsIcon.vue';
import SettingsRow from '../components/settings/SettingsRow.vue';
import SettingsTeamCard from '../components/settings/SettingsTeamCard.vue';
import SettingsThemeShortcut from '../components/settings/SettingsThemeShortcut.vue';

/**
 * #507 新增的四个展示组件（它们自己不碰状态，所以断言只看「给什么渲染什么 + 有没有把点击抛出去」）。
 *
 * 重点盯两条容易被做成假象的地方：
 * 1. **不可点的行不许出现箭头**——箭头是「可以点进去」的承诺。
 * 2. **团队卡片的状态点不许有默认绿**——`status` 必须由调用方传真实值。
 */

const i18n = createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN } });

describe('mobile/components/settings/SettingsIcon', () => {
  it('每个语义名都渲染出字形（不会出现空白方块）', () => {
    const names = ['appearance', 'language', 'team', 'system', 'version', 'account', 'server'] as const;
    for (const name of names) {
      const wrapper = mount(SettingsIcon, { props: { name } });
      expect(wrapper.find('svg').exists()).toBe(true);
      // 至少一条绘制指令，否则就是个空图标
      expect(wrapper.findAll('path, circle, rect').length).toBeGreaterThan(0);
    }
  });

  it('色调与尺寸落到样式变量上，尺寸可覆盖', () => {
    const wrapper = mount(SettingsIcon, { props: { name: 'team', tone: 'green', size: 38 } });
    const style = wrapper.attributes('style') ?? '';
    expect(style).toContain('--sicon-hue: #4ec6b0');
    expect(style).toContain('width: 38px');
    expect(style).toContain('height: 38px');
  });

  it('未知色调回落到蓝色，不抛错', () => {
    const wrapper = mount(SettingsIcon, { props: { name: 'team', tone: 'nope' as never } });
    expect(wrapper.attributes('style')).toContain('#4a9eff');
  });
});

describe('mobile/components/settings/SettingsRow', () => {
  it('可点行渲染成 button：有箭头、点击抛 select', async () => {
    const wrapper = mount(SettingsRow, { props: { icon: 'appearance', label: '主题', value: '深色' } });
    expect(wrapper.element.tagName).toBe('BUTTON');
    expect(wrapper.find('.mx-set-row__chevron').exists()).toBe(true);
    expect(wrapper.text()).toContain('深色');

    await wrapper.trigger('click');
    expect(wrapper.emitted('select')).toHaveLength(1);
  });

  it('不可点行渲染成 div：没有箭头、点击不抛事件', async () => {
    const wrapper = mount(SettingsRow, {
      props: { icon: 'version', label: '软件版本', value: '0.6.14', interactive: false },
    });
    expect(wrapper.element.tagName).toBe('DIV');
    expect(wrapper.find('.mx-set-row__chevron').exists()).toBe(false);

    await wrapper.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
  });

  it('失败态的值用危险性颜色类，不靠猜颜色', () => {
    const wrapper = mount(SettingsRow, {
      props: { icon: 'version', label: '软件版本', value: '未设置', valueTone: 'danger', interactive: false },
    });
    expect(wrapper.find('.mx-set-row__value').classes()).toContain('is-danger');
  });

  it('禁用时可点行不抛事件', async () => {
    const wrapper = mount(SettingsRow, { props: { icon: 'language', label: '语言', disabled: true } });
    await wrapper.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
    expect(wrapper.classes()).toContain('is-disabled');
  });
});

describe('mobile/components/settings/SettingsTeamCard', () => {
  it('渲染团队名 + 主机 + 状态文字，点击抛 select', async () => {
    const wrapper = mount(SettingsTeamCard, {
      props: { teamName: 'Alpha', host: 'localhost:8180', status: 'connected', statusText: '已连接' },
    });
    expect(wrapper.text()).toContain('Alpha');
    expect(wrapper.text()).toContain('localhost:8180');
    expect(wrapper.text()).toContain('已连接');

    await wrapper.trigger('click');
    expect(wrapper.emitted('select')).toHaveLength(1);
  });

  it('状态点严格跟随传入的 status（没有默认绿点）', () => {
    const cases = [
      { status: 'connected' as const, expected: 'connected' },
      { status: 'connecting' as const, expected: 'connecting' },
      { status: 'offline' as const, expected: 'offline' },
    ];
    for (const item of cases) {
      const wrapper = mount(SettingsTeamCard, {
        props: { teamName: 'Alpha', host: 'h:1', status: item.status, statusText: 'x' },
      });
      expect(wrapper.find('.mx-set-teamcard__status').attributes('data-status')).toBe(item.expected);
    }
  });

  it('没有团队时显示占位，且不渲染状态（不编造「已连接」）', () => {
    const wrapper = mount(SettingsTeamCard, {
      props: { teamName: '', host: '', status: 'connected', statusText: '已连接', placeholder: '暂无团队' },
    });
    expect(wrapper.text()).toContain('暂无团队');
    expect(wrapper.find('.mx-set-teamcard__status').exists()).toBe(false);
  });

  it('切换中禁用整卡，点击不抛事件', async () => {
    const wrapper = mount(SettingsTeamCard, {
      props: { teamName: 'Alpha', host: 'h:1', status: 'connected', statusText: '已连接', busy: true },
    });
    expect(wrapper.attributes('disabled')).toBeDefined();
    await wrapper.trigger('click');
    expect(wrapper.emitted('select')).toBeUndefined();
  });
});

describe('mobile/components/settings/SettingsThemeShortcut', () => {
  it('三种模式各有自己的字形（不是同一个图标换色）', () => {
    const shapes = (['light', 'dark', 'system'] as const).map((mode) => {
      const wrapper = mount(SettingsThemeShortcut, { props: { mode, resolved: 'light', label: 'x' } });
      return wrapper.find('svg').html();
    });
    expect(new Set(shapes).size).toBe(3);
  });

  it('系统模式下多一个「实际生效」标记与虚线边', () => {
    const wrapper = mount(SettingsThemeShortcut, {
      props: { mode: 'system', resolved: 'dark', label: '切换主题（当前：跟随系统）' },
    });
    expect(wrapper.classes()).toContain('is-system');
    expect(wrapper.find('.mx-theme-shortcut__resolved').attributes('data-resolved')).toBe('dark');
  });

  it('点击抛 toggle，无障碍标签用传入文案', async () => {
    const wrapper = mount(SettingsThemeShortcut, {
      props: { mode: 'dark', resolved: 'dark', label: '切换主题（当前：深色）' },
    });
    expect(wrapper.attributes('aria-label')).toContain('深色');
    await wrapper.trigger('click');
    expect(wrapper.emitted('toggle')).toHaveLength(1);
  });
});
