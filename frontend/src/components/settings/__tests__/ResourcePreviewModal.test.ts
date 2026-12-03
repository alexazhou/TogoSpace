import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import i18n from '../../../i18n';
import ResourcePreviewModal from '../ResourcePreviewModal.vue';
import type { ResourceItem } from '../../../api/resources';
import { fetchResourceContent } from '../../../api/resources';

vi.mock('../../../api/resources', () => ({
  fetchResourceContent: vi.fn(),
}));

const fetchContentMock = vi.mocked(fetchResourceContent);

const createObjectURL = vi.fn(() => 'blob:mock-preview');
const revokeObjectURL = vi.fn();

function resource(overrides: Partial<ResourceItem> = {}): ResourceItem {
  return {
    id: 7,
    team_id: 1,
    creator_id: -1,
    resource_path: '/reports/q4/sales.png',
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

function bodyQuery<T extends Element = HTMLElement>(selector: string): T | null {
  return document.body.querySelector<T>(selector);
}

describe('ResourcePreviewModal', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    URL.createObjectURL = createObjectURL as unknown as typeof URL.createObjectURL;
    URL.revokeObjectURL = revokeObjectURL as unknown as typeof URL.revokeObjectURL;
  });

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('image: renders via ObjectURL from the authenticated blob (no raw backend URL)', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['png-bytes'], { type: 'image/png' }),
      contentType: 'image/png',
      fileName: 'sales.png',
    });

    mountModal();
    await flushPromises();

    const img = bodyQuery<HTMLImageElement>('.resource-preview__image');
    expect(img).not.toBeNull();
    expect(img?.getAttribute('src')).toBe('blob:mock-preview');
    // #448：多传 `suppressGlobalError` —— 失败提示改由本组件按「资源预览」语境给，
    // 不让 api 层再弹一条泛化的"请求失败"（同一次失败只提示一次）。
    expect(fetchContentMock).toHaveBeenCalledWith(1, 7, { suppressGlobalError: true });
    // 预览只从 Blob 造 URL，不存在指向 /content 的 <img src>
    expect(document.body.innerHTML).not.toContain('/resources/7/content');
  });

  it('image: revokes the ObjectURL when the modal closes', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['png-bytes'], { type: 'image/png' }),
      contentType: 'image/png',
      fileName: 'sales.png',
    });

    const wrapper = mountModal();
    await flushPromises();
    expect(createObjectURL).toHaveBeenCalledTimes(1);

    // footer 里的「关闭」按钮
    const closeButton = Array.from(document.body.querySelectorAll('button'))
      .find((button) => button.textContent?.trim() === i18n.global.t('common.close'));
    expect(closeButton).toBeDefined();
    closeButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-preview');
    expect(wrapper.emitted('close')).toHaveLength(1);
  });

  it('svg with <script>: shows source text and never creates an element that could execute', async () => {
    const svgSource = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>';
    fetchContentMock.mockResolvedValue({
      blob: new Blob([svgSource], { type: 'text/plain' }),
      // 后端把 SVG 降级成 text/plain；前端也必须按源码展示
      contentType: 'text/plain',
      fileName: 'evil.svg',
    });

    mountModal({ resource: resource({ resource_path: '/icons/evil.svg', mime_type: 'image/svg+xml' }) });
    await flushPromises();

    expect(createObjectURL).not.toHaveBeenCalled();
    expect(bodyQuery('.resource-preview__image')).toBeNull();
    expect(bodyQuery('.resource-preview__text')?.textContent).toContain('<script>alert(1)</script>');
    // 关键判据：源码里那段 <script> 没有被解析成 DOM 节点
    expect(document.body.querySelector('script')).toBeNull();
    expect(bodyQuery('.resource-chip--warn')).not.toBeNull();
  });

  it('pdf-looking path but text/html response: no iframe, source shown (same-origin blob would run scripts)', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['<script>window.PDF_EXECUTED=true</script>'], { type: 'text/html' }),
      contentType: 'text/html',
      fileName: 'report.pdf',
    });

    // 库里 mime 是 text/html（declared mime 被尊重），路径却是 .pdf ⇒ 初判为 pdf
    mountModal({ resource: resource({ resource_path: '/reports/report.pdf', mime_type: 'text/html' }) });
    await flushPromises();

    expect(document.body.querySelector('iframe')).toBeNull();
    expect(createObjectURL).not.toHaveBeenCalled();
    expect(bodyQuery('.resource-preview__text')?.textContent).toContain('PDF_EXECUTED');
    expect(document.body.querySelector('script')).toBeNull();
  });

  it('real pdf (application/pdf response) still renders in the iframe', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['%PDF-1.4'], { type: 'application/pdf' }),
      contentType: 'application/pdf',
      fileName: 'report.pdf',
    });

    mountModal({ resource: resource({ resource_path: '/reports/report.pdf', mime_type: 'application/pdf' }) });
    await flushPromises();

    const iframe = document.body.querySelector<HTMLIFrameElement>('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('src')).toBe('blob:mock-preview');
  });

  it('download: revoke happens AFTER anchor.click() (WebKit download hand-off is async)', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['zip'], { type: 'application/zip' }),
      contentType: 'application/zip',
      fileName: 'bundle.zip',
    });
    const order: string[] = [];
    // 判据不是"revoke 被调用过"，而是**它发生在 click 之后的那个宏任务里**：
    // WebKit 的下载交接是异步的，同步 revoke 会把下载取消掉。这里在 click 里排一个 0ms
    // 定时器当"下一个宏任务"的界标——同步 revoke 会插在界标之前，异步 revoke 排在之后。
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      order.push('click');
      setTimeout(() => order.push('next-macrotask'), 0);
    });
    revokeObjectURL.mockImplementation(() => {
      order.push('revoke');
    });

    mountModal({ resource: resource({ resource_path: '/archives/bundle.zip', mime_type: 'application/zip' }) });
    await flushPromises();

    const downloadButton = Array.from(document.body.querySelectorAll('button'))
      .find((button) => button.textContent?.trim() === i18n.global.t('settings.resources.download'));
    expect(downloadButton).toBeDefined();
    downloadButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();
    // 等 setTimeout(…, 0) 落地
    await new Promise((resolve) => setTimeout(resolve, 20));

    expect(clickSpy).toHaveBeenCalled();
    expect(order).toEqual(['click', 'next-macrotask', 'revoke']);

    clickSpy.mockRestore();
    revokeObjectURL.mockImplementation(() => undefined);
  });

  it('download-only type does not fetch content until the user asks', async () => {
    mountModal({ resource: resource({ resource_path: '/a/bundle.zip', mime_type: 'application/zip' }) });
    await flushPromises();

    expect(fetchContentMock).not.toHaveBeenCalled();
    expect(bodyQuery('.resource-preview__state')?.textContent).toContain(
      i18n.global.t('settings.resources.noPreview'),
    );
  });

  it('surfaces a readable error when the content request fails', async () => {
    fetchContentMock.mockRejectedValue(new Error('Request failed: 404 resource_not_found'));

    mountModal();
    await flushPromises();

    expect(bodyQuery('.resource-preview__state--error')?.textContent).toContain('resource_not_found');
  });

  it('closes on Escape', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['x'], { type: 'image/png' }),
      contentType: 'image/png',
      fileName: 'sales.png',
    });

    const wrapper = mountModal();
    await flushPromises();

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    await flushPromises();

    expect(wrapper.emitted('close')).toHaveLength(1);
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-preview');
  });

  it('releases the ObjectURL on unmount as a backstop', async () => {
    fetchContentMock.mockResolvedValue({
      blob: new Blob(['x'], { type: 'image/png' }),
      contentType: 'image/png',
      fileName: 'sales.png',
    });

    const wrapper = mountModal();
    await flushPromises();
    wrapper.unmount();

    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-preview');
  });
});
