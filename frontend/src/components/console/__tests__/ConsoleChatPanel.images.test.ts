import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';

/**
 * #527：房间对话「发图片」的端到端接线（PC）。
 *
 * 这是整条链路唯一真正算数的判据：**先上传拿到 resource_id，再把 resource_ids
 * 一起提交给 send 接口**。分开测各层都绿也可能拼不上（比如上传了却没带 ids、
 * 或失败后仍把消息发出去），所以这里直接断言调用参数。
 *
 * 断言的契约（设计 §2.1）：
 * - 上传落点在 `/.system/chat/<yyyyMMdd>/`；
 * - 发送用 `POST /rooms/{id}/messages/send.json` 背后的 `postRoomMessage(roomId, content, false, ids)`；
 * - 纯图片消息 `content` 允许为空字符串；
 * - 上传失败**不发消息**，草稿与图片都留着（只在发送成功后才清空）。
 */
const { postRoomMessageMock, uploadResourceMock } = vi.hoisted(() => ({
  postRoomMessageMock: vi.fn(),
  uploadResourceMock: vi.fn(),
}));

vi.mock('../../../api', () => ({
  postRoomMessage: postRoomMessageMock,
  escalateMessageToImmediate: vi.fn(),
}));

vi.mock('../../../api/resources', () => ({
  uploadResource: uploadResourceMock,
}));

import ConsoleChatPanel from '../ConsoleChatPanel.vue';
import i18n from '../../../i18n';
import { clearRuntimeStore } from '../../../realtime/runtimeStore';
import type { RoomState } from '../../../types';

function createRoom(overrides: Partial<RoomState> = {}): RoomState {
  return {
    room_id: 9,
    room_name: 'Team大群',
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    agents: [-1, 101],
    tags: [],
    biz_id: null,
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
    ...overrides,
  } as RoomState;
}

function mountPanel(overrides: Partial<RoomState> = {}) {
  return mount(ConsoleChatPanel, {
    props: {
      currentRoom: createRoom(overrides),
      agents: [],
      deptTree: null,
      roleTemplates: [],
      messages: [],
      hasMoreHistory: false,
      loadingOlderMessages: false,
      errorMessage: '',
      reloadingMessages: false,
      teamEnabled: true,
      teamId: 3,
    },
    global: { plugins: [i18n] },
  });
}

function imageFile(name = 'shot.png'): File {
  return new File(['x'], name, { type: 'image/png' });
}

async function attachImage(wrapper: ReturnType<typeof mountPanel>, file = imageFile()) {
  const input = wrapper.find('input.composer-image-input');
  Object.defineProperty(input.element, 'files', { value: [file], configurable: true });
  await input.trigger('change');
  await flushPromises();
}

beforeEach(() => {
  clearRuntimeStore();
  postRoomMessageMock.mockReset();
  uploadResourceMock.mockReset();
  postRoomMessageMock.mockResolvedValue({});
  uploadResourceMock.mockResolvedValue({ id: 501 });
});

describe('ConsoleChatPanel 图片发送', () => {
  it('先上传再发送：resource_ids 一并提交，成功后清空草稿与待发图片', async () => {
    const wrapper = mountPanel();
    await attachImage(wrapper);
    await wrapper.find('textarea').setValue('看这张图');
    await flushPromises();

    await wrapper.find('.composer-submit').trigger('submit');
    await flushPromises();

    expect(uploadResourceMock).toHaveBeenCalledTimes(1);
    const [teamIdArg, payload] = uploadResourceMock.mock.calls[0]!;
    expect(teamIdArg).toBe(3);
    expect(payload.resourcePath).toMatch(/^\/\.system\/chat\/\d{8}\/$/);

    expect(postRoomMessageMock).toHaveBeenCalledTimes(1);
    expect(postRoomMessageMock.mock.calls[0]).toEqual([9, '看这张图', false, [501]]);

    // 发送成功后：草稿清空、待发图片清空
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('');
    expect(wrapper.find('.chat-image-strip').exists()).toBe(false);
  });

  it('纯图片消息（content 为空）也能发送', async () => {
    const wrapper = mountPanel();
    await attachImage(wrapper);

    await wrapper.find('.composer-submit').trigger('submit');
    await flushPromises();

    expect(postRoomMessageMock).toHaveBeenCalledTimes(1);
    expect(postRoomMessageMock.mock.calls[0]).toEqual([9, '', false, [501]]);
  });

  it('上传失败：不发消息，草稿与图片都保留，并提示失败', async () => {
    uploadResourceMock.mockRejectedValueOnce(new Error('boom'));
    const wrapper = mountPanel();
    await attachImage(wrapper);
    await wrapper.find('textarea').setValue('这条别丢');

    await wrapper.find('.composer-submit').trigger('submit');
    await flushPromises();

    expect(postRoomMessageMock).not.toHaveBeenCalled();
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('这条别丢');
    expect(wrapper.find('[data-testid^="pending-image-"]').exists()).toBe(true);
    const errorEvents = wrapper.emitted('updateError') ?? [];
    const lastError = errorEvents[errorEvents.length - 1]!;
    expect(String(lastError[0]).length).toBeGreaterThan(0);
  });

  it('没有图片时保持存量行为：不带 resource_ids 语义（传空数组）', async () => {
    const wrapper = mountPanel();
    await wrapper.find('textarea').setValue('纯文本');
    await wrapper.find('.composer-submit').trigger('submit');
    await flushPromises();

    expect(uploadResourceMock).not.toHaveBeenCalled();
    expect(postRoomMessageMock.mock.calls[0]).toEqual([9, '纯文本', false, []]);
  });

  it('不上传也发不出去：非图片文件被拦在待发列表外，只有空白草稿时按钮不可点', async () => {
    const wrapper = mountPanel();
    await attachImage(wrapper, new File(['x'], 'note.txt', { type: 'text/plain' }));

    expect(uploadResourceMock).not.toHaveBeenCalled();
    expect(wrapper.find('[data-testid^="pending-image-"]').exists()).toBe(false);
    // 被拒原因要露出来，用户才知道为什么没进去
    expect(wrapper.find('.composer-image-notice').exists()).toBe(true);
    expect(wrapper.find('.composer-submit').attributes('disabled')).toBeDefined();
  });
});
