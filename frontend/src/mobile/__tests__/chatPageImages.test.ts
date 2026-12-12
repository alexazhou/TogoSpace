import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { ref } from 'vue';
import MobileChatPage from '../pages/MobileChatPage.vue';
import i18n from '../../i18n';
import { clearRuntimeStore, seedRoomMessages, seedTeamRooms } from '../../realtime/runtimeStore';
import type { MessageInfo, RoomState } from '../../types';

/**
 * 手机端对话页的图片发送链路（#528 T6，设计 §1 / §3.1.2）。
 *
 * 只 mock 外部世界（发消息接口、上传接口、历史装载、团队上下文）：
 * 图片状态机（`useChatImageAttachments`）与组件全是真的，所以断言证明的是——
 * 选图 → 点发送 → **先上传再发消息**，且 `resource_ids` 真的进了请求；
 * 上传失败时草稿与已选图片都还在（再按一次就是重试）。
 */
const TEAM_ID = 1;
const ROOM_ID = 5;

const postRoomMessageMock = vi.fn();
const uploadResourceMock = vi.fn();
const loadRoomMessagesStateMock = vi.fn();
const loadOlderRoomMessagesStateMock = vi.fn();

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  postRoomMessage: (...args: unknown[]) => postRoomMessageMock(...args),
}));

vi.mock('../../api/resources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/resources')>()),
  uploadResource: (...args: unknown[]) => uploadResourceMock(...args),
}));

vi.mock('../../realtime/runtimeActions', () => ({
  loadRoomMessagesState: (...args: unknown[]) => loadRoomMessagesStateMock(...args),
  loadOlderRoomMessagesState: (...args: unknown[]) => loadOlderRoomMessagesStateMock(...args),
}));

const teamIdRef = ref<number | null>(TEAM_ID);
vi.mock('../composables/useMobileRuntime', () => ({
  useMobileRuntime: () => ({
    teamId: teamIdRef,
    ready: ref(true),
    error: ref(null),
    bootstrap: vi.fn(),
    switchTeam: vi.fn(),
    teardown: vi.fn(),
  }),
}));

const stubs = {
  MarkdownContent: { props: ['content'], template: '<div class="md">{{ content }}</div>' },
};

function message(overrides: Partial<MessageInfo> = {}): MessageInfo {
  return {
    db_id: 1,
    sender_id: 3,
    sender_display_name: '小马哥',
    content: '历史消息',
    time: '2026-12-12 10:00:00',
    seq: 1,
    insert_immediately: false,
    ...overrides,
  };
}

function room(): RoomState {
  return {
    room_id: ROOM_ID,
    room_name: '研发群',
    i18n: {},
    room_type: 'group',
    state: 'idle',
    need_scheduling: false,
    agents: [3],
    current_turn_agent_id: null,
    preview: '',
    unread: 0,
  };
}

async function mountPage() {
  const wrapper = mount(MobileChatPage, {
    props: { roomId: ROOM_ID },
    global: { plugins: [i18n], stubs },
  });
  await flushPromises();
  return wrapper;
}

/** 通过真实的 file input 选图（走 composer 的 `addImages` → 页面的 `addFiles`）。 */
async function pickImages(wrapper: Awaited<ReturnType<typeof mountPage>>, files: File[]) {
  const input = wrapper.find('.mx-composer__image-input');
  Object.defineProperty(input.element, 'files', { value: files, configurable: true });
  await input.trigger('change');
  await flushPromises();
}

function imageFile(name = 'shot.png', type = 'image/png'): File {
  return new File([new Uint8Array([1, 2, 3])], name, { type });
}

beforeEach(() => {
  clearRuntimeStore();
  postRoomMessageMock.mockReset().mockResolvedValue(undefined);
  uploadResourceMock.mockReset();
  loadRoomMessagesStateMock.mockReset();
  loadOlderRoomMessagesStateMock.mockReset();
  teamIdRef.value = TEAM_ID;
  document.body.innerHTML = '';
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:preview');
  globalThis.URL.revokeObjectURL = vi.fn();

  seedTeamRooms(TEAM_ID, [room()]);
  loadRoomMessagesStateMock.mockImplementation(async (_teamId: number, roomId: number) => {
    const messages = [message()];
    seedRoomMessages(roomId, messages, { hasMoreHistory: false });
    return messages;
  });
});

describe('mobile/pages/MobileChatPage 图片发送（#528）', () => {
  it('选图后预览条出现、发送按钮可用（有图无字也能发）', async () => {
    const wrapper = await mountPage();
    await pickImages(wrapper, [imageFile()]);

    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(1);
    expect(wrapper.find('.mx-composer__send').attributes('disabled')).toBeUndefined();
  });

  it('纯图片发送：先上传到 /.system/chat/，再把 resource_ids 带进发消息请求', async () => {
    uploadResourceMock.mockResolvedValue({ id: 42, resource_path: '/.system/chat/20261212/shot.png' });
    const wrapper = await mountPage();
    await pickImages(wrapper, [imageFile()]);

    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(uploadResourceMock).toHaveBeenCalledTimes(1);
    const [, payload] = uploadResourceMock.mock.calls[0] as [number, { file: File; resourcePath?: string }];
    expect(payload.resourcePath).toMatch(/^\/\.system\/chat\/\d{8}\/$/);
    expect(postRoomMessageMock).toHaveBeenCalledWith(ROOM_ID, '', false, [42]);
    // 成功后清空草稿与预览（预览 URL 被释放）
    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(0);
    expect(globalThis.URL.revokeObjectURL).toHaveBeenCalled();
  });

  it('图文混排：文字 + 多图作为同一条消息发送', async () => {
    uploadResourceMock
      .mockResolvedValueOnce({ id: 11 })
      .mockResolvedValueOnce({ id: 12 });
    const wrapper = await mountPage();
    await pickImages(wrapper, [imageFile('a.png'), imageFile('b.jpg', 'image/jpeg')]);

    const textarea = wrapper.find('textarea');
    await textarea.setValue('两张图');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(postRoomMessageMock).toHaveBeenCalledWith(ROOM_ID, '两张图', false, [11, 12]);
    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(0);
  });

  it('上传失败：不发消息、草稿与已选图片都保留（再按一次即重试）', async () => {
    uploadResourceMock.mockRejectedValue(new Error('500'));
    const wrapper = await mountPage();
    await pickImages(wrapper, [imageFile()]);
    await wrapper.find('textarea').setValue('配一张');

    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(postRoomMessageMock).not.toHaveBeenCalled();
    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(1);
    expect((wrapper.find('textarea').element as HTMLTextAreaElement).value).toBe('配一张');
    expect(wrapper.find('.mx-composer__error').text()).toBe('上传失败');

    // 重试：只补传失败项 → 这次成功就发出去了
    uploadResourceMock.mockResolvedValue({ id: 7 });
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();
    expect(uploadResourceMock).toHaveBeenCalledTimes(2);
    expect(postRoomMessageMock).toHaveBeenCalledWith(ROOM_ID, '配一张', false, [7]);
  });

  it('发消息失败：草稿与图片都不清空，且不会重复上传已成功的图', async () => {
    uploadResourceMock.mockResolvedValue({ id: 42 });
    postRoomMessageMock.mockRejectedValueOnce(new Error('network'));
    const wrapper = await mountPage();
    await pickImages(wrapper, [imageFile()]);

    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(1);
    expect(uploadResourceMock).toHaveBeenCalledTimes(1);

    // 再点一次：已上传的项有缓存，只重发消息
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();
    expect(uploadResourceMock).toHaveBeenCalledTimes(1);
    expect(postRoomMessageMock).toHaveBeenCalledTimes(2);
    expect(postRoomMessageMock).toHaveBeenLastCalledWith(ROOM_ID, '', false, [42]);
  });

  it('非图片文件被拦下并给出提示，不会进入待发列表', async () => {
    const wrapper = await mountPage();
    await pickImages(wrapper, [new File(['x'], 'doc.pdf', { type: 'application/pdf' })]);

    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(0);
    expect(wrapper.find('.mx-composer__image-notice').text()).toContain('不支持的图片格式');
  });

  it('纯文字消息仍按老口径发送（resource_ids 为空数组）', async () => {
    const wrapper = await mountPage();
    await wrapper.find('textarea').setValue('只有文字');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(uploadResourceMock).not.toHaveBeenCalled();
    expect(postRoomMessageMock).toHaveBeenCalledWith(ROOM_ID, '只有文字', false, []);
  });

});
