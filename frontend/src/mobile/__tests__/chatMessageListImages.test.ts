import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import MobileMessageList from '../components/chat/MobileMessageList.vue';
import i18n from '../../i18n';
import type { MessageAttachment, MessageInfo } from '../../types';

/**
 * 手机端消息流的图片渲染与全屏预览（#528 T6，设计 §3.3）。
 *
 * 这里不 mock `ChatImageGrid` / `useResourceImageUrl` —— 只 mock「拿内容」的那一个外部调用
 * （`fetchResourceContent`），所以断言证明的是「消息流的 attachments 真的接到了图片网格上」：
 * - 历史与实时两条路径都只是 `MessageInfo.attachments`（归一化在 #527 已钉死），本组件不看来源；
 * - 资源被物理删除（404）⇒ 占位、不崩溃、不影响同条消息的文字与其它消息；
 * - 点缩略图 ⇒ 打开全屏预览层（`MobileImagePreview`）。
 */
const fetchContentMock = vi.fn();

vi.mock('../../api/resources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/resources')>()),
  fetchResourceContent: (...args: unknown[]) => fetchContentMock(...args),
}));

const stubs = {
  MarkdownContent: { props: ['content'], template: '<div class="md">{{ content }}</div>' },
};

function attachment(resourceId: number, filename = `img-${resourceId}.png`): MessageAttachment {
  return { resource_id: resourceId, filename, mime_type: 'image/png' };
}

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 7,
    sender_display_name: '阿张',
    content: '看图',
    time: '2026-12-12 10:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

function mountList(messages: MessageInfo[], teamId: number | null = 1) {
  return mount(MobileMessageList, {
    props: { messages, teamId },
    global: { plugins: [i18n], stubs },
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
  // happy-dom 没有实现 ObjectURL，图片网格要靠它把 Blob 变成 <img src>
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:mock-url');
  globalThis.URL.revokeObjectURL = vi.fn();
  fetchContentMock.mockResolvedValue({ blob: new Blob([new Uint8Array([1])], { type: 'image/png' }) });
});

describe('MobileMessageList 图片（#528）', () => {
  it('带 attachments 的消息渲染缩略图网格；无附件的消息不渲染', async () => {
    const wrapper = mountList([
      message({ db_id: 1, attachments: [attachment(42)] }),
      message({ db_id: 2, content: '纯文本' }),
    ]);
    await flushPromises();

    const grids = wrapper.findAll('.chat-image-grid');
    expect(grids).toHaveLength(1);
    expect(wrapper.findAll('.chat-image-grid__image')).toHaveLength(1);
    expect(fetchContentMock).toHaveBeenCalledWith(1, 42);
  });

  it('纯图片消息（正文为空）不渲染空正文，但仍出图', async () => {
    const wrapper = mountList([message({ content: '', attachments: [attachment(42)] })]);
    await flushPromises();

    expect(wrapper.findAll('.chat-image-grid__image')).toHaveLength(1);
    expect(wrapper.find('.md').exists()).toBe(false);
  });

  it('多图：同一消息的 3 张图都在（网格），点击其中一张打开预览层并可滑动', async () => {
    const wrapper = mountList([
      message({ attachments: [attachment(1), attachment(2), attachment(3)] }),
    ]);
    await flushPromises();

    const cells = wrapper.findAll('.chat-image-grid__image');
    expect(cells).toHaveLength(3);

    await cells[0].trigger('click');
    const preview = wrapper.find('[data-testid="mobile-image-preview"]');
    expect(preview.exists()).toBe(true);
    expect(preview.find('.mx-image-preview__counter').text()).toBe('1 / 3');

    // 左滑切到第 2 张 —— 预览层的多图切换用的是「已就绪图片」数组
    await preview.trigger('touchstart', { touches: [{ clientX: 300, clientY: 400 }] });
    await preview.trigger('touchend', { touches: [], changedTouches: [{ clientX: 220, clientY: 402 }] });
    expect(wrapper.find('.mx-image-preview__counter').text()).toBe('2 / 3');
  });

  it('资源被物理删除：显示占位且不崩溃，同条文字与其它消息照常', async () => {
    fetchContentMock.mockRejectedValue(new Error('404'));
    const wrapper = mountList([
      message({ db_id: 1, content: '这张图没了', attachments: [attachment(99)] }),
      message({ db_id: 2, content: '另一条消息' }),
    ]);
    await flushPromises();

    expect(wrapper.findAll('.chat-image-grid__placeholder')).toHaveLength(1);
    expect(wrapper.find('.chat-image-grid__image').exists()).toBe(false);
    const texts = wrapper.findAll('.md').map((node) => node.text());
    expect(texts).toEqual(['这张图没了', '另一条消息']);
  });

  it('teamId 为 null 时不发起内容请求，只显示加载占位', async () => {
    const wrapper = mountList([message({ attachments: [attachment(42)] })], null);
    await flushPromises();
    expect(fetchContentMock).not.toHaveBeenCalled();
    expect(wrapper.find('.chat-image-grid__placeholder.is-loading').exists()).toBe(true);
  });

  it('图片网格在气泡内、正文之上（同一个 mx-msg__bubble 容器）', async () => {
    const wrapper = mountList([message({ attachments: [attachment(42)] })]);
    await flushPromises();
    const bubble = wrapper.find('.mx-msg__bubble');
    expect(bubble.find('.chat-image-grid').exists()).toBe(true);
    expect(bubble.find('.md').exists()).toBe(true);
  });
});
