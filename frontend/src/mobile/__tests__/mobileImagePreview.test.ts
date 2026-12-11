import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import MobileImagePreview from '../components/chat/MobileImagePreview.vue';
import i18n from '../../i18n';

/**
 * 手机端全屏图片预览（#528 T6）。
 *
 * 交互判据全部走**真实事件**：touchstart → touchend 的位移决定「切图」还是「关闭」，
 * 因此这里必须给触摸事件带上 clientX/clientY（happy-dom 不会自己造坐标）。
 */
const images = [
  { url: 'blob:one', filename: 'one.png' },
  { url: 'blob:two', filename: 'two.png' },
  { url: 'blob:three', filename: 'three.png' },
];

function mountPreview(startIndex = 0) {
  return mount(MobileImagePreview, {
    props: { images, startIndex },
    global: { plugins: [i18n] },
  });
}

function swipe(wrapper: ReturnType<typeof mountPreview>, fromX: number, fromY: number, toX: number, toY: number) {
  void wrapper.trigger('touchstart', { touches: [{ clientX: fromX, clientY: fromY }] });
  return wrapper.trigger('touchend', { touches: [], changedTouches: [{ clientX: toX, clientY: toY }] });
}

function styleBlockOf(file: string): string {
  const raw = readFileSync(file, 'utf8');
  const matched = raw.match(/<style[^>]*>([\s\S]*?)<\/style>/);
  return matched ? matched[1].replace(/\/\*[\s\S]*?\*\//g, '') : '';
}

const previewStyle = styleBlockOf('src/mobile/components/chat/MobileImagePreview.vue');

beforeEach(() => {
  document.body.innerHTML = '';
});

describe('mobile/components/chat/MobileImagePreview（#528）', () => {
  it('渲染当前图与计数器', () => {
    const wrapper = mountPreview(1);
    expect(wrapper.find('[data-testid="mobile-image-preview-image"]').attributes('src')).toBe('blob:two');
    expect(wrapper.find('.mx-image-preview__counter').text()).toBe('2 / 3');
  });

  it('点击空白处关闭；点工具栏不关闭', async () => {
    const wrapper = mountPreview();
    await wrapper.find('.mx-image-preview__toolbar').trigger('click');
    expect(wrapper.emitted('close')).toBeUndefined();

    await wrapper.find('.mx-image-preview').trigger('click');
    expect(wrapper.emitted('close')).toHaveLength(1);
  });

  it('左滑切下一张、右滑切上一张（阈值内不切）', async () => {
    const wrapper = mountPreview(1);
    // 左滑 60px → 下一张
    await swipe(wrapper, 300, 400, 240, 402);
    expect(wrapper.find('.mx-image-preview__counter').text()).toBe('3 / 3');
    // 右滑 60px → 回到第 2 张
    await swipe(wrapper, 240, 400, 300, 398);
    expect(wrapper.find('.mx-image-preview__counter').text()).toBe('2 / 3');
    // 只滑 20px（手抖）→ 不切
    await swipe(wrapper, 300, 400, 280, 400);
    expect(wrapper.find('.mx-image-preview__counter').text()).toBe('2 / 3');
  });

  it('首尾不循环：第一张右滑、最后一张左滑都停在原地', async () => {
    const first = mountPreview(0);
    await swipe(first, 300, 400, 360, 400);
    expect(first.find('.mx-image-preview__counter').text()).toBe('1 / 3');

    const last = mountPreview(2);
    await swipe(last, 300, 400, 240, 400);
    expect(last.find('.mx-image-preview__counter').text()).toBe('3 / 3');
  });

  it('下拉超过阈值关闭；轻微下拉不关闭', async () => {
    const wrapper = mountPreview(1);
    await swipe(wrapper, 200, 200, 205, 240); // 只下拉 40px
    expect(wrapper.emitted('close')).toBeUndefined();

    await swipe(wrapper, 200, 200, 203, 340); // 下拉 140px
    expect(wrapper.emitted('close')).toHaveLength(1);
  });

  it('点圆点直接跳转', async () => {
    const wrapper = mountPreview(0);
    await wrapper.find('[data-testid="mobile-image-dot-2"]').trigger('click');
    expect(wrapper.find('.mx-image-preview__counter').text()).toBe('3 / 3');
  });

  it('保存图片：用当前图的 blob 地址 + 附件名触发下载', async () => {
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const wrapper = mountPreview(1);
    await wrapper.find('.mx-image-preview__action').trigger('click');
    expect(clickSpy).toHaveBeenCalledTimes(1);
    const anchor = clickSpy.mock.instances[0] as unknown as HTMLAnchorElement;
    expect(anchor.download).toBe('two.png');
    expect(anchor.href).toContain('blob:two');
    clickSpy.mockRestore();
  });

  it('单图时不渲染圆点', () => {
    const wrapper = mount(MobileImagePreview, {
      props: { images: [images[0]], startIndex: 0 },
      global: { plugins: [i18n] },
    });
    expect(wrapper.find('.mx-image-preview__dots').exists()).toBe(false);
  });

  it('Esc 也能关闭（外接键盘 / 桌面调试）', async () => {
    const wrapper = mountPreview();
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await wrapper.vm.$nextTick();
    expect(wrapper.emitted('close')).toHaveLength(1);
  });

  it('静态口径：横屏安全区左右留白、圆点 44×44 命中区', () => {
    const root = previewStyle.match(/\.mx-image-preview\s*\{([^}]*)\}/)?.[1] ?? '';
    expect(root).toMatch(/var\(--mx-safe-left/);
    expect(root).toMatch(/var\(--mx-safe-right/);
    expect(root).toMatch(/env\(safe-area-inset-top/);
    expect(root).toMatch(/env\(safe-area-inset-bottom/);

    const dot = previewStyle.match(/\.mx-image-preview__dot::after\s*\{([^}]*)\}/)?.[1] ?? '';
    expect(dot).toMatch(/width:\s*44px/);
    expect(dot).toMatch(/height:\s*44px/);
  });
});
