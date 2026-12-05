import { ref } from 'vue';
import { findTeamById, firstTeamId, loadTeams, preferredTeamId, setPreferredTeamId } from '../../teamStore';
import { loadTeamAgents, loadTeamRooms, installRuntimeActions } from '../../realtime/runtimeActions';
import { startRealtimeClient, stopRealtimeClient } from '../../realtime/wsClient';

/**
 * 手机端运行时装配：只做「拉起数据 + 订阅实时事件」，与 PC 的 App.vue 走同一套底层。
 *
 * 复用的模块（均未复制）：
 * - `../teamStore`：团队列表与「上次选的团队」；
 * - `../realtime/runtimeActions`：loadTeamAgents / loadTeamRooms / installRuntimeActions；
 * - `../realtime/wsClient`：WebSocket 客户端。
 * 这里**不**引入 PC 的 appUiState（PC 顶部栏 / 窗口控制 / 主题面板那套 UI 状态）。
 */

const teamId = ref<number | null>(null);
const ready = ref(false);
const error = ref<string | null>(null);
let bootstrapped = false;

export function useMobileRuntime() {
  async function bootstrap(): Promise<void> {
    if (bootstrapped) {
      return;
    }
    bootstrapped = true;

    try {
      await loadTeams();

      // 优先用上次选的团队；它可能已在服务端被删，落到第一个团队。
      const preferred = findTeamById(preferredTeamId.value)?.id ?? null;
      const resolvedTeamId = preferred ?? firstTeamId.value;
      if (resolvedTeamId === null) {
        throw new Error('no team available');
      }
      if (preferredTeamId.value !== resolvedTeamId) {
        setPreferredTeamId(resolvedTeamId);
      }
      teamId.value = resolvedTeamId;

      // 注册热更新重载钩子（成员/房间变更时自动重载），再首次拉取数据。
      installRuntimeActions();
      await Promise.all([
        loadTeamAgents(resolvedTeamId, { includeSpecial: true }),
        loadTeamRooms(resolvedTeamId),
      ]);

      startRealtimeClient();
      ready.value = true;
    } catch (caught) {
      bootstrapped = false;
      error.value = caught instanceof Error ? caught.message : String(caught);
      console.error('[mobile][runtime] bootstrap failed', caught);
    }
  }

  function teardown(): void {
    stopRealtimeClient();
  }

  return { teamId, ready, error, bootstrap, teardown };
}
