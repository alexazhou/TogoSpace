import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { SkillInfo } from '../../types';

/**
 * #512 P1：「技能」面板（只读列表 + 面板内详情视图）。
 *
 * 判据着力点：
 * - 这一屏**只读**，所以测的是「读得对」而不是「改得对」：列表字段、详情全文、文件清单；
 * - 长描述必须截断在列表、全文在详情（否则「点进去看详情」没有意义）；
 * - 空列表与加载失败都不能白屏，失败要给可重试的入口。
 */

const getSkills = vi.fn();

vi.mock('../../api', () => ({
  getSkills: (...args: unknown[]) => getSkills(...args),
}));

const SkillsPanel = (await import('../components/settings/panels/SkillsPanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(SkillsPanel, { global: { plugins: [makeI18n()] } });
}

function skill(name: string, description: string, isBuiltin: boolean, files: string[] = []): SkillInfo {
  return { name, description, is_builtin: isBuiltin, files };
}

beforeEach(() => {
  vi.clearAllMocks();
  getSkills.mockResolvedValue([
    skill(
      'code-review',
      // 刻意超过 40 字，验证列表截断（详情里要看得到全文）
      '审查代码质量并给出可执行的修改建议，覆盖可读性、边界条件、性能与并发安全，并附上复现步骤',
      true,
      ['SKILL.md', 'refs/checklist.md'],
    ),
    skill('my-helper', '用户自定义技能', false, []),
  ]);
});

describe('#512 设置面板 · 技能', () => {
  it('列表渲染：名称、内置/自定义标签、描述（超长截断），且不出现表格', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    const items = wrapper.findAll('.mx-list-item');
    expect(items.length).toBe(2);
    expect(items[0]!.text()).toContain('code-review');
    expect(items[0]!.text()).toContain('系统内置');
    expect(items[1]!.text()).toContain('用户添加');
    // 列表里是截断版（带省略号），不是全文
    expect(items[0]!.text()).toContain('…');
    expect(wrapper.find('table').exists()).toBe(false);
  });

  it('点行进详情：显示描述全文 + 文件清单（切到「相关文件」tab）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-list-item')[0]!.trigger('click');
    await flushPromises();

    // 详情视图：标题 + 类型 + 描述全文（没有省略号）
    expect(wrapper.text()).toContain('code-review');
    const desc = wrapper.find('.mx-detail__desc');
    expect(desc.exists()).toBe(true);
    expect(desc.text()).toContain('并附上复现步骤');
    expect(desc.text()).not.toContain('…');

    // 切到「相关文件」
    const filesTab = wrapper.findAll('.mx-segmented__item').find((b) => b.text().includes('相关文件'));
    await filesTab!.trigger('click');
    await flushPromises();

    const files = wrapper.findAll('.mx-file-item').map((n) => n.text());
    expect(files).toEqual(['SKILL.md', 'refs/checklist.md']);
  });

  it('详情里的返回回到列表（不回到设置首页 —— 这是面板内的一层）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-list-item')[0]!.trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.mx-list-item').length).toBe(0);

    await wrapper.find('.mx-subback').trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.mx-list-item').length).toBe(2);
  });

  it('每次打开详情都回到「描述」tab（不带上一次的 tab 状态）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-list-item')[0]!.trigger('click');
    await flushPromises();
    await wrapper.findAll('.mx-segmented__item').find((b) => b.text().includes('相关文件'))!.trigger('click');
    await flushPromises();
    expect(wrapper.find('.mx-file-list').exists()).toBe(true);

    await wrapper.find('.mx-subback').trigger('click');
    await flushPromises();
    await wrapper.findAll('.mx-list-item')[1]!.trigger('click');
    await flushPromises();

    expect(wrapper.find('.mx-detail__desc').exists()).toBe(true);
    expect(wrapper.find('.mx-file-list').exists()).toBe(false);
  });

  it('没有技能时给出空态文案，不白屏', async () => {
    getSkills.mockResolvedValueOnce([]);
    const wrapper = mountPanel();
    await flushPromises();
    expect(wrapper.find('.mx-empty').text()).toContain('当前没有可用的技能');
  });

  it('加载失败时给出错误与重试入口；重试成功后可正常列表', async () => {
    getSkills.mockRejectedValueOnce(new Error('500 from /skills'));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('.mx-inline-error').text()).toContain('500 from /skills');
    const retry = wrapper.findAll('button').find((b) => b.text().includes('重试'));
    expect(retry).toBeTruthy();

    await retry!.trigger('click');
    await flushPromises();
    expect(wrapper.findAll('.mx-list-item').length).toBe(2);
    expect(wrapper.find('.mx-inline-error').exists()).toBe(false);
  });

  it('详情里文件为空时显示「无」而不是空块', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.findAll('.mx-list-item')[1]!.trigger('click');
    await flushPromises();
    await wrapper.findAll('.mx-segmented__item').find((b) => b.text().includes('相关文件'))!.trigger('click');
    await flushPromises();

    expect(wrapper.find('.mx-file-list').exists()).toBe(false);
    expect(wrapper.find('.mx-detail__desc').text()).toBe('无');
  });
});
