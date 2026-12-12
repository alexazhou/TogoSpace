import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * #527：消息流图片网格与灯箱。
 *
 * 这两个组件拆开的理由是职责不同：网格负责「按资源 ID 拉内容 + 失败占位」，
 * 灯箱只负责交互（不自己拉内容）。测试也按这个边界断：
 * - 网格：加载中 / 就绪 / 失败重试 / 点击把**已就绪**的图交给灯箱；
 * - 灯箱：Esc、遮罩、`←/→` 首尾不循环、下载文件名回退。
 *
 * 内容拉取用 `vi.mock` 替掉 `api/resources`（`fetchResourceContent` 内部是 `requestBlob`），
 * 因此断言的是我们自己的接线，不发真实请求。
 */
const { fetchResourceContentMock } = vi.hoisted(() => ({
  fetchResourceContentMock: vi.fn(),
}));

vi.mock('../../../api/resources', () => ({
  fetchResourceContent: fetchResourceContentMock,
  uploadResource: vi.fn(),
}));

import ChatImageGrid from '../ChatImageGrid.vue';
import ImageLightbox from '../ImageLightbox.vue';

const i18nMessages = {
  chat: {
    imageLoading: '加载中',
    imageLoadFailed: '加载失败',
    imageRetry: '重试',
    imageAlt: '图片',
    imagePreview: '图片预览',
    imageClose: '关闭',
    imageDownload: '下载',
    imagePrev: '上一张',
    imageNext: '下一张',
  },
};

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh',
    missingWarn: false,
    fallbackWarn: false,
    messages: { zh: i18nMessages },
  });
}

let createdUrls: string[] = [];
let revokedUrls: string[] = [];

beforeEach(() => {
  createdUrls = [];
  revokedUrls = [];
  fetchResourceContentMock.mockReset();
  let seq = 0;
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    seq += 1;
    const url = `blob:image-${seq}`;
    createdUrls.push(url);
    return url;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
    revokedUrls.push(url);
  });
  fetchResourceContentMock.mockImplementation(async () => ({ blob: new Blob(['x']) }));
});

afterEach(() => {
  vi.restoreAllMocks();
});

function mountGrid(attachments: Array<{ resource_id: number; filename: string; mime_type: string }>, teamId: number | null = 1) {
  return mount(ChatImageGrid, {
    props: { attachments, teamId },
    global: { plugins: [makeI18n()] },
  });
}

const twoImages = [
  { resource_id: 11, filename: 'a.png', mime_type: 'image/png' },
  { resource_id: 12, filename: 'b.png', mime_type: 'image/png' },
];

describe('ChatImageGrid', () => {
  it('先渲染「加载中」，内容到达后换成 <img> 且 src 是 blob: 地址', async () => {
    const wrapper = mountGrid(twoImages);
    expect(wrapper.findAll('.chat-image-grid__cell')).toHaveLength(2);
    expect(wrapper.findAll('.chat-image-grid__placeholder.is-loading')).toHaveLength(2);

    await flushPromises();

    const images = wrapper.findAll('.chat-image-grid__image');
    expect(images).toHaveLength(2);
    expect(images[0]!.attributes('src')).toMatch(/^blob:/);
    expect(images[0]!.attributes('alt')).toBe('a.png');
    expect(fetchResourceContentMock).toHaveBeenCalledTimes(2);
    expect(fetchResourceContentMock.mock.calls[0]![1]).toBe(11);
  });

  it('teamId 为 null 时不发内容请求（团队未就绪）', async () => {
    const wrapper = mountGrid(twoImages, null);
    await flushPromises();

    expect(fetchResourceContentMock).not.toHaveBeenCalled();
    expect(wrapper.findAll('.chat-image-grid__placeholder.is-loading')).toHaveLength(2);
  });

  it('单图与多图走不同布局 class（单图 contain、多图 2 列）', async () => {
    const single = mountGrid([twoImages[0]!]);
    expect(single.classes()).toContain('is-single');

    const multi = mountGrid(twoImages);
    expect(multi.classes()).not.toContain('is-single');
  });

  it('加载失败显示占位与提示，点击占位触发重试并恢复', async () => {
    fetchResourceContentMock.mockRejectedValueOnce(new Error('boom'));
    const wrapper = mountGrid([twoImages[0]!]);
    await flushPromises();

    const placeholder = wrapper.find('.chat-image-grid__placeholder');
    expect(placeholder.exists()).toBe(true);
    expect(placeholder.text()).toContain('加载失败');
    expect(wrapper.find('.chat-image-grid__image').exists()).toBe(false);

    await placeholder.trigger('click');
    await flushPromises();

    expect(fetchResourceContentMock).toHaveBeenCalledTimes(2);
    expect(wrapper.find('.chat-image-grid__image').exists()).toBe(true);
  });

  it('点击图片把「已就绪」的图交给父组件，下标按就绪集合重算', async () => {
    // 第一张失败、第二张成功：点第二张时父组件收到的 images 只有 1 项且 index=0，
    // 否则灯箱会拿到一张永远转圈的图（这正是我们不把未就绪图交给灯箱的原因）。
    fetchResourceContentMock.mockRejectedValueOnce(new Error('boom'));
    const wrapper = mountGrid(twoImages);
    await flushPromises();

    const readyImage = wrapper.find('.chat-image-grid__image');
    expect(readyImage.exists()).toBe(true);
    await readyImage.trigger('click');

    const events = wrapper.emitted('open');
    expect(events).toHaveLength(1);
    const [index, images] = events![0] as [number, Array<{ url: string; filename: string }>];
    expect(index).toBe(0);
    expect(images).toHaveLength(1);
    expect(images[0]!.filename).toBe('b.png');
  });

  it('卸载时释放对象 URL（避免每次开关对话漏内存）', async () => {
    const wrapper = mountGrid(twoImages);
    await flushPromises();
    expect(createdUrls).toHaveLength(2);

    wrapper.unmount();

    expect(revokedUrls.sort()).toEqual(createdUrls.sort());
  });
});

function mountLightbox(images: Array<{ url: string; filename: string }>, startIndex = 0) {
  return mount(ImageLightbox, {
    props: { images, startIndex },
    global: { plugins: [makeI18n()] },
    attachTo: document.body,
  });
}

const gallery = [
  { url: 'blob:a', filename: 'a.png' },
  { url: 'blob:b', filename: 'b.png' },
  { url: 'blob:c', filename: 'c.png' },
];

describe('ImageLightbox', () => {
  it('Esc 关闭', async () => {
    const wrapper = mountLightbox(gallery);
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();
    expect(wrapper.emitted('close')).toHaveLength(1);
    wrapper.unmount();
  });

  it('点遮罩关闭，点图片本身不关闭（避免误触）', async () => {
    const wrapper = mountLightbox(gallery);
    await wrapper.find('.chat-image-lightbox__image').trigger('click');
    expect(wrapper.emitted('close')).toBeUndefined();

    await wrapper.find('[data-testid="chat-image-lightbox"]').trigger('click');
    expect(wrapper.emitted('close')).toHaveLength(1);
    wrapper.unmount();
  });

  it('→ / ← 切换且首尾不循环（边界按钮禁用）', async () => {
    const wrapper = mountLightbox(gallery);
    expect(wrapper.find('.chat-image-lightbox__counter').text()).toBe('1 / 3');
    expect(wrapper.find('.chat-image-lightbox__nav.is-prev').attributes('disabled')).toBeDefined();

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight' }));
    await flushPromises();
    expect(wrapper.find('.chat-image-lightbox__counter').text()).toBe('2 / 3');

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft' }));
    await flushPromises();
    expect(wrapper.find('.chat-image-lightbox__counter').text()).toBe('1 / 3');

    // 到左边界继续按 ← 不越界
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft' }));
    await flushPromises();
    expect(wrapper.find('.chat-image-lightbox__counter').text()).toBe('1 / 3');
    wrapper.unmount();
  });

  it('startIndex 决定起始位置，末张时「下一张」禁用', async () => {
    const wrapper = mountLightbox(gallery, 2);
    expect(wrapper.find('.chat-image-lightbox__counter').text()).toBe('3 / 3');
    expect(wrapper.find('.chat-image-lightbox__nav.is-next').attributes('disabled')).toBeDefined();
    wrapper.unmount();
  });

  it('单图不渲染左右切换按钮', () => {
    const wrapper = mountLightbox([gallery[0]!]);
    expect(wrapper.find('.chat-image-lightbox__nav').exists()).toBe(false);
    wrapper.unmount();
  });

  it('下载用 blob: 地址 + 附件文件名；文件名缺失回退 image', async () => {
    const clicks: Array<{ href: string; download: string }> = [];
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function mockClick(this: HTMLAnchorElement) {
      clicks.push({ href: this.href, download: this.download });
    });

    const wrapper = mountLightbox([{ url: 'blob:a', filename: '' }]);
    const downloadButton = wrapper.findAll('.chat-image-lightbox__action')[0]!;
    await downloadButton.trigger('click');

    expect(clicks).toHaveLength(1);
    expect(clicks[0]!.href).toContain('blob:a');
    expect(clicks[0]!.download).toBe('image');
    wrapper.unmount();
  });

  it('卸载后移除 window 键盘监听（不留悬挂 handler）', async () => {
    const wrapper = mountLightbox(gallery);
    wrapper.unmount();

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();

    expect(wrapper.emitted('close')).toBeUndefined();
  });
});
