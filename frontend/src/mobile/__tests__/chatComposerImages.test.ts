import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { mount } from '@vue/test-utils';
import MobileChatComposer from '../components/chat/MobileChatComposer.vue';
import i18n from '../../i18n';
import type { PendingImageItem } from '../../composables/useChatImageAttachments';

/**
 * 手机端输入区的图片能力（#528 T6）。
 *
 * 断言分两层：
 * 1. **行为**：选图按钮 / 粘贴把文件抛给父组件（`addImages`），预览条的移除与重试被转发，
 *    「有图无字」也能发送；
 * 2. **静态口径**：`accept="image/*"`（调起相册/拍照）、图片按钮 `::after` 撑到 44×44
 *    命中区（#523 规则）、预览条单行横向滚动 + 限高（虚拟键盘不把输入行挤出可视区）。
 *    尺寸类断言必须静态读样式 —— happy-dom 没有布局引擎，`getBoundingClientRect` 恒 0。
 */
function mountComposer(overrides: Record<string, unknown> = {}) {
  return mount(MobileChatComposer, {
    props: { modelValue: '', 'onUpdate:modelValue': () => {}, ...overrides },
    global: { plugins: [i18n] },
  });
}

function pendingItem(localId = 'img-1', status: PendingImageItem['status'] = 'pending'): PendingImageItem {
  return {
    localId,
    file: new File([new Uint8Array([1, 2, 3])], `${localId}.png`, { type: 'image/png' }),
    previewUrl: `blob:${localId}`,
    status,
  };
}

function imageFile(name = 'photo.png', type = 'image/png'): File {
  return new File([new Uint8Array([1, 2, 3, 4])], name, { type });
}

function styleBlockOf(file: string): string {
  const raw = readFileSync(file, 'utf8');
  const matched = raw.match(/<style[^>]*>([\s\S]*?)<\/style>/);
  return matched ? matched[1].replace(/\/\*[\s\S]*?\*\//g, '') : '';
}

const composerStyle = styleBlockOf('src/mobile/components/chat/MobileChatComposer.vue');

beforeEach(() => {
  document.body.innerHTML = '';
});

describe('mobile/components/chat/MobileChatComposer 图片接入（#528）', () => {
  it('点选图按钮 → 触发隐藏 file input（accept=image/* 调起相册/拍照）', async () => {
    const wrapper = mountComposer();
    const input = wrapper.find('.mx-composer__image-input');
    expect(input.exists()).toBe(true);
    expect(input.attributes('accept')).toBe('image/*');
    expect(input.attributes('type')).toBe('file');

    const clickSpy = vi.spyOn(input.element as HTMLInputElement, 'click');
    await wrapper.find('.mx-composer__image').trigger('click');
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it('选完图 change → 把文件抛给父组件', async () => {
    const wrapper = mountComposer();
    const input = wrapper.find('.mx-composer__image-input');
    const files = [imageFile('a.png'), imageFile('b.jpg', 'image/jpeg')];
    Object.defineProperty(input.element, 'files', { value: files, configurable: true });

    await input.trigger('change');
    const emitted = wrapper.emitted('addImages');
    expect(emitted).toHaveLength(1);
    expect((emitted?.[0][0] as File[]).map((file) => file.name)).toEqual(['a.png', 'b.jpg']);
  });

  it('粘贴图片 → 抛 addImages 并阻止默认插入', async () => {
    const wrapper = mountComposer();
    const file = imageFile('pasted.png');
    const event = {
      clipboardData: { files: [file], items: [] },
      preventDefault: vi.fn(),
    };
    await wrapper.find('textarea').trigger('paste', event);
    expect(event.preventDefault).toHaveBeenCalled();
    const emitted = wrapper.emitted('addImages');
    expect(emitted).toHaveLength(1);
    expect((emitted?.[0][0] as File[])[0].name).toBe('pasted.png');
  });

  it('粘贴非图片内容不拦截（保持默认行为）', async () => {
    const wrapper = mountComposer();
    const event = {
      clipboardData: { files: [new File(['x'], 'note.txt', { type: 'text/plain' })], items: [] },
      preventDefault: vi.fn(),
    };
    await wrapper.find('textarea').trigger('paste', event);
    expect(event.preventDefault).not.toHaveBeenCalled();
    expect(wrapper.emitted('addImages')).toBeUndefined();
  });

  it('预览条渲染在输入行上方，移除/重试分别转发', async () => {
    const wrapper = mountComposer({ attachments: [pendingItem('img-1'), pendingItem('img-2', 'failed')] });
    const strip = wrapper.find('.chat-image-strip');
    expect(strip.exists()).toBe(true);
    expect(strip.findAll('.chat-image-strip__item')).toHaveLength(2);

    // 预览条必须在 `.mx-composer__row` 之前（DOM 顺序即「上方」）
    const html = wrapper.html();
    expect(html.indexOf('chat-image-strip')).toBeLessThan(html.indexOf('mx-composer__row'));

    await strip.find('.chat-image-strip__remove').trigger('click');
    expect(wrapper.emitted('removeImage')?.[0]).toEqual(['img-1']);

    await strip.find('.chat-image-strip__retry').trigger('click');
    expect(wrapper.emitted('retryImage')?.[0]).toEqual(['img-2']);
  });

  it('有图无文字也能发送（canSend 由父组件按「草稿或图片」算）', async () => {
    const wrapper = mountComposer({ attachments: [pendingItem()], canSend: true });
    const send = wrapper.find('.mx-composer__send');
    expect(send.attributes('disabled')).toBeUndefined();
    await send.trigger('click');
    expect(wrapper.emitted('submit')).toHaveLength(1);
  });

  it('canSend=false 时即使有草稿也禁用（上传中的情形）', () => {
    const wrapper = mountComposer({ modelValue: '你好', canSend: false });
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeDefined();
  });

  it('父组件不接管 canSend 时退化为存量口径（草稿非空）', () => {
    const wrapper = mountComposer({ modelValue: '' });
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeDefined();
  });

  it('图片被拒提示渲染出来', () => {
    const wrapper = mountComposer({ imageNotice: '不支持的图片格式：a.heic' });
    expect(wrapper.find('.mx-composer__image-notice').text()).toBe('不支持的图片格式：a.heic');
  });

  it('静态口径：图片按钮用 ::after 撑到 44×44 命中区（#523 规则）', () => {
    expect(composerStyle).toMatch(/\.mx-composer__image\s*\{[^}]*position:\s*relative/);
    const slop = composerStyle.match(/\.mx-composer__image::after\s*\{([^}]*)\}/)?.[1] ?? '';
    expect(slop).toMatch(/width:\s*44px/);
    expect(slop).toMatch(/height:\s*44px/);
    expect(slop).toContain('translate(-50%, -50%)');
  });

  it('静态口径：预览条单行横向滚动且限高（虚拟键盘弹出时不挤出可视区）', () => {
    const imagesRule = composerStyle.match(/\.mx-composer__images\s+:deep\(\.chat-image-strip\)\s*\{([^}]*)\}/)?.[1] ?? '';
    expect(imagesRule).toMatch(/flex-wrap:\s*nowrap/);
    expect(imagesRule).toMatch(/overflow-x:\s*auto/);
    expect(imagesRule).toMatch(/max-height:\s*\d+px/);
  });
});
