import { flushPromises, mount } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * #527：消息流里的图片（PC）。
 *
 * 设计 §4.2 的两条硬要求落在这里：
 * - 气泡内渲染缩略图，点击打开灯箱（灯箱只收已就绪的图，见 `ChatImageGrid.test.ts`）；
 * - **资源被物理删除 / 加载失败时渲染占位，不崩溃、不阻断同条消息的文字与其它消息**。
 *   后者最容易「修好了但顺带把整条消息搞没」，所以直接对整条消息流断。
 */
const { fetchResourceContentMock } = vi.hoisted(() => ({
  fetchResourceContentMock: vi.fn(),
}));

vi.mock('../../../api/resources', () => ({
  fetchResourceContent: fetchResourceContentMock,
  uploadResource: vi.fn(),
}));

import MessageStream from '../MessageStream.vue';
import i18n from '../../../i18n';
import type { MessageInfo, RoomMemberProfile } from '../../../types';

const memberProfiles: RoomMemberProfile[] = [{
  id: 7,
  name: 'alice',
  i18n: {},
  employee_number: 1,
  role_template_name: 'Engineer',
  is_leader: false,
}];

function createMessage(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 7,
    sender_display_name: 'Alice',
    content: '',
    time: '2026-12-12T02:00:00Z',
    seq: 1,
    insert_immediately: false,
    attachments: [],
    ...overrides,
  };
}

function mountStream(messages: MessageInfo[], teamId: number | null = 3) {
  return mount(MessageStream, {
    props: { messages, memberProfiles, teamId },
    global: { plugins: [i18n] },
  });
}

let seq = 0;

beforeEach(() => {
  seq = 0;
  fetchResourceContentMock.mockReset();
  fetchResourceContentMock.mockImplementation(async () => ({ blob: new Blob(['x']) }));
  vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    seq += 1;
    return `blob:msg-${seq}`;
  });
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
});

describe('MessageStream 图片渲染', () => {
  it('带附件的气泡渲染缩略图网格', async () => {
    const wrapper = mountStream([
      createMessage({ attachments: [{ resource_id: 21, filename: 'a.png', mime_type: 'image/png' }] }),
    ]);
    await flushPromises();

    expect(wrapper.find('.chat-image-grid').exists()).toBe(true);
    expect(wrapper.find('.chat-image-grid__image').attributes('src')).toBe('blob:msg-1');
  });

  it('点缩略图打开灯箱', async () => {
    const wrapper = mountStream([
      createMessage({ attachments: [{ resource_id: 21, filename: 'a.png', mime_type: 'image/png' }] }),
    ]);
    await flushPromises();

    await wrapper.find('.chat-image-grid__image').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-testid="chat-image-lightbox"]').exists()).toBe(true);
  });

  it('资源已被删除：渲染占位，同条消息的文字与其它消息都不受影响', async () => {
    fetchResourceContentMock.mockRejectedValueOnce(new Error('404 gone'));
    const wrapper = mountStream([
      createMessage({
        db_id: 1,
        seq: 1,
        content: '这条的图没了',
        attachments: [{ resource_id: 999, filename: 'deleted.png', mime_type: 'image/png' }],
      }),
      createMessage({ db_id: 2, seq: 2, content: '第二条消息照常显示' }),
    ]);
    await flushPromises();

    // 占位而不是 <img>
    expect(wrapper.find('.chat-image-grid__placeholder').exists()).toBe(true);
    expect(wrapper.find('.chat-image-grid__image').exists()).toBe(false);
    // 同条消息的文字仍在
    expect(wrapper.text()).toContain('这条的图没了');
    // 其它消息照常渲染（没有被异常连坐）
    expect(wrapper.text()).toContain('第二条消息照常显示');
    expect(wrapper.findAll('.bubble').length).toBeGreaterThanOrEqual(2);
  });

  it('纯图片消息：气泡正文为空（不撑出空行），网格在气泡内', async () => {
    const wrapper = mountStream([
      createMessage({ content: '', attachments: [{ resource_id: 21, filename: 'a.png', mime_type: 'image/png' }] }),
    ]);
    await flushPromises();

    const bubble = wrapper.find('.bubble');
    expect(bubble.find('.chat-image-grid').exists()).toBe(true);
    // 正文区（MarkdownContent 的根）没有文本内容：纯图不会撑出空段落
    expect(bubble.find('.markdown-content').text().trim()).toBe('');
  });

  it('teamId 缺失时不请求内容，但消息与占位照常渲染（不阻塞阅读）', async () => {
    const wrapper = mountStream([
      createMessage({ content: '图等一下', attachments: [{ resource_id: 21, filename: 'a.png', mime_type: 'image/png' }] }),
    ], null);
    await flushPromises();

    expect(fetchResourceContentMock).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('图等一下');
    expect(wrapper.find('.chat-image-grid__placeholder').exists()).toBe(true);
  });
});
