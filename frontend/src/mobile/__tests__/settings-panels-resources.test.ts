import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import { ref } from 'vue';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { AgentInfo, TeamSummary } from '../../types';
import type { ResourceItem } from '../../api';

/**
 * #512 P3-3：「资源管理」面板（对齐 PC `ResourcesSettingsSection.vue` +
 * `ResourceUploadDialog.vue` + `ResourcePreviewModal.vue`）。
 *
 * 这一屏的判据集中在三类**静默出错**的地方，UI 上看着都对、错起来看不出来：
 *
 * 1. **纯规则必须复用 PC 模块**（`resourcePreview.ts` / `resourceUploadRules.ts`），
 *    所以这里**不 mock 它们**，跑的是真代码：
 *    - 文本类一律按源码展示，SVG/HTML 也走 `<pre>` —— 断言 DOM 里没有 `<script>` 节点，
 *      而不只是「文本里有这几个字」（后者在用了 innerHTML 时同样成立，会测成假绿）；
 *    - PDF 必须由**回包 `Content-Type`** 自证，回包说 `text/html` 就得降级；
 *    - 多文件上传时路径一律按目录前缀拼接，单文件且无尾斜杠才当完整路径。
 * 2. **危险动作先确认**：删除分两步，确认前一个请求都不许发。
 * 3. **分页不能丢数据**：`load more` 用 `offset = items.length` 且追加而不是覆盖。
 */

const teamsRef = ref<TeamSummary[]>([]);
const preferredTeamIdRef = ref<number | null>(null);

const getTeams = vi.fn();
const loadTeams = vi.fn();
const setPreferredTeamId = vi.fn();
const getAgentsByTeamId = vi.fn();
const listResources = vi.fn();
const uploadResource = vi.fn();
const fetchResourceContent = vi.fn();
const deleteResource = vi.fn();

vi.mock('../../api', () => ({
  getTeams: (...a: unknown[]) => getTeams(...a),
  getAgentsByTeamId: (...a: unknown[]) => getAgentsByTeamId(...a),
  listResources: (...a: unknown[]) => listResources(...a),
  uploadResource: (...a: unknown[]) => uploadResource(...a),
  fetchResourceContent: (...a: unknown[]) => fetchResourceContent(...a),
  deleteResource: (...a: unknown[]) => deleteResource(...a),
}));

vi.mock('../../teamStore', () => ({
  teams: teamsRef,
  preferredTeamId: preferredTeamIdRef,
  loadTeams: () => loadTeams(),
  setPreferredTeamId: (id: number | null) => setPreferredTeamId(id),
}));

const ResourcesPanel = (await import('../components/settings/panels/ResourcesPanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(ResourcesPanel, { global: { plugins: [makeI18n()] } });
}

function team(id: number, name: string): TeamSummary {
  return {
    id,
    name,
    i18n: {},
    working_directory: '/tmp/team',
    config: {},
    max_function_calls: null,
    enabled: true,
  } as unknown as TeamSummary;
}

function agent(id: number, name: string): AgentInfo {
  return { id, name } as unknown as AgentInfo;
}

function resource(overrides: Partial<ResourceItem> = {}): ResourceItem {
  return {
    id: 1,
    team_id: 1,
    creator_id: 7,
    resource_path: '/reports/q4/sales.csv',
    mime_type: 'text/csv',
    size_bytes: 2048,
    sha256: 'sha-1',
    description: '',
    created_at: '2026-02-03T04:05:06',
    updated_at: '2026-02-03T04:05:06',
    ...overrides,
  };
}

function listResult(items: ResourceItem[], total: number | null = items.length, hasMore = false) {
  return { items, total, hasMore };
}

function blobResponse(blob: Blob, contentType: string, fileName = '') {
  return { blob, contentType, fileName };
}

/** 用 `defineProperty` 造任意大小的文件，避免真分配 50MB。 */
function fakeFile(name: string, size: number): File {
  const file = new File([size > 0 ? 'x' : ''], name, { type: 'text/plain' });
  Object.defineProperty(file, 'size', { value: size, configurable: true });
  return file;
}

async function pickFiles(wrapper: ReturnType<typeof mountPanel>, files: File[]): Promise<void> {
  const input = wrapper.find('[data-test="upload-file"]');
  Object.defineProperty(input.element, 'files', { value: files, configurable: true, writable: true });
  await input.trigger('change');
}

/** 取最近一次调用的查询参数（测试目标 lib 是 ES2020，没有 `Array.prototype.at`）。 */
function lastQueryOf(fn: { mock: { calls: unknown[][] } }): Record<string, unknown> {
  const calls = fn.mock.calls;
  return (calls[calls.length - 1]?.[1] ?? {}) as Record<string, unknown>;
}

const clipboardWriteText = vi.fn();

beforeEach(() => {
  vi.clearAllMocks();
  preferredTeamIdRef.value = null;
  teamsRef.value = [team(1, 'Alpha'), team(2, 'Beta')];
  getAgentsByTeamId.mockResolvedValue([agent(7, '阿张')]);
  listResources.mockResolvedValue(listResult([
    resource(),
    resource({ id: 2, creator_id: -1, resource_path: '/img/logo.png', mime_type: 'image/png', size_bytes: 1024 }),
  ]));
  uploadResource.mockImplementation(async (_teamId: number, payload: { file: File }) => resource({ id: 9, resource_path: `/${payload.file.name}` }));
  fetchResourceContent.mockResolvedValue(blobResponse(new Blob(['a,b\n1,2\n'], { type: 'text/csv' }), 'text/csv'));
  deleteResource.mockResolvedValue(undefined);

  // jsdom 不实现这两样：ObjectURL 与 clipboard
  Object.defineProperty(URL, 'createObjectURL', { value: vi.fn(() => 'blob:mock-url'), configurable: true });
  Object.defineProperty(URL, 'revokeObjectURL', { value: vi.fn(), configurable: true });
  clipboardWriteText.mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText: clipboardWriteText },
    configurable: true,
  });
});

describe('#512 设置面板 · 资源管理（列表 / 筛选 / 团队）', () => {
  it('默认选中首个团队并把资源渲染成卡片（路径、类型·大小·来源·时间齐），加载态必须消失', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    expect(listResources).toHaveBeenCalledTimes(1);
    expect(listResources.mock.calls[0][0]).toBe(1);
    expect(listResources.mock.calls[0][1]).toMatchObject({ limit: 50, offset: 0 });

    const text = wrapper.text();
    expect(text).toContain('sales.csv');
    expect(text).toContain('/reports/q4/sales.csv');
    expect(text).toContain('阿张');
    // creator_id === -1 → 「操作者」，不能显示成「成员 #-1」
    expect(text).toContain(zhCN.settings.resources.creatorOperator);
    expect(text).not.toContain(zhCN.settings.resources.creatorUnknown.replace('{id}', '-1'));
    // 大小走 PC 的 formatBytes（2048 → 2.0 KB / 1024 → 1.0 KB）
    expect(text).toContain('2.0 KB');
    expect(text).toContain('1.0 KB');
    expect(text).toContain('2026-02-03 04:05:06');
    // 计数用 total，不是本页条数（两者相等时也断言文案本身）
    expect(wrapper.find('[data-test="total-label"]').text()).toBe(
      zhCN.settings.resources.totalCount.replace('{count}', '2'),
    );

    // 反向断言（防假绿）：DOM 停在上一帧时 loading 文案仍在，只断言内容会漏
    expect(wrapper.find('[data-test="list-loading"]').exists()).toBe(false);
  });

  it('「只有本页条数、没有总数」时计数退回「已加载 N 条」（total 为 null 的契约）', async () => {
    listResources.mockResolvedValue(listResult([resource()], null));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('[data-test="total-label"]').text()).toBe(
      zhCN.settings.resources.loadedCount.replace('{count}', '1'),
    );
  });

  it('切团队 = 重拉成员来源 + 重拉列表 + 记住偏好', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.find('[data-test="team-select"]').trigger('click');
    await wrapper.find('[data-test="team-option-2"]').trigger('click');
    await flushPromises();

    expect(setPreferredTeamId).toHaveBeenCalledWith(2);
    expect(getAgentsByTeamId).toHaveBeenLastCalledWith(2);
    expect(listResources).toHaveBeenLastCalledWith(2, expect.objectContaining({ offset: 0 }));
    // 切团队后重新拉表：第二次是全新查询（offset 归零），不是追加
    expect(listResources).toHaveBeenCalledTimes(2);
  });

  it('筛选：类型 + 路径前缀一起进查询；重置后清空条件', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.find('[data-test="toggle-filters"]').trigger('click');
    await wrapper.find('[data-test="filter-mime"]').trigger('click');
    await wrapper.find('[data-test="mime-option-image/"]').trigger('click');
    await flushPromises();
    expect(listResources).toHaveBeenLastCalledWith(1, expect.objectContaining({ mimeType: 'image/' }));

    await wrapper.find('[data-test="filter-prefix"]').setValue('  /reports  ');
    await wrapper.find('[data-test="filter-prefix"]').trigger('change');
    await flushPromises();
    // 纯空白等同没填：prefix 必须 trim，否则后端拿到「前缀是两个空格」
    expect(listResources).toHaveBeenLastCalledWith(1, expect.objectContaining({ prefix: '/reports' }));

    await wrapper.find('[data-test="clear-filters"]').trigger('click');
    await flushPromises();
    const lastQuery = lastQueryOf(listResources);
    expect(lastQuery.prefix).toBeUndefined();
    expect(lastQuery.mimeType).toBeUndefined();
  });

  it('创建者筛选：Operator 传 -1、成员传数字 id；默认不传 creatorId', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    expect(lastQueryOf(listResources).creatorId).toBeNull();

    await wrapper.find('[data-test="toggle-filters"]').trigger('click');
    await wrapper.find('[data-test="filter-creator"]').trigger('click');
    await wrapper.find('[data-test="creator-option--1"]').trigger('click');
    await flushPromises();
    expect(listResources).toHaveBeenLastCalledWith(1, expect.objectContaining({ creatorId: -1 }));

    await wrapper.find('[data-test="filter-creator"]').trigger('click');
    await wrapper.find('[data-test="creator-option-7"]').trigger('click');
    await flushPromises();
    expect(listResources).toHaveBeenLastCalledWith(1, expect.objectContaining({ creatorId: 7 }));
  });

  it('加载更多用 offset=已有条数并追加（不能覆盖前页）', async () => {
    listResources.mockResolvedValueOnce(listResult([resource()], 2, true));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('[data-test="load-more"]').exists()).toBe(true);
    listResources.mockResolvedValueOnce(listResult([resource({ id: 3, resource_path: '/b.txt' })], 2, false));
    await wrapper.find('[data-test="load-more"]').trigger('click');
    await flushPromises();

    expect(listResources).toHaveBeenLastCalledWith(1, expect.objectContaining({ offset: 1 }));
    expect(wrapper.findAll('[data-test^="resource-"]')).toHaveLength(2);
    // 全部拉完后按钮消失
    expect(wrapper.find('[data-test="load-more"]').exists()).toBe(false);
  });

  it('列表失败：给可读原因 + 重试，且不显示「没有资源」空态', async () => {
    listResources.mockRejectedValueOnce(new Error('boom'));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.find('[data-test="list-error"]').text()).toContain('boom');
    expect(wrapper.find('[data-test="list-empty"]').exists()).toBe(false);

    listResources.mockResolvedValueOnce(listResult([resource()]));
    await wrapper.find('[data-test="list-retry"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-test="list-error"]').exists()).toBe(false);
    expect(wrapper.text()).toContain('sales.csv');
  });
});

describe('#512 设置面板 · 资源管理（上传）', () => {
  it('多文件 + 目录前缀：路径按「前缀 + 文件名」逐个拼接', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="toggle-upload"]').trigger('click');

    // 原生 `<input type="file">` 的按钮文字由浏览器决定（英文 Choose Files），
    // 所以可点面是我们自己的按钮：文案必须走 i18n，且 input 被视觉隐藏。
    expect(wrapper.find('.mx-file-picker .mx-res-link').text()).toBe(zhCN.settings.resources.chooseFile);
    expect(wrapper.find('[data-test="upload-file"]').classes()).toContain('mx-file-input');

    await pickFiles(wrapper, [fakeFile('a.txt', 10), fakeFile('b.txt', 20)]);
    await wrapper.find('[data-test="upload-path"]').setValue('/docs/q4/');
    await wrapper.find('[data-test="upload-submit"]').trigger('click');
    await flushPromises();

    expect(uploadResource).toHaveBeenCalledTimes(2);
    expect(uploadResource.mock.calls[0][1]).toMatchObject({ resourcePath: '/docs/q4/a.txt' });
    expect(uploadResource.mock.calls[1][1]).toMatchObject({ resourcePath: '/docs/q4/b.txt' });
    // 上传成功后列表重拉 + 一句可见汇总
    expect(listResources).toHaveBeenCalledTimes(2);
    expect(wrapper.emitted('notify')?.[0]?.[0]).toBe(
      zhCN.settings.resources.uploadSummary.replace('{success}', '2').replace('{failed}', '0'),
    );
  });

  it('单文件且路径没有尾斜杠 → 路径当完整路径保留（不拼文件名）', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="toggle-upload"]').trigger('click');

    await pickFiles(wrapper, [fakeFile('a.txt', 10)]);
    await wrapper.find('[data-test="upload-path"]').setValue('/renamed/target.txt');
    await wrapper.find('[data-test="upload-submit"]').trigger('click');
    await flushPromises();

    expect(uploadResource).toHaveBeenCalledTimes(1);
    expect(uploadResource.mock.calls[0][1]).toMatchObject({ resourcePath: '/renamed/target.txt' });
  });

  it('超 50MB 在选完就拦下：给提示、提交按钮禁用、一个请求都不发', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="toggle-upload"]').trigger('click');

    await pickFiles(wrapper, [fakeFile('huge.bin', 60 * 1024 * 1024)]);
    await flushPromises();

    // 文案必须能指认是哪个文件超限（PC 此处传参有误，渲染成「「60.0 MB」（）超过…」，见面板注释）
    expect(wrapper.find('[data-test="upload-blocking"]').text()).toBe(
      zhCN.settings.resources.uploadTooLarge
        .replace('{name}', 'huge.bin')
        .replace('{detail}', '60.0 MB')
        .replace('{max}', '50 MB'),
    );
    expect(wrapper.find('[data-test="upload-submit"]').attributes('disabled')).toBeDefined();
    await wrapper.find('[data-test="upload-submit"]').trigger('click');
    await flushPromises();
    expect(uploadResource).not.toHaveBeenCalled();
  });

  it('空文件不提交但必须出现在结果里（不能悄悄少一个）', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="toggle-upload"]').trigger('click');

    await pickFiles(wrapper, [fakeFile('empty.txt', 0), fakeFile('ok.txt', 10)]);
    await wrapper.find('[data-test="upload-submit"]').trigger('click');
    await flushPromises();

    expect(uploadResource).toHaveBeenCalledTimes(1);
    expect((uploadResource.mock.calls[0][1] as { file: File }).file.name).toBe('ok.txt');
    const failure = wrapper.find('[data-test="upload-failure"]');
    expect(failure.exists()).toBe(true);
    expect(failure.text()).toContain('empty.txt');
    expect(failure.text()).toContain(zhCN.settings.resources.uploadEmptyFile.replace('{name}', 'empty.txt'));
    expect(wrapper.find('[data-test="upload-summary"]').text()).toBe(
      zhCN.settings.resources.uploadSummary.replace('{success}', '1').replace('{failed}', '1'),
    );
  });

  it('全部失败时保留表单与失败逐条原因（不能清空让用户重填）', async () => {
    uploadResource.mockRejectedValue(new Error('磁盘满了'));
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="toggle-upload"]').trigger('click');

    await pickFiles(wrapper, [fakeFile('a.txt', 10)]);
    await wrapper.find('[data-test="upload-submit"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-test="upload-failure"]').text()).toContain('磁盘满了');
    // 表单仍在（上传区没被收掉、文件还在列表里）
    expect(wrapper.find('[data-test="upload-file"]').exists()).toBe(true);
    expect(wrapper.text()).toContain('a.txt');
    // 没有成功就不该弹成功汇总的 toast
    expect(wrapper.emitted('notify')).toBeUndefined();
  });

  it('同一个文件选两次只保留一份（去重键 = 文件名 + 大小）', async () => {
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="toggle-upload"]').trigger('click');

    await pickFiles(wrapper, [fakeFile('a.txt', 10)]);
    await pickFiles(wrapper, [fakeFile('a.txt', 10)]);
    await flushPromises();

    expect(wrapper.findAll('[data-test^="remove-file-"]')).toHaveLength(1);
  });
});

describe('#512 设置面板 · 资源管理（预览）', () => {
  it('文本类按源码进 <pre>：HTML 不解析（DOM 里不许出现 script 节点）', async () => {
    listResources.mockResolvedValue(listResult([
      resource({ id: 5, resource_path: '/pages/index.html', mime_type: 'text/html' }),
    ]));
    fetchResourceContent.mockResolvedValue(blobResponse(
      new Blob(['<script>window.__pwned=1</script>'], { type: 'text/html' }),
      'text/html',
    ));

    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="preview-5"]').trigger('click');
    await flushPromises();

    const pre = wrapper.find('[data-test="preview-text"]');
    expect(pre.exists()).toBe(true);
    expect(pre.text()).toContain('<script>window.__pwned=1</script>');
    // 真正的安全判据：文本是文本节点，不是被解析出来的元素
    expect(pre.element.querySelectorAll('script')).toHaveLength(0);
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
    // 「按源码显示」徽标（PC `isSourceOnlyKind` 同口径）
    expect(wrapper.find('[data-test="preview-source-only"]').exists()).toBe(true);
    // 取流必须压制全局错误提示，避免同一次失败弹两条（PC #448 同）
    expect(fetchResourceContent).toHaveBeenCalledWith(1, 5, { suppressGlobalError: true });
    expect(wrapper.find('[data-test="preview-loading"]').exists()).toBe(false);
  });

  it('图片内联显示：img 的 src 指向 blob: URL', async () => {
    listResources.mockResolvedValue(listResult([
      resource({ id: 6, resource_path: '/img/logo.png', mime_type: 'image/png' }),
    ]));
    fetchResourceContent.mockResolvedValue(blobResponse(new Blob(['png'], { type: 'image/png' }), 'image/png'));

    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="preview-6"]').trigger('click');
    await flushPromises();

    const img = wrapper.find('[data-test="preview-image"]');
    expect(img.exists()).toBe(true);
    expect(img.attributes('src')).toBe('blob:mock-url');
    expect(wrapper.find('[data-test="preview-text"]').exists()).toBe(false);
  });

  it('PDF 回包自证才用内联；回包说 text/html 必须降级成源码文本', async () => {
    const pdfResource = resource({ id: 7, resource_path: '/docs/report.pdf', mime_type: 'application/pdf' });
    listResources.mockResolvedValue(listResult([pdfResource]));

    // ① 回包真是 application/pdf → iframe
    fetchResourceContent.mockResolvedValue(blobResponse(new Blob(['%PDF-1.4'], { type: 'application/pdf' }), 'application/pdf'));
    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="preview-7"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-test="preview-pdf"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="preview-pdf"]').attributes('src')).toBe('blob:mock-url');
    wrapper.unmount();

    // ② 同一份元数据、回包却是 text/html → 不许进 iframe，按源码展示
    fetchResourceContent.mockResolvedValue(blobResponse(new Blob(['<b>x</b>'], { type: 'text/html' }), 'text/html'));
    const wrapper2 = mountPanel();
    await flushPromises();
    await wrapper2.find('[data-test="preview-7"]').trigger('click');
    await flushPromises();
    expect(wrapper2.find('[data-test="preview-pdf"]').exists()).toBe(false);
    expect(wrapper2.find('[data-test="preview-text"]').text()).toContain('<b>x</b>');
  });

  it('不可预览类型不白拉内容，只提示下载（下载仍可用）', async () => {
    listResources.mockResolvedValue(listResult([
      resource({ id: 8, resource_path: '/bin/archive.zip', mime_type: 'application/zip' }),
    ]));

    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="preview-8"]').trigger('click');
    await flushPromises();

    expect(fetchResourceContent).not.toHaveBeenCalled();
    expect(wrapper.find('[data-test="preview-none"]').text()).toBe(zhCN.settings.resources.noPreview);
    expect(wrapper.find('[data-test="preview-download"]').exists()).toBe(true);
  });

  it('文本超过 512KB 走截断提示（只喂前 512KB 进 DOM）', async () => {
    listResources.mockResolvedValue(listResult([resource({ id: 9, resource_path: '/big.log', mime_type: 'text/plain' })]));
    const big = new Blob([new Uint8Array(600 * 1024)], { type: 'text/plain' });
    fetchResourceContent.mockResolvedValue(blobResponse(big, 'text/plain'));

    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="preview-9"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-test="preview-truncated"]').text()).toBe(zhCN.settings.resources.textTruncated);
  });

  it('内容取流失败：给可读原因（不静默）', async () => {
    listResources.mockResolvedValue(listResult([resource({ id: 10, resource_path: '/a.txt', mime_type: 'text/plain' })]));
    fetchResourceContent.mockRejectedValue(new Error('403 forbidden'));

    const wrapper = mountPanel();
    await flushPromises();
    await wrapper.find('[data-test="preview-10"]').trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-test="preview-error"]').text()).toContain('403 forbidden');
  });
});

describe('#512 设置面板 · 资源管理（删除 / 复制 ID）', () => {
  it('删除分两步：第一次点击不发请求，确认后才删并重拉列表', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.find('[data-test="delete-1"]').trigger('click');
    await flushPromises();
    expect(deleteResource).not.toHaveBeenCalled();
    expect(wrapper.find('[data-test="delete-hint-1"]').text()).toContain('sales.csv');

    await wrapper.find('[data-test="delete-confirm-1"]').trigger('click');
    await flushPromises();
    expect(deleteResource).toHaveBeenCalledWith(1, 1);
    expect(listResources).toHaveBeenCalledTimes(2);
    expect(wrapper.emitted('notify')?.[0]).toEqual([zhCN.settings.resources.deleteSuccess]);
  });

  it('删除选「取消」不发请求', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.find('[data-test="delete-1"]').trigger('click');
    await wrapper.find('[data-test="delete-cancel-1"]').trigger('click');
    await flushPromises();

    expect(deleteResource).not.toHaveBeenCalled();
    expect(wrapper.find('[data-test="delete-hint-1"]').exists()).toBe(false);
  });

  it('删除失败给 error 提示且列表不动（不谎报成功）', async () => {
    deleteResource.mockRejectedValue(new Error('资源被占用'));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.find('[data-test="delete-1"]').trigger('click');
    await wrapper.find('[data-test="delete-confirm-1"]').trigger('click');
    await flushPromises();

    const notify = wrapper.emitted('notify')?.[0] as [string, string?] | undefined;
    expect(notify?.[1]).toBe('error');
    expect(notify?.[0]).toContain('资源被占用');
    expect(listResources).toHaveBeenCalledTimes(1);
  });

  it('点 #id 复制资源 ID 并给成功反馈', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.find('[data-test="copy-id-1"]').trigger('click');
    await flushPromises();

    expect(clipboardWriteText).toHaveBeenCalledWith('1');
    expect(wrapper.emitted('notify')?.[0]).toEqual([
      zhCN.settings.resources.copyIdSuccess.replace('{id}', '1'),
    ]);
  });
});
