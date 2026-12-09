import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createI18n } from 'vue-i18n';
import zhCN from '../../locales/zh-CN.json';
import en from '../../locales/en.json';
import type { McpServerEntry } from '../../api';

/**
 * #512 P2-2：「MCP 服务」面板（对齐 PC `McpServersSection.vue` + `McpServerEditorDialog`）。
 *
 * 这一屏与「模型服务」相反：**即时保存**，没有整份配置那一层。判据因此压在
 * 「每个动作各自打对了哪个接口、参数对不对」：
 * - 启停 → `setMcpServerEnabled(name, next)`（不是 saveMcpServer）；
 * - 删除 → `deleteMcpServer(name)`；
 * - 新增 → `overwrite:false`，编辑 → `overwrite:true`（写反会静默覆盖别人的登记）；
 * - `kind !== 'mcp'` 时 `protocol` 必须传 `null`（后端会拒非空 protocol）。
 *
 * 凭证是这一屏最敏感的地方：默认只显示掩码，勾「显示完整凭证值」才出原文。
 * 所以既断言「默认看不到原文」，也断言「勾上能看到」—— 只测一边都可能漏（掩码失效 / 勾了没用）。
 */

const listMcpServers = vi.fn();
const saveMcpServer = vi.fn();
const deleteMcpServer = vi.fn();
const setMcpServerEnabled = vi.fn();

vi.mock('../../api', () => ({
  listMcpServers: (...args: unknown[]) => listMcpServers(...args),
  saveMcpServer: (...args: unknown[]) => saveMcpServer(...args),
  deleteMcpServer: (...args: unknown[]) => deleteMcpServer(...args),
  setMcpServerEnabled: (...args: unknown[]) => setMcpServerEnabled(...args),
}));

const McpServersPanel = (await import('../components/settings/panels/McpServersPanel.vue')).default;

function makeI18n() {
  return createI18n({
    legacy: false,
    locale: 'zh-CN',
    fallbackLocale: 'zh-CN',
    messages: { 'zh-CN': zhCN, en },
  });
}

function mountPanel() {
  return mount(McpServersPanel, { global: { plugins: [makeI18n()] } });
}

function entry(overrides: Partial<McpServerEntry> = {}): McpServerEntry {
  return {
    name: 'fs-tools',
    kind: 'mcp',
    protocol: 'streamable_http',
    target: 'https://example.com/mcp',
    note: '文件工具',
    config: { headers: { Authorization: 'Bearer sk-very-secret-token' } },
    enable: true,
    ...overrides,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  listMcpServers.mockResolvedValue([entry()]);
  saveMcpServer.mockResolvedValue(entry());
  deleteMcpServer.mockResolvedValue({ deleted: 'fs-tools' });
  setMcpServerEnabled.mockResolvedValue(entry());
});

describe('#512 设置面板 · MCP 服务（列表与凭据显示）', () => {
  it('列表渲染名称、类型说明标签、连接目标（不裸显 kind/protocol 值）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    const text = wrapper.text();
    expect(text).toContain('fs-tools');
    expect(text).toContain('https://example.com/mcp');
    expect(text).toContain(zhCN.settings.mcpServers.mcpServersKindMcp);
    expect(text).toContain(zhCN.settings.mcpServers.mcpServersProtocolStreamable);
    // 说明标签之外不该再裸出现 kind 原始值
    expect(wrapper.findAll('.mx-panel-line__note').some((n) => n.text() === 'mcp')).toBe(false);
    // 反向断言（防假绿）：加载骨架必须已经消失
    expect(text).not.toContain(zhCN.settings.thirdParty.loading);
  });

  it('凭据默认不在列表裸显；进子菜单默认密码掩码，打开「显示完整凭证值」后明文可见', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.text()).not.toContain('Bearer sk-very-secret-token');

    await wrapper.get('[data-test="edit-fs-tools"]').trigger('click');
    await flushPromises();

    const valueInputs = wrapper.findAll('.mx-mcp-cred-row input');
    expect((valueInputs[1].element as HTMLInputElement).type).toBe('password');

    await wrapper.get('[data-test="show-full-credentials"]').trigger('click');
    await flushPromises();
    expect((valueInputs[1].element as HTMLInputElement).type).toBe('text');
  });

  it('空列表显示空态而不是白屏', async () => {
    listMcpServers.mockResolvedValue([]);
    const wrapper = mountPanel();
    await flushPromises();
    expect(wrapper.text()).toContain(zhCN.settings.mcpServers.mcpServersEmpty);
  });

  it('加载失败给重试入口', async () => {
    listMcpServers.mockRejectedValue(new Error('boom'));
    const wrapper = mountPanel();
    await flushPromises();

    expect(wrapper.text()).toContain(zhCN.settings.mcpServers.mcpServersLoadFailed);
    listMcpServers.mockResolvedValue([entry()]);
    const retry = wrapper.findAll('button').find((b) => b.text() === zhCN.settings.feedback.retry);
    expect(retry).toBeTruthy();
    await retry!.trigger('click');
    await flushPromises();
    expect(wrapper.text()).toContain('fs-tools');
  });
});

describe('#512 设置面板 · MCP 服务（即时保存的动作）', () => {
  it('启停走 setMcpServerEnabled(name, next) 并重新拉列表（不走 saveMcpServer）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="enable-toggle-fs-tools"]').trigger('click');
    await flushPromises();

    expect(setMcpServerEnabled).toHaveBeenCalledWith('fs-tools', false);
    expect(saveMcpServer).not.toHaveBeenCalled();
    expect(listMcpServers).toHaveBeenCalledTimes(2);
  });

  it('删除要内联确认（确认前不删，确认后才删）', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="edit-fs-tools"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="delete-fs-tools"]').trigger('click');
    await flushPromises();
    // 未确认：不删，且把「删哪个」写出来了
    expect(deleteMcpServer).not.toHaveBeenCalled();
    expect(wrapper.text()).toContain('fs-tools');

    await wrapper.get('[data-test="delete-confirm"]').trigger('click');
    await flushPromises();
    expect(deleteMcpServer).toHaveBeenCalledWith('fs-tools');
    expect(listMcpServers).toHaveBeenCalledTimes(2);
  });
});

describe('#512 设置面板 · MCP 服务（编辑器）', () => {
  it('新增：名称/目标必填，overwrite=false，config 组装成 {headers:{...}}', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="add-server"]').trigger('click');
    await flushPromises();

    // 必填未填时保存按钮禁用
    expect(wrapper.get('[data-test="form-save"]').attributes('disabled')).toBeDefined();

    await wrapper.get('[data-test="form-name"]').setValue('new-server');
    await wrapper.get('[data-test="form-target"]').setValue('https://new.example.com/mcp');
    await wrapper.get('[data-test="add-credential"]').trigger('click');
    const rows = wrapper.findAll('.mx-mcp-cred-row input');
    await rows[0].setValue('X-Api-Key');
    await rows[1].setValue('k-1');

    await wrapper.get('[data-test="form-save"]').trigger('click');
    await flushPromises();

    expect(saveMcpServer).toHaveBeenCalledTimes(1);
    const payload = saveMcpServer.mock.calls[0][0] as Record<string, unknown>;
    expect(payload.name).toBe('new-server');
    expect(payload.kind).toBe('mcp');
    expect(payload.protocol).toBe('streamable_http');
    expect(payload.overwrite).toBe(false);
    expect(payload.config).toEqual({ headers: { 'X-Api-Key': 'k-1' } });
  });

  it('stdio 传输：凭证层切成环境变量 env', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="add-server"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="form-protocol"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="protocol-option-stdio"]').trigger('click');
    await flushPromises();

    expect(wrapper.text()).toContain(zhCN.settings.mcpServers.mcpServersEnvTitle);

    await wrapper.get('[data-test="form-name"]').setValue('local-fs');
    await wrapper.get('[data-test="form-target"]').setValue('npx -y server-filesystem /tmp');
    await wrapper.get('[data-test="add-credential"]').trigger('click');
    const rows = wrapper.findAll('.mx-mcp-cred-row input');
    await rows[0].setValue('API_KEY');
    await rows[1].setValue('v123');

    await wrapper.get('[data-test="form-save"]').trigger('click');
    await flushPromises();

    const payload = saveMcpServer.mock.calls[0][0] as Record<string, unknown>;
    expect(payload.protocol).toBe('stdio');
    expect(payload.config).toEqual({ env: { API_KEY: 'v123' } });
  });

  it('编辑：名称只读、overwrite=true；kind 非 mcp 时 protocol 传 null', async () => {
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="edit-fs-tools"]').trigger('click');
    await flushPromises();

    const nameInput = wrapper.get('[data-test="form-name"]').element as HTMLInputElement;
    expect(nameInput.readOnly).toBe(true);

    // 切成 openapi → 协议选择器消失（protocol 不再有意义）
    await wrapper.get('[data-test="form-kind"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="kind-option-openapi"]').trigger('click');
    await flushPromises();
    expect(wrapper.find('[data-test="form-protocol"]').exists()).toBe(false);

    await wrapper.get('[data-test="form-save"]').trigger('click');
    await flushPromises();

    const payload = saveMcpServer.mock.calls[0][0] as Record<string, unknown>;
    expect(payload.kind).toBe('openapi');
    expect(payload.protocol).toBeNull();
    expect(payload.overwrite).toBe(true);
  });

  it('保存失败不静默：错误往外抛，且留在表单里不丢用户输入', async () => {
    saveMcpServer.mockRejectedValue(new Error('name exists'));
    const wrapper = mountPanel();
    await flushPromises();

    await wrapper.get('[data-test="add-server"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="form-name"]').setValue('dup');
    await wrapper.get('[data-test="form-target"]').setValue('https://x.example.com/mcp');
    await wrapper.get('[data-test="form-save"]').trigger('click');
    await flushPromises();

    const events = wrapper.emitted('notify') ?? [];
    expect(events.some((args) => String(args[1] ?? '') === 'error')).toBe(true);
    // 仍停在表单，输入还在
    const name = wrapper.get('[data-test="form-name"]').element as HTMLInputElement;
    expect(name.value).toBe('dup');
  });
});
