import { mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { afterEach, describe, expect, it, vi } from 'vitest';

/**
 * #527：聊天输入区的图片入口（粘贴 / 选图 / 拖拽）。
 *
 * 契约（与设计 §3.2.1 一致）：
 * - **粘贴**：剪贴板里有图片文件就走 `addImages`；纯图片粘贴要 `preventDefault`，
 *   避免 textarea 里多出一个空格/换行把 `content` 弄脏。
 * - **选图**：`<input type=file>` 选中后同样走 `addImages`，并清空 `value`
 *   （否则第二次选同一张图不触发 `change`）。
 * - **拖拽**：浏览器形态能拿到 `File`，图片进待发列表、非图片仍按旧逻辑插文件名；
 *   桌面（Tauri）形态拿不到文件内容，图片只提示改粘贴/选图，**不插草稿**。
 * - **发送按钮可用性**：由父组件传 `canSend`（有图无字也可发）。
 */
function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh',
    missingWarn: false,
    fallbackWarn: false,
    messages: {
      zh: {
        chat: {
          inputPlaceholder: '输入消息',
          sendHint: 'Enter 发送',
          send: '发送',
          imagePick: '选图',
          imageDropHint: '松开以添加图片',
          imageUploading: '上传中',
          imageUploadFailed: '上传失败',
          imageRetry: '重试',
          imageRemove: '移除',
        },
      },
    },
  });
}

const tauriState = { value: false };
vi.mock('../../../utils/platform', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../utils/platform')>();
  return { ...actual, isTauri: () => tauriState.value };
});

import ChatComposer from '../ChatComposer.vue';

function mountComposer(extraProps: Record<string, unknown> = {}) {
  return mount(ChatComposer, {
    props: {
      draft: '',
      dragging: false,
      composerStyle: {},
      notice: '',
      ...extraProps,
    },
    global: { plugins: [makeI18n()] },
  });
}

function imageFile(name = 'a.png', type = 'image/png'): File {
  return new File(['x'], name, { type });
}

afterEach(() => {
  tauriState.value = false;
  vi.restoreAllMocks();
});

describe('ChatComposer 图片入口', () => {
  it('粘贴图片文件 → emit addImages，且纯图片粘贴 preventDefault', async () => {
    const wrapper = mountComposer();
    const textarea = wrapper.find('textarea');
    const event = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent;
    const file = imageFile();
    Object.defineProperty(event, 'clipboardData', {
      value: {
        files: [file],
        items: [],
        getData: () => '',
      },
    });

    textarea.element.dispatchEvent(event);

    const emitted = wrapper.emitted('addImages');
    expect(emitted).toHaveLength(1);
    expect((emitted![0]![0] as File[])[0]!.name).toBe('a.png');
    expect(event.defaultPrevented).toBe(true);
  });

  it('粘贴同时含文字时不 preventDefault（文字照常进草稿）', async () => {
    const wrapper = mountComposer();
    const textarea = wrapper.find('textarea');
    const event = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent;
    Object.defineProperty(event, 'clipboardData', {
      value: {
        files: [imageFile()],
        items: [],
        getData: () => 'hello',
      },
    });

    textarea.element.dispatchEvent(event);

    expect(wrapper.emitted('addImages')).toHaveLength(1);
    expect(event.defaultPrevented).toBe(false);
  });

  it('粘贴纯文本不发 addImages', async () => {
    const wrapper = mountComposer();
    const textarea = wrapper.find('textarea');
    const event = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent;
    Object.defineProperty(event, 'clipboardData', {
      value: { files: [], items: [], getData: () => 'hello' },
    });

    textarea.element.dispatchEvent(event);

    expect(wrapper.emitted('addImages')).toBeUndefined();
  });

  it('选图按钮把选中的文件交给 addImages，并清空 input.value（可重复选同一张）', async () => {
    const wrapper = mountComposer();
    const input = wrapper.find('input.composer-image-input');
    expect(input.attributes('accept')).toBe('image/png,image/jpeg,image/webp,image/gif');
    expect(input.attributes('multiple')).toBeDefined();

    const file = imageFile('b.webp', 'image/webp');
    Object.defineProperty(input.element, 'files', { value: [file], configurable: true });
    await input.trigger('change');

    const emitted = wrapper.emitted('addImages');
    expect(emitted).toHaveLength(1);
    expect((emitted![0]![0] as File[])[0]!.name).toBe('b.webp');
    expect((input.element as HTMLInputElement).value).toBe('');
  });

  it('浏览器形态拖入图片 → addImages；非图片仍按旧逻辑插文件名', async () => {
    const wrapper = mountComposer();
    const textarea = wrapper.find('textarea');
    const image = imageFile('c.png');
    const txt = new File(['x'], 'note.txt', { type: 'text/plain' });

    const event = new Event('drop', { bubbles: true, cancelable: true }) as DragEvent;
    Object.defineProperty(event, 'dataTransfer', {
      value: { files: [image, txt], types: ['Files'] },
    });
    textarea.element.dispatchEvent(event);

    const images = wrapper.emitted('addImages');
    expect(images).toHaveLength(1);
    expect((images![0]![0] as File[]).map((file) => file.name)).toEqual(['c.png']);
    // 非图片走存量逻辑：把文件名插到光标处（emit updateDraft），不进待发图片列表
    const inserted = wrapper.emitted('updateDraft');
    expect(inserted).toHaveLength(1);
    expect(String(inserted![0]![0])).toContain('note.txt');
    expect(event.defaultPrevented).toBe(true);
  });

  it('桌面（Tauri）形态拖入图片：不插草稿，只发 imageDropUnsupported 提示', async () => {
    tauriState.value = true;
    const wrapper = mountComposer();
    const textarea = wrapper.find('textarea');

    const event = new Event('drop', { bubbles: true, cancelable: true }) as DragEvent;
    Object.defineProperty(event, 'dataTransfer', {
      value: { files: [], types: ['Files'] },
    });
    textarea.element.dispatchEvent(event);

    // DOM 层在桌面端拿不到文件内容 → 不允许把路径当文字插进草稿
    expect(wrapper.emitted('addImages')).toBeUndefined();
    expect(wrapper.emitted('updateDraft')).toBeUndefined();
    expect(event.defaultPrevented).toBe(true);
  });

  it('发送按钮可用性由 canSend 决定：有图无字也可点', async () => {
    const noImages = mountComposer({ canSend: false });
    expect(noImages.find('.composer-submit').attributes('disabled')).toBeDefined();

    const withImage = mountComposer({ canSend: true });
    expect(withImage.find('.composer-submit').attributes('disabled')).toBeUndefined();
  });

  it('未传 canSend 时回退到「草稿非空」的存量判定', () => {
    expect(mountComposer({ draft: '  ' }).find('.composer-submit').attributes('disabled')).toBeDefined();
    expect(mountComposer({ draft: 'hi' }).find('.composer-submit').attributes('disabled')).toBeUndefined();
  });

  it('待发图片预览条接收 items，并转发 remove / retry', async () => {
    const wrapper = mountComposer({
      canSend: true,
      attachments: [{
        localId: 'local-1',
        file: imageFile(),
        previewUrl: 'blob:local-1',
        status: 'failed',
      }],
    });

    const item = wrapper.find('[data-testid="pending-image-local-1"]');
    expect(item.exists()).toBe(true);

    await item.find('.chat-image-strip__remove').trigger('click');
    expect(wrapper.emitted('removeImage')![0]).toEqual(['local-1']);

    await item.find('.chat-image-strip__retry').trigger('click');
    expect(wrapper.emitted('retryImage')![0]).toEqual(['local-1']);
  });

  it('图片拒绝原因由 imageNotice 透出（不吞掉，用户要知道为什么没进去）', () => {
    const wrapper = mountComposer({ imageNotice: 'a.heic 格式不支持' });
    expect(wrapper.find('.composer-image-notice').text()).toBe('a.heic 格式不支持');
  });

  it('选图按钮是文本按钮（不再是 emoji），文案取 chat.imagePick', () => {
    const wrapper = mountComposer();
    const picker = wrapper.find('.composer-image-picker');
    expect(picker.exists()).toBe(true);
    expect(picker.text()).toBe('选图');
    expect(picker.text()).not.toContain('🖼');
  });

  it('点击预览条缩略图打开灯箱，点关闭后灯箱消失（点击放大）', async () => {
    const wrapper = mountComposer({
      attachments: [
        { localId: 'a', file: new File(['x'], 'a.png', { type: 'image/png' }), previewUrl: 'blob:a', status: 'uploaded' },
        { localId: 'b', file: new File(['y'], 'b.png', { type: 'image/png' }), previewUrl: 'blob:b', status: 'uploaded' },
      ],
    });

    expect(wrapper.find('.chat-image-lightbox').exists()).toBe(false);

    await wrapper.find('[data-testid="pending-image-b"] .chat-image-strip__zoom').trigger('click');
    const lightbox = wrapper.find('.chat-image-lightbox');
    expect(lightbox.exists()).toBe(true);
    // 点的是第 2 张，灯箱应从第 2 张开始（1/2 指示位）
    expect(lightbox.text()).toContain('2 / 2');

    await lightbox.find('.chat-image-lightbox__close').trigger('click');
    expect(wrapper.find('.chat-image-lightbox').exists()).toBe(false);
  });

  it('灯箱切换能力沿用消息流同一组件：多图时可翻到上一张', async () => {
    const wrapper = mountComposer({
      attachments: [
        { localId: 'a', file: new File(['x'], 'a.png', { type: 'image/png' }), previewUrl: 'blob:a', status: 'uploaded' },
        { localId: 'b', file: new File(['y'], 'b.png', { type: 'image/png' }), previewUrl: 'blob:b', status: 'uploaded' },
      ],
    });

    await wrapper.find('[data-testid="pending-image-b"] .chat-image-strip__zoom').trigger('click');
    const lightbox = wrapper.find('.chat-image-lightbox');
    expect(lightbox.text()).toContain('2 / 2');

    await lightbox.find('.chat-image-lightbox__nav.is-prev').trigger('click');
    expect(wrapper.find('.chat-image-lightbox').text()).toContain('1 / 2');
  });
});
