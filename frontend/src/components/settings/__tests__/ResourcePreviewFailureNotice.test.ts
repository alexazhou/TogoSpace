import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import i18n from '../../../i18n';
import ResourcePreviewModal from '../ResourcePreviewModal.vue';
import type { ResourceItem } from '../../../api/resources';
import { fetchResourceContent } from '../../../api/resources';
import { clearGlobalRequestError, globalRequestErrors } from '../../../appUiState';

/**
 * #448 守护：资源预览/下载失败必须**弹出来**，而不是只有内容区一行静态红字。
 *
 * 判据按信息点列（不数条数）：
 *  ① 三条失败出口（内容请求失败 / `<img>` 渲染失败 / 下载失败）都产生一条用户可见提示；
 *  ② 提示能说明「是什么失败了」：场景化标题 + 具体资源路径 + 具体原因；
 *  ③ 同一次失败只提示一次——`<img>` 的 error 可重复触发、下载按钮可连点；
 *  ④ 加载成功时不出现失败提示；
 *  ⑤ 不同阶段（预览 / 下载）互不吞；
 *  ⑥ 层级：提示层必须高于任何 ModalDialog，否则弹窗内的失败「弹了等于没弹」
 *     （该条在 `globalErrorToastStacking.test.ts` 里做源级断言）。
 */

vi.mock('../../../api/resources', () => ({
  fetchResourceContent: vi.fn(),
}));

const fetchContentMock = vi.mocked(fetchResourceContent);

const RESOURCE_PATH = '/reports/q4/sales.png';

function resource(overrides: Partial<ResourceItem> = {}): ResourceItem {
  return {
    id: 7,
    team_id: 1,
    creator_id: -1,
    resource_path: RESOURCE_PATH,
    mime_type: 'image/png',
    size_bytes: 1234,
    sha256: 'abc',
    description: '',
    created_at: '2026-12-02 02:00:00',
    updated_at: '2026-12-02 02:00:00',
    ...overrides,
  };
}

function mountModal(props: Record<string, unknown> = {}) {
  return mount(ResourcePreviewModal, {
    props: { open: true, teamId: 1, resource: resource(), ...props },
    global: { plugins: [i18n] },
  });
}

function toasts() {
  return globalRequestErrors.value;
}

function imageOk() {
  fetchContentMock.mockResolvedValue({
    blob: new Blob(['png-bytes'], { type: 'image/png' }),
    contentType: 'image/png',
    fileName: 'sales.png',
  });
}

async function triggerImageError() {
  const img = document.body.querySelector('img');
  expect(img).not.toBeNull();
  img!.dispatchEvent(new Event('error'));
  await flushPromises();
}

/** 弹窗内容经 Teleport 落在 body 上，按钮要在 body 里找。 */
function downloadButton(): HTMLButtonElement {
  const label = i18n.global.t('settings.resources.download');
  const found = Array.from(document.body.querySelectorAll('button'))
    .find((btn) => btn.textContent?.trim() === label);
  expect(found).toBeDefined();
  return found as HTMLButtonElement;
}

describe('#448 资源预览失败提示', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clearGlobalRequestError();
    URL.createObjectURL = vi.fn(() => 'blob:mock-preview') as unknown as typeof URL.createObjectURL;
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => {
    clearGlobalRequestError();
    document.body.innerHTML = '';
  });

  it('图片渲染失败：弹出一条带场景标题 + 资源路径 + 原因的提示', async () => {
    imageOk();
    mountModal();
    await flushPromises();

    await triggerImageError();

    expect(toasts()).toHaveLength(1);
    expect(toasts()[0].title).toBe(i18n.global.t('settings.resources.previewErrorTitle'));
    expect(toasts()[0].path).toBe(RESOURCE_PATH);
    expect(toasts()[0].detail).toBe(i18n.global.t('settings.resources.previewFailed'));
    // 内容区的静态说明仍在（提示是补充，不是替代）
    expect(document.body.querySelector('.resource-preview__state--error')?.textContent)
      .toContain(i18n.global.t('settings.resources.previewFailed'));
  });

  it('同一次失败只提示一次：同一帧内 img error 连发三次也只留一条', async () => {
    imageOk();
    mountModal();
    await flushPromises();

    // 同一 tick 内连发：DOM 还没切到错误分支，img 仍在，`error` 处理器会被多次调用。
    const img = document.body.querySelector('img');
    expect(img).not.toBeNull();
    img!.dispatchEvent(new Event('error'));
    img!.dispatchEvent(new Event('error'));
    img!.dispatchEvent(new Event('error'));
    await flushPromises();

    expect(toasts()).toHaveLength(1);
  });

  it('内容请求失败：弹出一条提示，且内容区仍显示可读错误', async () => {
    fetchContentMock.mockRejectedValue(new Error('Request failed: 404 resource_not_found'));

    mountModal();
    await flushPromises();

    expect(toasts()).toHaveLength(1);
    expect(toasts()[0].title).toBe(i18n.global.t('settings.resources.previewErrorTitle'));
    expect(toasts()[0].path).toBe(RESOURCE_PATH);
    expect(toasts()[0].detail).toContain('resource_not_found');
    expect(document.body.querySelector('.resource-preview__state--error')?.textContent)
      .toContain('resource_not_found');
  });

  it('请求不带可用原因时，提示退回既有可操作文案而不是空串', async () => {
    fetchContentMock.mockRejectedValue(new Error(''));

    mountModal();
    await flushPromises();

    expect(toasts()).toHaveLength(1);
    expect(toasts()[0].detail).toBe(i18n.global.t('settings.resources.previewFailed'));
  });

  it('下载失败连点两次只提示一次，且标题是「下载」语境', async () => {
    imageOk();
    mountModal();
    await flushPromises();

    fetchContentMock.mockRejectedValue(new Error('Request failed: 500 storage_unavailable'));
    const button = downloadButton();

    button.click();
    await flushPromises();
    button.click();
    await flushPromises();

    expect(toasts()).toHaveLength(1);
    expect(toasts()[0].title).toBe(i18n.global.t('settings.resources.downloadErrorTitle'));
    expect(toasts()[0].detail).toContain('storage_unavailable');
  });

  it('预览失败与下载失败是不同阶段，互不吞（各一条）', async () => {
    imageOk();
    mountModal();
    await flushPromises();

    await triggerImageError();
    expect(toasts()).toHaveLength(1);

    fetchContentMock.mockRejectedValue(new Error('Request failed: 500 storage_unavailable'));
    downloadButton().click();
    await flushPromises();

    expect(toasts()).toHaveLength(2);
  });

  it('加载成功时不出现任何失败提示', async () => {
    imageOk();
    mountModal();
    await flushPromises();

    expect(toasts()).toHaveLength(0);
  });

  it('关闭后重新打开同一资源是「新的一次尝试」，允许再次提示', async () => {
    imageOk();
    const wrapper = mountModal();
    await flushPromises();
    await triggerImageError();
    expect(toasts()).toHaveLength(1);

    await wrapper.setProps({ open: false });
    await flushPromises();
    await wrapper.setProps({ open: true });
    await flushPromises();
    await triggerImageError();

    expect(toasts()).toHaveLength(2);
  });
});
