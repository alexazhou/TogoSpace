import { ref, watch } from 'vue';
import { getSystemStatus } from '../../api';
import { clearToken, getToken, setToken } from '../../authStore';
import { authEnabled, showTokenDialog } from '../../appUiState';
import { t } from '../../i18n';
import { loadTeams } from '../../teamStore';
import { stopRealtimeClient } from '../../realtime/wsClient';

/**
 * 手机端 token 登录（#488）。
 *
 * 复用的都是既有模块，不复制：`authStore`（token 存取，与 PC 同一个 localStorage 键）、
 * `api`（getSystemStatus 判断实例是否开鉴权）、`teamStore.loadTeams`（拿真实数据顺便验 token）、
 * `appUiState` 的 `authEnabled` / `showTokenDialog`（PC 的 401 信号，这里只读不改）。
 *
 * 四条交付标准对应的实现：
 * 1. 能登录 —— `submitToken()`：写入 token → 用 `loadTeams()` 真打一次受保护接口。
 * 2. 能保持 —— token 存在 localStorage（`teamstore` 同一个键），刷新后 `restore()` 直接验一遍。
 * 3. 能恢复 —— 错误/失效都落到 `message`（用 i18n 的 auth.* 文案），页面停在登录表单可重输；
 *    会话中途 token 失效时，api 层会置 `showTokenDialog=true`，这里监听它退回登录态。
 * 4. 不误伤 —— `auth_enabled=false` 时直接 `authenticated=true`，不显示登录页。
 */

// 实例是否需要 token（来自 /system/status.json，该接口本身免鉴权）
const authRequired = ref(false);
// 是否已通过（或无需）鉴权
const authenticated = ref(false);
// 启动时正在判定身份（用于显示加载态，避免首帧闪登录页）
const checking = ref(true);
// 提交/校验中
const busy = ref(false);
// 给用户看的提示（失败原因），空串表示无错误
const message = ref('');

let restored = false;

// api 层对 401 抛的就是 `new Error('Auth required')`（见 api/client.ts）——只有这一种
// 才是「token 本身错/失效」。其余（断网、超时、5xx）都不是 token 的错，不能据此清理本地 token，
// 否则手机上休眠唤醒/切网/后端刚起这几种最常见的启动场景会把人静默登出。
function isAuthError(error: unknown): boolean {
  return error instanceof Error && error.message === 'Auth required';
}

function readableAuthError(error: unknown): string {
  return isAuthError(error) ? t('auth.tokenError') : t('error.cannotConnectTitle');
}

async function verifyToken(token: string): Promise<boolean> {
  setToken(token);
  try {
    // 用真实受保护接口验证：token 无效时这里是 401 → 抛 'Auth required'
    await loadTeams();
    authenticated.value = true;
    message.value = '';
    return true;
  } catch (error) {
    authenticated.value = false;
    message.value = readableAuthError(error);
    // 只有「后端明确说这个 token 不行」才清；网络类失败保留，等下次启动/重试再用
    if (isAuthError(error)) {
      clearToken();
    }
    return false;
  }
}

export function useMobileAuth() {
  /** 启动判定：读实例鉴权开关 → 决定是否需要 token → 有则用已存 token 试一次。 */
  async function restore(): Promise<void> {
    if (restored) {
      return;
    }
    restored = true;
    checking.value = true;
    message.value = '';

    let status;
    try {
      status = await getSystemStatus();
    } catch {
      // 连不上后端不是鉴权问题：停在登录页会误导用户，这里给可重试的错误提示。
      checking.value = false;
      message.value = t('error.cannotConnectTitle');
      return;
    }

    authRequired.value = status.auth_enabled ?? false;
    // 与 PC 共用同一个 authEnabled（wsClient 靠它决定是否发送认证消息）
    authEnabled.value = authRequired.value;

    if (!authRequired.value) {
      // 无鉴权实例：不该被强制登录
      authenticated.value = true;
      checking.value = false;
      return;
    }

    const stored = getToken();
    if (!stored) {
      checking.value = false;
      return;
    }

    // 失败时的 token 清理在 verifyToken 里按错误类型做了：token 错→清；网络失败→保留
    await verifyToken(stored);
    checking.value = false;
  }

  /** 连不上后端时的重试：重新判定实例鉴权状态。 */
  async function retry(): Promise<void> {
    restored = false;
    await restore();
  }

  /** 提交用户输入的 token。 */
  async function submitToken(raw: string): Promise<boolean> {
    const token = raw.trim();
    if (!token) {
      message.value = t('auth.tokenRequired');
      return false;
    }

    busy.value = true;
    // 同上：token 错由 verifyToken 清；连不上后端时保留用户刚输入的值，不白让他重打一遍
    const ok = await verifyToken(token);
    busy.value = false;
    return ok;
  }

  function signOut(): void {
    clearToken();
    authenticated.value = false;
    message.value = '';
    stopRealtimeClient();
  }

  /**
   * 会话中途 token 失效：api 层置 showTokenDialog（PC 用弹窗，手机端没有那个弹窗），
   * 这里把它翻译成「退回登录页 + 提示」。
   */
  function watchAuthExpiry(): void {
    watch(showTokenDialog, (visible) => {
      if (!visible || busy.value || !authRequired.value) {
        return;
      }
      authenticated.value = false;
      message.value = t('auth.tokenError');
    });
  }

  return {
    authRequired,
    authenticated,
    checking,
    busy,
    message,
    restore,
    retry,
    submitToken,
    signOut,
    watchAuthExpiry,
  };
}
