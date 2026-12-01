import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import i18n from '../../../i18n';
import ResourcesSettingsSection from '../ResourcesSettingsSection.vue';
import type { ResourceItem } from '../../../api/resources';
import { deleteResource, listResources } from '../../../api/resources';
import { getTeams } from '../../../api/teams';
import { getAgentsByTeamId } from '../../../api/agents';

vi.mock('../../../api/resources', () => ({
  listResources: vi.fn(),
  deleteResource: vi.fn(),
  fetchResourceContent: vi.fn(),
  uploadResource: vi.fn(),
}));

vi.mock('../../../api/teams', () => ({
  getTeams: vi.fn(),
}));

vi.mock('../../../api/agents', () => ({
  getAgentsByTeamId: vi.fn(),
}));

const listResourcesMock = vi.mocked(listResources);
const deleteResourceMock = vi.mocked(deleteResource);
const getTeamsMock = vi.mocked(getTeams);
const getAgentsMock = vi.mocked(getAgentsByTeamId);

function row(overrides: Partial<ResourceItem> = {}): ResourceItem {
  return {
    id: 7,
    team_id: 1,
    creator_id: -1,
    resource_path: '/reports/q4/sales.csv',
    mime_type: 'text/csv',
    size_bytes: 1536,
    sha256: 'abc',
    description: 'Q4 销售数据',
    created_at: '2026-12-02T02:00:00.123456',
    updated_at: '2026-12-02T02:00:00.123456',
    ...overrides,
  };
}

const mountedWrappers: Array<{ unmount: () => void }> = [];

function mountSection() {
  const wrapper = mount(ResourcesSettingsSection, {
    props: { breadcrumbItems: [] },
    global: { plugins: [i18n] },
    // 挂到真实 body：弹窗走 Teleport，断言要能在同一棵树上取到组件与弹窗。
    attachTo: document.body,
  });
  mountedWrappers.push(wrapper);
  return wrapper;
}

function tableText(): string {
  return document.body.innerHTML;
}

describe('ResourcesSettingsSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getTeamsMock.mockResolvedValue([{ id: 1, name: 'Alpha' }, { id: 2, name: 'Beta' }] as never);
    getAgentsMock.mockResolvedValue([] as never);
    listResourcesMock.mockResolvedValue({ items: [row()], total: 1, hasMore: false });
    deleteResourceMock.mockResolvedValue(undefined);
  });

  afterEach(() => {
    mountedWrappers.splice(0).forEach((wrapper) => wrapper.unmount());
    document.body.innerHTML = '';
  });

  it('loads the resource list for the first team with contract query params', async () => {
    mountSection();
    await flushPromises();

    expect(getTeamsMock).toHaveBeenCalledTimes(1);
    expect(listResourcesMock).toHaveBeenCalledWith(1, expect.objectContaining({
      limit: 50,
      offset: 0,
      prefix: undefined,
      mimeType: undefined,
      creatorId: null,
      keyword: undefined,
    }));
  });

  it('renders path, size, operator source and formatted timestamp', async () => {
    mountSection();
    await flushPromises();

    const text = tableText();
    expect(text).toContain('/reports/q4/sales.csv');
    expect(text).toContain('1.5 KB');
    expect(text).toContain(i18n.global.t('settings.resources.creatorOperator'));
    expect(text).toContain('2026-12-02 02:00:00');
    // 前端不展示内部字段
    expect(text).not.toContain('abc');
  });

  it('maps an agent creator_id to the member name', async () => {
    getAgentsMock.mockResolvedValue([{ id: 5, name: '小花' }] as never);
    listResourcesMock.mockResolvedValue({ items: [row({ creator_id: 5 })], total: 1, hasMore: false });

    mountSection();
    await flushPromises();

    expect(tableText()).toContain('小花');
  });

  it('shows the total when the backend provides it, otherwise the loaded count', async () => {
    listResourcesMock.mockResolvedValue({ items: [row()], total: 12, hasMore: true });

    mountSection();
    await flushPromises();

    expect(document.body.textContent).toContain(i18n.global.t('settings.resources.totalCount', { count: 12 }));

    listResourcesMock.mockResolvedValue({ items: [row()], total: null, hasMore: false });
    const wrapper = mountSection();
    await flushPromises();
    expect(document.body.textContent).toContain(i18n.global.t('settings.resources.loadedCount', { count: 1 }));
    wrapper.unmount();
  });

  it('copies the resource id', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    mountSection();
    await flushPromises();

    const idButton = document.body.querySelector<HTMLButtonElement>('.resources-id');
    idButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    expect(writeText).toHaveBeenCalledWith('7');
  });

  it('clears filters and reloads with empty params', async () => {
    mountSection();
    await flushPromises();
    listResourcesMock.mockClear();

    const prefixInput = document.body.querySelector<HTMLInputElement>('.resources-input');
    if (prefixInput) {
      prefixInput.value = '/reports';
      prefixInput.dispatchEvent(new Event('input'));
    }

    const resetButton = Array.from(document.body.querySelectorAll('button'))
      .find((button) => button.textContent?.trim() === i18n.global.t('settings.resources.clearFilters'));
    resetButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    // 重置是立即重载（不等 300ms 防抖），且带的是清空后的参数
    expect(listResourcesMock).toHaveBeenCalledWith(1, expect.objectContaining({ prefix: undefined }));
  });

  it('deletes after confirmation and reloads the list', async () => {
    mountSection();
    await flushPromises();
    listResourcesMock.mockClear();

    const deleteCellButton = Array.from(document.body.querySelectorAll('button'))
      .find((button) => button.textContent?.trim() === i18n.global.t('common.delete'));
    deleteCellButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    const confirmDialog = document.body.querySelector('.confirm-dialog');
    expect(confirmDialog).not.toBeNull();

    const confirmButton = Array.from(confirmDialog?.querySelectorAll('button') ?? [])
      .find((button) => button.textContent?.trim() === i18n.global.t('common.delete'));
    confirmButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    expect(deleteResourceMock).toHaveBeenCalledWith(1, 7);
    expect(listResourcesMock).toHaveBeenCalledTimes(1);
  });

  it('does not delete when the confirm dialog is cancelled', async () => {
    mountSection();
    await flushPromises();

    const deleteCellButton = Array.from(document.body.querySelectorAll('button'))
      .find((button) => button.textContent?.trim() === i18n.global.t('common.delete'));
    deleteCellButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    const confirmDialog = document.body.querySelector('.confirm-dialog');
    const cancelButton = Array.from(confirmDialog?.querySelectorAll('button') ?? [])
      .find((button) => button.textContent?.trim() === i18n.global.t('common.cancel'));
    cancelButton?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await flushPromises();

    expect(deleteResourceMock).not.toHaveBeenCalled();
  });

  it('renders the empty state and keeps the error message visible on failure', async () => {
    listResourcesMock.mockResolvedValue({ items: [], total: 0, hasMore: false });

    mountSection();
    await flushPromises();
    expect(document.body.textContent).toContain(i18n.global.t('settings.resources.empty'));

    listResourcesMock.mockRejectedValue(new Error('boom'));
    const wrapper = mountSection();
    await flushPromises();
    expect(document.body.textContent).toContain('boom');
    wrapper.unmount();
  });
});
