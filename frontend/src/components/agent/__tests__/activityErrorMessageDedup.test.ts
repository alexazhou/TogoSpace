import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import AgentActivityItem from '../AgentActivityItem.vue';
import { buildActivityView, sameDisplayText, type Translate } from '../activity/activityViewModel';
import i18n from '../../../i18n';
import type { AgentActivity } from '../../../types';

/**
 * #445 守护用例：一次失败返回只渲一句错误说明。
 *
 * 真实形状取自后端（不是编的）：`_execution_result` 令
 * `error_message = str(result["message"])`，而 `_call_spec` 失败时会给 result 补
 * `name` / `resolved_from_registry`。`resolved_from_registry` 是前端 META_KEYS 里的
 * 元信息，`name` **不是** ⇒ 前端 `resolveRawToolResult` 走「message + JSON」复合串分支，
 * 于是同一句话既在错误行、又在工具结果块里各出现一次。
 *
 * 判据按「信息点」列，不数条数：
 *  ① 同源 message 只渲一次，且业务数据不丢；
 *  ② 只做同源判重，不模糊匹配（不同文本两段都要在）；
 *  ③ 成功路径不受影响（没有 error_message 时 message 仍随结果展示）；
 *  ④ 多条活动互不串扰；
 *  ⑤ 归一化比较只吸收 ANSI / 首尾空白，不吸收内容差异。
 */
const ERROR_TEXT = "kind 只支持 openapi / graphql，收到 'mcp'（MCP 服务请走 console `mcp` 命令）。";

function activity(overrides: Partial<AgentActivity> = {}): AgentActivity {
  return {
    id: 1,
    agent_id: 8,
    team_id: 2,
    activity_type: 'tool_call',
    status: 'failed',
    title: '',
    detail: 'list_mcp_servers',
    started_at: '2026-12-03 00:51:00.000000',
    duration_ms: 30,
    error_message: ERROR_TEXT,
    metadata: {
      tool_name: 'list_mcp_servers',
      tool_arguments: { name_or_target: 'chrome_devtools' },
      tool_result: {
        success: false,
        error_code: 'mcp_invalid_kind',
        message: ERROR_TEXT,
        resolved_from_registry: true,
        name: 'chrome_devtools',
      },
    },
    ...overrides,
  } as unknown as AgentActivity;
}

function mountItem(item: AgentActivity) {
  return mount(AgentActivityItem, {
    props: { activity: item },
    global: { plugins: [i18n] },
  });
}

function occurrences(haystack: string, needle: string): number {
  return haystack.split(needle).length - 1;
}

describe('#445 失败活动的错误消息去重', () => {
  it('同源的 message + 业务字段：整卡只出现一次错误说明，业务数据照旧显示', () => {
    const wrapper = mountItem(activity());
    const text = wrapper.text();

    expect(occurrences(text, ERROR_TEXT)).toBe(1);
    // 错误以独立错误行呈现（不是把 message 从结果块里删掉了事）
    expect(wrapper.find('.agent-activity-item__error').text()).toBe(ERROR_TEXT);
    // 业务字段仍在工具结果块里
    expect(wrapper.find('.agent-activity-item__tool-result').text()).toContain('"name": "chrome_devtools"');
  });

  it('只判同源：tool_result.message 与 error_message 不同文本时两段都要在（不误吞）', () => {
    const otherResultMessage = '上游返回：连接被拒绝';
    const wrapper = mountItem(activity({
      metadata: {
        tool_name: 'list_mcp_servers',
        tool_result: { success: false, message: otherResultMessage, name: 'chrome_devtools' },
      },
    }));
    const text = wrapper.text();

    expect(occurrences(text, ERROR_TEXT)).toBe(1);
    expect(occurrences(text, otherResultMessage)).toBe(1);
  });

  it('成功路径不变：没有 error_message 时 message 仍随工具结果展示', () => {
    const wrapper = mountItem(activity({
      status: 'succeeded',
      error_message: null,
      metadata: {
        tool_name: 'list_mcp_servers',
        tool_result: { success: true, message: '已列出 33 个工具', count: 33 },
      },
    }));
    const text = wrapper.text();

    expect(occurrences(text, '已列出 33 个工具')).toBe(1);
    expect(text).toContain('"count": 33');
    expect(wrapper.find('.agent-activity-item__error').exists()).toBe(false);
  });

  it('多条活动互不串扰：各自的 error_message 只在自己的卡片里出现一次', () => {
    const first = mountItem(activity({ id: 1 }));
    const second = mountItem(activity({
      id: 2,
      error_message: '第二个错误',
      metadata: {
        tool_name: 'list_mcp_servers',
        tool_result: { success: false, message: '第二个错误', name: 'context7' },
      },
    }));

    expect(occurrences(first.text(), ERROR_TEXT)).toBe(1);
    expect(occurrences(first.text(), '第二个错误')).toBe(0);
    expect(occurrences(second.text(), '第二个错误')).toBe(1);
    expect(occurrences(second.text(), ERROR_TEXT)).toBe(0);
  });

  it('归一化只吸收 ANSI 与首尾空白，不吸收内容差异', () => {
    const ansi = '\u001b[31mkind 只支持 openapi / graphql\u001b[0m  ';
    expect(sameDisplayText(ansi, 'kind 只支持 openapi / graphql')).toBe(true);
    expect(sameDisplayText('kind 只支持 openapi', 'kind 只支持 openapi / graphql')).toBe(false);
    // 空串不算同源（否则 error_message 为空时会把 message 整段吞掉）
    expect(sameDisplayText('', '')).toBe(false);
    expect(sameDisplayText('   ', null)).toBe(false);
  });

  it('view-model 层：toolResult 只剩业务数据，error_message 交给独立错误行', () => {
    const t: Translate = (key, named) => (named ? `${key}|${JSON.stringify(named)}` : key);
    const view = buildActivityView({
      activity: activity(),
      t,
      resolveTaskRoomName: (teamId, roomId) => `room-${teamId}-${roomId}`,
    });

    expect(view.toolResult).not.toContain(ERROR_TEXT);
    expect(view.toolResult).toContain('"name": "chrome_devtools"');
    expect(view.showErrorMessage).toBe(true);
  });
});
