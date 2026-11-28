import { describe, expect, it } from 'vitest';
import { META_KEYS, buildActivityView, type Translate } from '../activity/activityViewModel';
import type { AgentActivity } from '../../../types';

// #213 ③ S-2② 判据：view-model 对 9 种 Activity 类型的字段映射逐项单测。
// 与 activityStyleHitSet.test.ts 的分工（原 activityDomEquivalence 整树等价快照已按计划删除）：
//   - 那个判「样式命中集是否变少」（结构计数，黑盒）
//   - 这个判「字段映射本身是否正确」（白盒，DOM 看不出来的中间量也能断言）
// 9 种类型：llm_infer / tool_call / compact / agent_state / reasoning / chat_reply /
//           message_received / task_received / unknown

// 用「原样回显 key」的假 t，避免断言依赖文案；带参数时回显 `key|参数`
const t: Translate = (key, named) => (named ? `${key}|${JSON.stringify(named)}` : key);
const resolveTaskRoomName = (teamId: number, taskRoomId: number) => `room-${teamId}-${taskRoomId}`;

function act(overrides: Partial<AgentActivity>): AgentActivity {
  return {
    id: 1,
    team_id: 1,
    agent_id: 1,
    activity_type: 'unknown',
    status: 'succeeded',
    detail: '',
    started_at: '2026-05-08T00:00:00Z',
    duration_ms: 100,
    error_message: null,
    metadata: {},
    ...overrides,
  } as unknown as AgentActivity;
}

function view(overrides: Partial<AgentActivity>) {
  return buildActivityView({ activity: act(overrides), t, resolveTaskRoomName });
}

describe('#213 ③ view-model：9 种 Activity 类型的字段映射', () => {
  it('llm_infer：只要 llm_infer 才显示 model 芯片，且 title 走 llmInfer 文案', () => {
    const v = view({ activity_type: 'llm_infer', detail: 'think', metadata: { model: 'gpt-x' } });
    expect(v.title).toBe('agent.activityType.llmInfer');
    expect(v.model).toBe('gpt-x');
    expect(v.showModelInLlmInfer).toBe(true);
    expect(v.showModelOutsideLlmInfer).toBe(false);
    expect(v.showToolName).toBe(false);
    expect(v.toolResult).toBe('');
  });

  it('llm_infer 失败 + RETRYING：retryText 带 attempt/max，失败态不出摘要', () => {
    const v = view({
      activity_type: 'llm_infer',
      status: 'failed',
      metadata: { request_state: 'RETRYING', retry_attempt: 2, retry_max_attempts: 3 },
    });
    expect(v.retryText).toBe('agent.retryingProgress|{"attempt":2,"max":3}');
    expect(v.summary).toBe('');
    expect(v.stateSymbol).toBe('×');
  });

  it('tool_call（execute_bash）：命令/输出/退出码 + bash 展开标记', () => {
    const v = view({
      activity_type: 'tool_call',
      detail: 'execute_bash',
      metadata: {
        tool_name: 'execute_bash',
        command: 'ls',
        tool_arguments: { command: 'ls', description: 'list' },
        tool_result: { stdout: 'a\n', stderr: 'b\n', exit_code: 2 },
      },
    });
    expect(v.toolName).toBe('execute_bash');
    expect(v.executeBashResult).toBe(true);
    expect(v.executeBashCommand).toBe('$ ls');
    expect(v.stdout).toBe('a');
    expect(v.stderr).toBe('b');
    expect(v.exitCode).toBe('return_code=2');
    expect(v.expandedContent).toBe(true);
    expect(v.summaryIsCode).toBe(true);
  });

  it('tool_call（send_chat_msg）：消息体展开 + 房间前缀，且不出工具名芯片', () => {
    const v = view({
      activity_type: 'tool_call',
      detail: 'send_chat_msg',
      metadata: { tool_name: 'send_chat_msg', tool_arguments: { room_name: 'dev', msg: 'hi' } },
    });
    expect(v.expandedMessage).toBe(true);
    expect(v.sendChatMsgContent).toBe('hi');
    expect(v.sendMessagePrefix).toBe('agent.sendToRoomPrefix|{"room":"dev"}');
    expect(v.showToolName).toBe(false);
    expect(v.showErrorMessage).toBe(false);
  });

  it('tool_call（通用工具）：出工具名芯片 + 参数 + 结果，且 metadataToolName 芯片不重复显示', () => {
    const v = view({
      activity_type: 'tool_call',
      detail: 'read_file',
      metadata: { tool_name: 'read_file', tool_arguments: { file_path: '/tmp/a' }, tool_result: 'content' },
    });
    expect(v.showToolName).toBe(true);
    // 假 t 原样回显 key ⇒ displayToolName 判定「无翻译」并回退到原始工具名
    expect(v.displayToolName).toBe('read_file');
    expect(v.toolArguments).toBe('/tmp/a');
    expect(v.showToolArguments).toBe(true);
    expect(v.toolResult).toBe('content');
    expect(v.showMetadataToolName).toBe(false); // tool_call 下不再显示 metadataToolName 芯片
  });

  it('compact：title 走 compact 文案；失败时不出摘要', () => {
    const ok = view({ activity_type: 'compact', detail: 'x' });
    expect(ok.title).toBe('agent.activityType.compact');
    expect(ok.summary).toBe('x');
    const failed = view({ activity_type: 'compact', status: 'failed', detail: 'x', error_message: 'bad' });
    expect(failed.summary).toBe('');
    expect(failed.showErrorMessage).toBe(true);
  });

  it('agent_state：ACTIVE/IDLE 走专门文案且不出摘要，其他 detail 保留摘要', () => {
    const active = view({ activity_type: 'agent_state', detail: 'ACTIVE', status: 'started' });
    expect(active.title).toBe('agent.activityType.startActivity');
    expect(active.summary).toBe('');
    expect(active.stateSymbol).toBe('●');

    const idle = view({ activity_type: 'agent_state', detail: 'idle' });
    expect(idle.title).toBe('agent.activityType.stopAction');

    const other = view({ activity_type: 'agent_state', detail: 'PAUSED' });
    expect(other.title).toBe('agent.activityType.agentState');
    expect(other.summary).toBe('PAUSED');
  });

  it('reasoning：正文进 reasoningContent，不进摘要、不出 inlineTitle', () => {
    const v = view({ activity_type: 'reasoning', detail: 'a\nb\nc\nd' });
    expect(v.reasoningContent).toBe('a\nb\nc\nd');
    expect(v.summary).toBe('');
    expect(v.inlineTitle).toBe(false);
  });

  it('chat_reply：正文进 chatReplyContent（Markdown 块），摘要为空', () => {
    const v = view({ activity_type: 'chat_reply', detail: 'hello\nworld' });
    expect(v.chatReplyContent).toBe('hello\nworld');
    expect(v.chatReplyIsLong).toBe(false);
    expect(v.summary).toBe('');
    expect(v.showReceivedMessages).toBe(false);
  });

  it('message_received：消息列表 + 任务房间标签，showReceivedMessages 为真', () => {
    const v = view({
      activity_type: 'message_received',
      metadata: { messages: [{ sender: 'alice', content: 'hi' }], task_room_id: 9 },
    });
    expect(v.receivedMessages).toEqual([{ sender: 'alice', content: 'hi' }]);
    expect(v.showReceivedMessages).toBe(true);
    expect(v.taskRoomLabel).toBe('agent.finishActionRoomLabel|{"room":"room-1-9"}');
  });

  it('message_received 无消息：showReceivedMessages 为假', () => {
    const v = view({ activity_type: 'message_received', metadata: {} });
    expect(v.receivedMessages).toEqual([]);
    expect(v.showReceivedMessages).toBe(false);
    expect(v.taskRoomLabel).toBe('');
  });

  it('task_received：detail 进 taskTitle，摘要为空', () => {
    const v = view({ activity_type: 'task_received', detail: '修复登录问题' });
    expect(v.title).toBe('agent.activityType.taskReceived');
    expect(v.taskTitle).toBe('修复登录问题');
    expect(v.summary).toBe('');
  });

  it('unknown：title 回退 unknown 文案，摘要回显 detail', () => {
    const v = view({ activity_type: 'unknown', detail: 'something odd' });
    expect(v.title).toBe('agent.activityType.unknown');
    expect(v.summary).toBe('something odd');
  });

  it('非 llm_infer 类型也显示 model 芯片（showModelOutsideLlmInfer）', () => {
    const v = view({ activity_type: 'compact', detail: 'x', metadata: { model: 'm1' } });
    expect(v.model).toBe('m1');
    expect(v.showModelOutsideLlmInfer).toBe(true);
    expect(v.showModelInLlmInfer).toBe(false);
  });

  it('displayToolName：有翻译用翻译，无翻译回退原始工具名', () => {
    const translated: Translate = (key, named) =>
      key === 'agent.toolNames.read_file' ? '读取文件' : (named ? `${key}|${JSON.stringify(named)}` : key);
    const base = act({
      activity_type: 'tool_call',
      detail: 'read_file',
      metadata: { tool_name: 'read_file', tool_arguments: { file_path: '/tmp/a' } },
    });
    expect(buildActivityView({ activity: base, t: translated, resolveTaskRoomName }).displayToolName).toBe('读取文件');
    expect(buildActivityView({ activity: base, t, resolveTaskRoomName }).displayToolName).toBe('read_file');
  });

  it('exec_env=container：出容器徽标；宿主态不出', () => {
    const container = view({
      activity_type: 'tool_call',
      detail: 'execute_bash',
      metadata: { tool_name: 'execute_bash', exec_env: 'container', container_name: 'az-box' },
    });
    expect(container.execEnvBadge).toBe('az-box');
    expect(container.execEnvBadgeTitle).toBe('agent.execEnv.container · az-box');

    const host = view({ activity_type: 'tool_call', detail: 'execute_bash', metadata: { tool_name: 'execute_bash' } });
    expect(host.execEnvBadge).toBe('');
    expect(host.execEnvBadgeTitle).toBe('');
  });

  it('超长 tool_result / tool_arguments / stdout 在进 DOM 前截断', () => {
    const bigBase64 = 'A'.repeat(10_000);
    const imgView = view({
      activity_type: 'tool_call',
      detail: 'read_image',
      metadata: {
        tool_name: 'read_image',
        tool_arguments: { path: 'x'.repeat(1_200) },
        tool_result: { base64: bigBase64 },
      },
    });
    expect(imgView.toolResult.length).toBeLessThan(2_100);
    expect(imgView.toolResult).toContain('已截断');
    expect(imgView.toolArguments.length).toBeLessThanOrEqual(501);
    expect(imgView.toolArguments.endsWith('…')).toBe(true);

    const bashView = view({
      activity_type: 'tool_call',
      detail: 'execute_bash',
      metadata: {
        tool_name: 'execute_bash',
        tool_result: { stdout: 'B'.repeat(5_000) },
      },
    });
    expect(bashView.stdout.length).toBeLessThan(2_100);
    expect(bashView.stdout).toContain('已截断');
  });
});

// #376 模块 3：`resolveRawToolResult` 的「正文优先 + message 不遮蔽业务数据」。
//
// 治的失效形态（Operator 截图那条）：`{message: "共 3 个任务", tasks: [...]}` 只显示
// summary 那句，`tasks` 被 `[message, content, text].find(Boolean)` 悄悄吞掉——
// 卡片上看着"成功了但没内容"，而且**没有任何报错**，只能靠人盯。
describe('#376 模块 3：工具结果预览（正文优先 / message 不遮蔽数据）', () => {
  function toolView(toolName: string, toolResult: unknown) {
    return view({
      activity_type: 'tool_call',
      detail: toolName,
      metadata: { tool_name: toolName, tool_result: toolResult },
    });
  }

  it('console help 的 `text` 直接显示，不套 JSON', () => {
    const v = toolView('console', { success: true, text: '# 帮助\n- task ls' });

    expect(v.toolResult).toBe('# 帮助\n- task ls');
    expect(v.toolResult).not.toContain('{');
  });

  it('`task ls`：message 首行在前，业务数据 `tasks` 不被吞', () => {
    const tasks = [
      { id: 1, title: '甲' },
      { id: 2, title: '乙' },
    ];
    const v = toolView('console', { success: true, message: '共 2 个任务', tasks });

    expect(v.toolResult.startsWith('共 2 个任务\n')).toBe(true);
    expect(v.toolResult).toContain('"title": "甲"');
    expect(v.toolResult).toContain('"title": "乙"');
  });

  it('`rm --dry-run`：`would_delete` 属于业务数据，必须显示', () => {
    const v = toolView('console', {
      success: true,
      message: '将删除 1 个成员（dry_run，未执行）',
      would_delete: [{ id: 7, name: 'togo2_dev' }],
      dry_run: true,
    });

    expect(v.toolResult.startsWith('将删除 1 个成员')).toBe(true);
    expect(v.toolResult).toContain('"would_delete"');
    expect(v.toolResult).toContain('togo2_dev');
    // `dry_run` 是元信息：卡片正文里不重复出现它自己
    expect(v.toolResult).not.toContain('"dry_run"');
  });

  it('纯 message 回执（无业务数据）保持原样：不多出 JSON 尾巴', () => {
    const v = toolView('finish_action', {
      success: true,
      message: '已结束本轮行动。',
      hint: '不用重复调用',
      error_code: null,
      is_new_created: false,
    });

    expect(v.toolResult).toBe('已结束本轮行动。');
  });

  it('`text` 优先于 `message`（正文已排好版，再拼 message 是重复）', () => {
    const v = toolView('console', { success: true, text: '正文', message: '摘要' });

    expect(v.toolResult).toBe('正文');
  });

  it('只有业务数据、没有 message 时仍整体 JSON 化（原行为不回退）', () => {
    const v = toolView('console', { success: true, count: 3, total: 9 });

    expect(v.toolResult).toContain('"count": 3');
    expect(v.toolResult).toContain('"total": 9');
  });
});

// 元信息键集是**契约**（小马哥 01:55）：验收侧要能 import 后直接断言，不靠读代码。
describe('#376 模块 3：META_KEYS 键集（契约）', () => {
  // 约定 = 小马哥 01:22 的 11 项下限 + 01:55/02:02 裁定纳入的 `truncated` / `result_type`
  // = 13 项。判据用**逐项相等**（不是"包含"）：白名单悄悄扩张/收缩都要在这里红，
  // 这正是这条判据存在的理由。
  it('与约定的 13 项逐项相等', () => {
    const agreed = [
      'success',
      'error_code',
      'is_error',
      'message',
      'hint',
      'note',
      'example',
      'auto_filled_filters',
      'resolved_from_registry',
      'is_new_created',
      'dry_run',
      'truncated',
      'result_type',
    ];

    expect([...META_KEYS].sort()).toEqual([...agreed].sort());
  });

  it('业务数据键不在名单里（否则数据会被静静地吞掉）', () => {
    for (const key of ['tasks', 'would_delete', 'deleted', 'count', 'total']) {
      expect(META_KEYS.has(key), `${key} 不该算元信息`).toBe(false);
    }
  });
});
