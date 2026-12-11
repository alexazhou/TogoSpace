import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { ref } from 'vue';
import MobileAgentActivityPanel from '../components/agent/MobileAgentActivityPanel.vue';
import i18n from '../../i18n';
import type { AgentActivity } from '../../types';

/**
 * 手机端 Agent 督导面板的图片发送（#528 T6）。
 *
 * 设计 §3.2 要求「房间对话页与 Agent 督导页都能发图」——两处共用同一个
 * `MobileChatComposer`，但**发消息的那一层不同**（`postRoomMessage` vs `superviseAgent`），
 * 所以这里单独钉住督导这一侧的请求形状：`(agentId, text, insert_immediately, resource_ids)`。
 */
const AGENT_ID = 7;

const getAgentActivitiesPageMock = vi.fn();
const superviseAgentMock = vi.fn();
const uploadResourceMock = vi.fn();
const realtimeActivitiesRef = ref<AgentActivity[]>([]);

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  getAgentActivitiesPage: (...args: unknown[]) => getAgentActivitiesPageMock(...args),
  superviseAgent: (...args: unknown[]) => superviseAgentMock(...args),
}));

vi.mock('../../api/resources', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api/resources')>()),
  uploadResource: (...args: unknown[]) => uploadResourceMock(...args),
}));

vi.mock('../../realtime/selectors', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../realtime/selectors')>()),
  useAgentActivities: () => realtimeActivitiesRef,
}));

async function mountPanel() {
  const wrapper = mount(MobileAgentActivityPanel, {
    props: { agentId: AGENT_ID, teamId: 1 },
    global: { plugins: [i18n] },
  });
  await flushPromises();
  return wrapper;
}

async function pickImages(wrapper: Awaited<ReturnType<typeof mountPanel>>, files: File[]) {
  const input = wrapper.find('.mx-composer__image-input');
  Object.defineProperty(input.element, 'files', { value: files, configurable: true });
  await input.trigger('change');
  await flushPromises();
}

function imageFile(name = 'shot.png', type = 'image/png'): File {
  return new File([new Uint8Array([1, 2, 3])], name, { type });
}

beforeEach(() => {
  vi.clearAllMocks();
  realtimeActivitiesRef.value = [];
  document.body.innerHTML = '';
  globalThis.URL.createObjectURL = vi.fn(() => 'blob:preview');
  globalThis.URL.revokeObjectURL = vi.fn();
  getAgentActivitiesPageMock.mockResolvedValue({ activities: [], hasMore: false });
  superviseAgentMock.mockResolvedValue({ room_id: 88 });
  uploadResourceMock.mockResolvedValue({ id: 42 });
});

describe('mobile/components/agent/MobileAgentActivityPanel 图片（#528）', () => {
  it('输入条也有图片按钮（督导页与对话页共用同一 composer）', async () => {
    const wrapper = await mountPanel();
    expect(wrapper.find('.mx-composer__image').exists()).toBe(true);
    expect(wrapper.find('.mx-composer__image-input').attributes('accept')).toBe('image/*');
  });

  it('纯图片督导：先上传，再把 resource_ids 带进 supervise 请求', async () => {
    const wrapper = await mountPanel();
    await pickImages(wrapper, [imageFile()]);

    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(uploadResourceMock).toHaveBeenCalledTimes(1);
    expect(superviseAgentMock).toHaveBeenCalledWith(AGENT_ID, '', true, [42]);
    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(0);
  });

  it('文字 + 图：同一条指令里带 resource_ids', async () => {
    const wrapper = await mountPanel();
    await pickImages(wrapper, [imageFile(), imageFile('b.png')]);
    uploadResourceMock
      .mockResolvedValueOnce({ id: 5 })
      .mockResolvedValueOnce({ id: 6 });

    await wrapper.find('textarea').setValue('按这张图改');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(superviseAgentMock).toHaveBeenCalledWith(AGENT_ID, '按这张图改', true, [5, 6]);
  });

  it('上传失败：不发督导请求，草稿与图片保留，可重试', async () => {
    uploadResourceMock.mockRejectedValue(new Error('500'));
    const wrapper = await mountPanel();
    await pickImages(wrapper, [imageFile()]);
    await wrapper.find('textarea').setValue('看图');

    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(superviseAgentMock).not.toHaveBeenCalled();
    expect(wrapper.findAll('.chat-image-strip__item')).toHaveLength(1);
    expect(wrapper.find('.mx-composer__error').text()).toBe('上传失败');

    uploadResourceMock.mockResolvedValue({ id: 9 });
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();
    expect(superviseAgentMock).toHaveBeenCalledWith(AGENT_ID, '看图', true, [9]);
  });

  it('纯文字督导保持老口径（第 3 参 insert_immediately=true，resource_ids 为空数组）', async () => {
    const wrapper = await mountPanel();
    await wrapper.find('textarea').setValue('先跑一遍单测');
    await wrapper.find('.mx-composer__send').trigger('click');
    await flushPromises();

    expect(uploadResourceMock).not.toHaveBeenCalled();
    expect(superviseAgentMock).toHaveBeenCalledWith(AGENT_ID, '先跑一遍单测', true, []);
  });
});
