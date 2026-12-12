import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import MobileChatComposer from '../components/chat/MobileChatComposer.vue';
import i18n from '../../i18n';

/**
 * 手机端对话页输入区的**微信形态**（#533）。
 *
 * 为什么要单独一份 `chrome` 形态：同一个 `MobileChatComposer` 也被督导区
 * `MobileAgentActivityPanel` 复用，#533 的范围只要对话页。所以这里同时钉两侧：
 *
 * 1. `chrome="wechat"`：通栏 bar + 白色圆角输入框（`__field`）+ 框内 @ + 右端胶囊发送；
 * 2. **不传 `chrome`（督导区/default）**：结构与改前逐字一致（`.mx-composer__row`、
 *    无 `__bar`/`__field`），保证「督导区不动」是可验证的，而不是口头承诺。
 *
 * 静态样式断言的理由同 `chatComposerImages.test.ts`：happy-dom 没有布局引擎，
 * 尺寸/圆角/底色只能读样式块；「真浏览器里长什么样」由两态截图取证（交付报告）。
 */
function mountComposer(overrides: Record<string, unknown> = {}) {
  return mount(MobileChatComposer, {
    props: { modelValue: '', 'onUpdate:modelValue': () => {}, ...overrides },
    global: { plugins: [i18n] },
  });
}

function styleBlockOf(file: string): string {
  const raw = readFileSync(file, 'utf8');
  const matched = raw.match(/<style[^>]*>([\s\S]*?)<\/style>/);
  return matched ? matched[1].replace(/\/\*[\s\S]*?\*\//g, '') : '';
}

function ruleBody(css: string, selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(`${escaped}\\s*\\{([^}]*)\\}`).exec(css)?.[1] ?? '';
}

const composerStyle = styleBlockOf('src/mobile/components/chat/MobileChatComposer.vue');

beforeEach(() => {
  document.body.innerHTML = '';
});

describe('MobileChatComposer 微信形态（#533）', () => {
  it('chrome="wechat"：通栏 + 白色圆角框 + 框内 @ + 右端胶囊发送', () => {
    const wrapper = mountComposer({ chrome: 'wechat', modelValue: '你好', mentionCandidates: [{ id: 1, name: '李哥', avatarUrl: '' }] });

    const bar = wrapper.find('.mx-composer__bar');
    expect(bar.exists()).toBe(true);
    expect(wrapper.find('.mx-composer__row').exists()).toBe(false);
    expect(wrapper.find('.mx-composer--wechat').exists()).toBe(true);

    // 左端圆形功能键在 bar 内、输入框外；输入框是那个白色圆角 `__field`
    const image = bar.find('.mx-composer__image');
    expect(image.exists()).toBe(true);
    expect(wrapper.find('.mx-composer__field').exists()).toBe(true);

    // 框内右侧的 @ 必须在 `__field` 里（而不是像存量形态那样排在输入框左边）
    const field = wrapper.find('.mx-composer__field');
    expect(field.find('textarea.mx-composer__input').exists()).toBe(true);
    expect(field.find('.mx-composer__at').exists()).toBe(true);
    expect(image.element.parentElement?.className).toContain('mx-composer__bar');

    // 右端主操作键
    expect(bar.find('.mx-composer__send').exists()).toBe(true);
  });

  it('不传 chrome（督导区 / 存量形态）：没有通栏与框内结构，图标仍在输入行左侧', () => {
    const wrapper = mountComposer({ modelValue: '你好', mentionCandidates: [{ id: 1, name: '李哥', avatarUrl: '' }] });

    expect(wrapper.find('.mx-composer__row').exists()).toBe(true);
    expect(wrapper.find('.mx-composer__bar').exists()).toBe(false);
    expect(wrapper.find('.mx-composer__field').exists()).toBe(false);
    expect(wrapper.find('.mx-composer--wechat').exists()).toBe(false);
    // 存量形态的类名与 DOM 顺序不变（#528 的既有判据依赖它）
    const html = wrapper.html();
    expect(html.indexOf('mx-composer__image')).toBeLessThan(html.indexOf('mx-composer__input'));
  });

  it('微信形态下功能不回退：选图点开 file input、发送在无草稿时禁用、有草稿时 emit', async () => {
    const picker = mountComposer({ chrome: 'wechat' });
    const input = picker.find('.mx-composer__image-input');
    expect(input.exists()).toBe(true);
    expect(input.attributes('accept')).toBe('image/*');
    const clickSpy = vi.spyOn(input.element as HTMLInputElement, 'click');
    // 限定在微信通栏里找按钮：形态没渲染时不能从存量分支「借」一个按钮让判据假绿。
    await picker.find('.mx-composer__bar .mx-composer__image').trigger('click');
    expect(clickSpy).toHaveBeenCalledTimes(1);

    // 空草稿：禁用且点不动
    const send = picker.find('.mx-composer__bar .mx-composer__send');
    expect(send.exists()).toBe(true);
    expect(send.attributes('disabled')).toBeDefined();
    await send.trigger('click');
    expect(picker.emitted('submit')).toBeUndefined();

    // 有草稿：可点、抛 submit
    const typed = mountComposer({ chrome: 'wechat', modelValue: '在吗' });
    await typed.find('.mx-composer__bar .mx-composer__send').trigger('click');
    expect(typed.emitted('submit')).toHaveLength(1);
  });

  it('静态口径：通栏浅灰底 + 底部安全区、白色圆角输入框、胶囊发送键', () => {
    const footer = ruleBody(composerStyle, '.mx-composer--wechat');
    expect(footer).toMatch(/background:\s*var\(--surface-page\)/);
    // 键盘收起时输入条下方保留底部安全区（home indicator 那条不被压掉）
    expect(footer).toMatch(/padding:[^;]*var\(--mx-safe-bottom\)/);
    // 但这一层必须是**可覆盖的**：页面在键盘展开时把 inset 变量压成 0px，
    // 兜底才回落 --mx-safe-bottom（PWA standalone 键盘展开会多垫 34pt，见 #533 补充）。
    expect(footer).toMatch(
      /padding:[^;]*var\(--mx-composer-inset-bottom,\s*var\(--mx-safe-bottom\)\)/,
    );

    const field = ruleBody(composerStyle, '.mx-composer--wechat .mx-composer__field');
    expect(field).toMatch(/background:\s*var\(--surface-panel\)/);
    expect(field).toMatch(/border-radius:\s*18px/);

    // 框内 textarea 不再自带边框/底色（那个白框是 `__field`）
    const inputRule = ruleBody(composerStyle, '.mx-composer--wechat .mx-composer__input');
    expect(inputRule).toMatch(/border:\s*0/);
    expect(inputRule).toMatch(/background:\s*transparent/);

    const send = ruleBody(composerStyle, '.mx-composer--wechat .mx-composer__send--pill');
    expect(send).toMatch(/border-radius:\s*999px/);
  });

  it('对话页接的是微信形态、督导区仍用默认形态（静态接线断言）', () => {
    const page = readFileSync('src/mobile/pages/MobileChatPage.vue', 'utf8');
    expect(page).toContain('chrome="wechat"');

    const panel = readFileSync('src/mobile/components/agent/MobileAgentActivityPanel.vue', 'utf8');
    const composerTag = /<MobileChatComposer[\s\S]*?\/>/.exec(panel)?.[0] ?? '';
    expect(composerTag).not.toBe('');
    expect(composerTag).not.toContain('chrome');
  });
});
