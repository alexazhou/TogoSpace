import { beforeEach, describe, expect, it, vi } from 'vitest';
import zhCN from '../../locales/zh-CN.json';

/**
 * 手机端 token 登录的判据（#488 四条交付标准一一对应）。
 * 只 mock「外部世界」（后端状态接口、受保护接口、WS），authStore / appUiState / i18n 用真的，
 * 这样「token 存哪里、刷新是否还在」是被真实验证的，不是断言 mock 自己。
 */
const getSystemStatus = vi.fn();
const loadTeams = vi.fn();

vi.mock('../../api', () => ({
  getSystemStatus: (...args: unknown[]) => getSystemStatus(...args),
}));
vi.mock('../../teamStore', () => ({
  loadTeams: (...args: unknown[]) => loadTeams(...args),
}));
vi.mock('../../realtime/wsClient', () => ({
  startRealtimeClient: vi.fn(),
  stopRealtimeClient: vi.fn(),
}));

/** 每个用例重新加载模块，拿到干净的模块级状态（authRequired / authenticated / restored）。 */
async function freshAuth() {
  vi.resetModules();
  const authStore = await import('../../authStore');
  authStore.clearToken();
  const appUiState = await import('../../appUiState');
  appUiState.showTokenDialog.value = false;
  appUiState.authEnabled.value = false;
  const mod = await import('../composables/useMobileAuth');
  return { ...mod.useMobileAuth(), authStore, appUiState };
}

const authError = () => new Error('Auth required');

beforeEach(() => {
  getSystemStatus.mockReset();
  loadTeams.mockReset();
});

describe('mobile token 登录', () => {
  it('标准 4：auth.enabled=false 的实例不被强制登录，且不显示登录页', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: false });
    const auth = await freshAuth();

    await auth.restore();

    expect(auth.authRequired.value).toBe(false);
    expect(auth.authenticated.value).toBe(true);
    expect(auth.message.value).toBe('');
    // 未鉴权环境不该去打受保护接口
    expect(loadTeams).not.toHaveBeenCalled();
  });

  it('标准 1（前半）：auth.enabled=true 且没有 token 时停在登录页', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    const auth = await freshAuth();

    await auth.restore();

    expect(auth.authRequired.value).toBe(true);
    expect(auth.authenticated.value).toBe(false);
    expect(auth.checking.value).toBe(false);
    expect(auth.message.value).toBe('');
  });

  it('标准 1（后半）：输入正确 token → 通过并落下登录态', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    loadTeams.mockResolvedValue(undefined);
    const auth = await freshAuth();
    await auth.restore();

    const ok = await auth.submitToken('  11111111-2222-3333-4444-555555555555  ');

    expect(ok).toBe(true);
    expect(auth.authenticated.value).toBe(true);
    expect(auth.busy.value).toBe(false);
    // 真实落盘（authStore → localStorage）：这就是「刷新不用重输」的依据
    expect(auth.authStore.getToken()).toBe('11111111-2222-3333-4444-555555555555');
    expect(auth.authStore.getToken()).toBe('11111111-2222-3333-4444-555555555555'.trim());
  });

  it('标准 2：已存 token 时启动直接通过，不需要再输', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    loadTeams.mockResolvedValue(undefined);
    const auth = await freshAuth();
    auth.authStore.setToken('stored-token');

    await auth.restore();

    expect(loadTeams).toHaveBeenCalledTimes(1);
    expect(auth.authenticated.value).toBe(true);
    expect(auth.message.value).toBe('');
  });

  it('标准 3：token 无效 → 看得懂的提示 + 清掉坏 token（可重输）', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    loadTeams.mockRejectedValue(authError());
    const auth = await freshAuth();
    await auth.restore();

    const ok = await auth.submitToken('bad-token');

    expect(ok).toBe(false);
    expect(auth.authenticated.value).toBe(false);
    expect(auth.message.value).toBe(zhCN.auth.tokenError);
    expect(auth.authStore.getToken()).toBeNull();
  });

  it('标准 3：存着的 token 已失效 → 启动即退回登录页并提示', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    loadTeams.mockRejectedValue(authError());
    const auth = await freshAuth();
    auth.authStore.setToken('expired-token');

    await auth.restore();

    expect(auth.authenticated.value).toBe(false);
    expect(auth.message.value).toBe(zhCN.auth.tokenError);
    expect(auth.authStore.getToken()).toBeNull();
  });

  it('标准 3：空 token 提交给出「请输入 Token」而不是静默', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    const auth = await freshAuth();
    await auth.restore();

    const ok = await auth.submitToken('   ');

    expect(ok).toBe(false);
    expect(auth.message.value).toBe(zhCN.auth.tokenRequired);
    expect(loadTeams).not.toHaveBeenCalled();
  });

  it('标准 3：会话中途 token 失效（api 层置 showTokenDialog）→ 退回登录页并提示', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    loadTeams.mockResolvedValue(undefined);
    const auth = await freshAuth();
    await auth.restore();
    await auth.submitToken('good-token');
    auth.watchAuthExpiry();

    // 模拟业务请求在会话中撞 401
    auth.appUiState.showTokenDialog.value = true;
    await Promise.resolve();
    await Promise.resolve();

    expect(auth.authenticated.value).toBe(false);
    expect(auth.message.value).toBe(zhCN.auth.tokenError);
  });

  it('连不上后端时给可读的失败提示（不白屏、不误判为 token 错）', async () => {
    getSystemStatus.mockRejectedValue(new Error('Backend unavailable'));
    const auth = await freshAuth();

    await auth.restore();

    expect(auth.authenticated.value).toBe(false);
    expect(auth.message.value).toBe(zhCN.error.cannotConnectTitle);
    expect(auth.message.value).not.toBe(zhCN.auth.tokenError);
  });

  // 回归（李哥打回项 P6）：网络失败 ≠ token 失效，不能把人静默登出。
  // 手机上最常见的启动场景就是唤醒瞬间没网/切 Wi-Fi/后端刚起，误清 token 等于要用户
  // 去托盘重新复制 36 位再手输一遍，直接违反标准 2「下次打开仍是登录态（token 失效或错误时除外）」。
  it('标准 2（P6）：启动时受保护接口网络失败 → 保留本地有效 token，不清', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    const auth = await freshAuth();
    auth.authStore.setToken('valid-token-488');
    loadTeams.mockRejectedValue(new Error('Failed to fetch'));

    await auth.restore();

    expect(auth.message.value).toBe(zhCN.error.cannotConnectTitle);
    expect(auth.authenticated.value).toBe(false);
    // 关键断言：本地 token 必须还在
    expect(auth.authStore.getToken()).toBe('valid-token-488');
  });

  it('标准 2（P6）：提交 token 时网络失败 → 保留用户输入，不白清', async () => {
    getSystemStatus.mockResolvedValue({ auth_enabled: true });
    const auth = await freshAuth();
    loadTeams.mockRejectedValue(new Error('Failed to fetch'));

    const ok = await auth.submitToken('typed-token-488');

    expect(ok).toBe(false);
    expect(auth.message.value).toBe(zhCN.error.cannotConnectTitle);
    expect(auth.authStore.getToken()).toBe('typed-token-488');
  });
});
