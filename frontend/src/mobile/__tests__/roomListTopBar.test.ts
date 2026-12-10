import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import type { TeamSummary } from '../../types';
import { useMobileTheme } from '../composables/useMobileTheme';
// eslint-disable-next-line import/first
import MobileTopBar from '../components/MobileTopBar.vue';

/**
 * #510 的顶栏判据：**会话列表页的顶栏**（任务页已改成自己的合并头部，不再复用这条顶栏）。
 *
 * 判据刻意钉「DOM 里有什么、点了会怎样」，不钉 class 内部实现：
 * 1. 头像（`mx-topbar__team-icon` 及其 `img`）必须**真的不存在**——不是视觉上盖住/缩成 0，
 *    所以查 `find`/`findAll` 的条数，而不是查样式（样式断言在「看着没有」和「真没有」之间分不开）。
 * 2. 搜索 / 新建 / 主题三个入口必须都在且各有行为：丢掉头像不能顺手丢掉功能。
 * 3. 团队切换仍然可用：选别的团队 emit `switch-team`，选当前团队不 emit。
 */

function makeTeam(id: number, name: string, display: string): TeamSummary {
  return {
    id,
    name,
    i18n: { display_name: { 'zh-CN': display } },
    working_directory: '',
    config: {},
    max_function_calls: null,
    enabled: true,
    created_at: '2026-12-06T10:00:00',
    updated_at: '2026-12-06T10:00:00',
  } as TeamSummary;
}

const teams = [makeTeam(2, 'product', '产品组'), makeTeam(3, 'core', '内核组')];

function mountBar(props: Record<string, unknown> = {}) {
  const i18n = createI18n({ legacy: false, locale: 'zh-CN', messages: { 'zh-CN': zhCN } });
  const wrapper = mount(MobileTopBar, {
    props: { teams, teamId: 2, ...props },
    global: { plugins: [i18n] },
  });
  return { wrapper, t: i18n.global.t };
}

/** 按 aria-label 取按钮：不比 class 顺序，入口增减时判据不会假红。 */
function buttonByLabel(wrapper: ReturnType<typeof mountBar>['wrapper'], label: string) {
  return wrapper.findAll('button').find((button) => button.attributes('aria-label') === label) ?? null;
}

beforeEach(() => {
  // 主题是模块级状态，逐条用例先钉成亮色，暗色只在需要时切。
  useMobileTheme().setMode('light');
});

describe('手机端顶栏 · 首页形态（#510 去掉团队头像）', () => {
  it('团队头像元素在 DOM 里不存在（连它的 img 和占位块都没有），团队名照常显示', () => {
    const { wrapper } = mountBar();

    expect(wrapper.find('.mx-topbar__team-icon').exists()).toBe(false);
    expect(wrapper.findAll('img')).toHaveLength(0);
    expect(wrapper.find('.mx-topbar__team-name').text()).toBe('产品组');
  });

  it('搜索 / 新建对话 / 主题三个入口都在：丢头像不丢功能', async () => {
    const { wrapper, t } = mountBar();

    // 主题按钮是共用组件（`MobileThemeButton`），不算在顶栏自己的 icon-btn 里。
    expect(wrapper.findAll('.mx-topbar__icon-btn')).toHaveLength(2);

    const search = buttonByLabel(wrapper, t('console.searchRoomsPlaceholder'));
    expect(search).not.toBeNull();
    await search!.trigger('click');
    expect(wrapper.find('.mx-topbar__input').exists()).toBe(true);

    // 搜索展开时整行让给输入框（#492 的取舍）——先收起，才谈得上另外两个入口。
    const close = buttonByLabel(wrapper, t('mobile.closeSearch'));
    expect(close).not.toBeNull();
    await close!.trigger('click');
    expect(wrapper.find('.mx-topbar__input').exists()).toBe(false);

    const newRoom = buttonByLabel(wrapper, t('room.newRoom'));
    expect(newRoom).not.toBeNull();
    await newRoom!.trigger('click');
    expect(wrapper.emitted('new-room')).toHaveLength(1);

    // 亮色态：按钮给「切到暗色」，点一下真的切暗并换图标说明。
    const themeButton = buttonByLabel(wrapper, t('topbar.switchToDark'));
    expect(themeButton).not.toBeNull();
    await themeButton!.trigger('click');
    expect(useMobileTheme().isDark.value).toBe(true);
    expect(buttonByLabel(wrapper, t('topbar.switchToLight'))).not.toBeNull();
  });

  it('在下拉里选别的团队会 emit switch-team(目标 id)；选当前团队不 emit', async () => {
    const { wrapper } = mountBar();

    await wrapper.find('.mx-topbar__team').trigger('click');
    const items = wrapper.findAll('.mx-topbar__menu-item');
    expect(items).toHaveLength(teams.length);

    // 先点当前团队（第 0 条 = 产品组，teamId 2）：只关菜单，不该发切换。
    await items[0].trigger('click');
    expect(wrapper.emitted('switch-team')).toBeUndefined();

    await wrapper.find('.mx-topbar__team').trigger('click');
    await wrapper.findAll('.mx-topbar__menu-item')[1].trigger('click');
    expect(wrapper.emitted('switch-team')).toEqual([[3]]);
  });

  it('顶栏显示活动中的 Agent 数量，有活动成员时高亮且点击可查看名单', async () => {
    const { wrapper } = mountBar({
      activeAgentCount: 2,
      activeAgentNames: ['小马哥', '架构师'],
    });

    const pill = wrapper.find('.mx-topbar__status-pill');
    expect(pill.exists()).toBe(true);
    expect(pill.classes()).toContain('mx-topbar__status-pill--active');
    expect(pill.text()).toBe('2 活跃');

    await pill.trigger('click');
    expect(wrapper.find('.mx-topbar__status-popover').text()).toContain('小马哥');
    expect(wrapper.find('.mx-topbar__status-popover').text()).toContain('架构师');
  });
});
