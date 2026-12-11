import pytest

from datetime import datetime, timezone

from constants import EVENT_CONTENT_MAX_CHARS, EVENT_TRUNCATED_SUFFIX, TaskStatus
from model.dbModel.gtRoomMessage import GtRoomMessage
from service.agentService import promptBuilder


# 任务通知里的任务 ID（断言用固定值，避免测试与真实 ID 耦合）
_TASK_ID = 7


def _msg(
    agent_id: int,
    display_name: str,
    content: str,
    *,
    send_time: datetime | None = None,
    insert_immediately: bool = False,
) -> GtRoomMessage:
    m = GtRoomMessage(room_id=1, sender_id=agent_id, content=content,
                      send_time=send_time or datetime(2024, 1, 1), insert_immediately=insert_immediately)
    m.sender_display_name = display_name
    return m


# ─── build_turn_update_prompt ────────────────────────────────


def test_build_turn_update_prompt_contains_intro_text():
    result = promptBuilder.build_turn_update_prompt("testRoom", [_msg(2, "Alice", "hello")], exclude_agent_id=1)
    # 提示语必须带出房间名：Agent 可能同时在多个单聊房间，只说「补充信息」无法判断回哪个房间
    assert "收到来自私聊房间【testRoom】的补充消息" in result
    assert 'room_name="testRoom"' in result


def test_build_turn_update_prompt_yaml_format():
    result = promptBuilder.build_turn_update_prompt(
        "testRoom", [_msg(2, "Alice", "hello", send_time=datetime(2024, 1, 1, 9, 30, 15))], exclude_agent_id=1)
    assert "roomName: testRoom" in result
    assert "sender: Alice" in result
    assert "sendTime: '2024-01-01 09:30:15'" in result
    assert "content: hello" in result


def test_build_turn_update_prompt_includes_time_for_every_message():
    msgs = [
        _msg(2, "Alice", "first", send_time=datetime(2024, 1, 1, 9, 30, 15)),
        _msg(3, "Bob", "second", send_time=datetime(2024, 1, 1, 9, 31, 42)),
    ]
    result = promptBuilder.build_turn_update_prompt("testRoom", msgs, exclude_agent_id=1)
    assert result.count("sendTime:") == 2
    assert "sendTime: '2024-01-01 09:30:15'" in result
    assert "sendTime: '2024-01-01 09:31:42'" in result


def test_build_turn_update_prompt_filters_own_messages():
    msgs = [_msg(1, "Self", "own msg"), _msg(2, "Alice", "their msg")]
    result = promptBuilder.build_turn_update_prompt("testRoom", msgs, exclude_agent_id=1)
    assert "own msg" not in result
    assert "their msg" in result


def test_build_turn_update_prompt_empty_messages_after_filter():
    """只有自己的消息时，过滤后 messages 为空列表。"""
    result = promptBuilder.build_turn_update_prompt("testRoom", [_msg(1, "Self", "x")], exclude_agent_id=1)
    assert "messages: []" in result


def test_build_turn_update_prompt_multiline_content_uses_block_style():
    msgs = [_msg(2, "Bob", "line1\nline2\nline3")]
    result = promptBuilder.build_turn_update_prompt("testRoom", msgs, exclude_agent_id=1)
    assert "line1" in result
    assert "line2" in result
    assert "line3" in result
    # 多行内容应使用 YAML 块样式，而非转义换行符
    assert "\\n" not in result


def test_build_turn_begin_prompt_yaml_format():
    result = promptBuilder.build_turn_begin_prompt(
        "myRoom", [("Charlie", "hi there", datetime(2024, 1, 1, 12, 34, 56))])
    assert "roomName: myRoom" in result
    assert "sender: Charlie" in result
    assert "sendTime: '2024-01-01 12:34:56'" in result
    assert "content: hi there" in result
    assert "当前轮到你行动" in result


# ─── 任务通知（单棒接力：单一模板 + 动作动词，无 has_reviewer 分支）────────────


def test_task_turn_prompt_single_stage_offers_advance_only():
    """单人任务（1 棒）：完成即结单，只给 advance；没有前序节点就不给 reject 指引。"""
    result = promptBuilder.build_task_turn_prompt(
        _TASK_ID, "写周报", "整理本周进展", "TODO",
        current_stage=0, total_stages=1, stage_label="李哥", node_type="EXECUTION",
    )

    assert "你当前被唤醒以处理以下任务" in result
    assert f"- 任务 ID: {_TASK_ID}" in result
    assert "- 当前节点: 第 1 / 1 棒 — 李哥（执行）" in result
    assert "请直接开始工作" in result
    assert 'action="advance"' in result
    assert "完成本棒即完成整单" in result
    assert 'action="reject"' not in result
    # 旧口径残留必须清零：new_status 流转 / has_reviewer 分支 / 状态字面量 / 旧 result 参数
    assert "new_status" not in result
    assert "has_reviewer" not in result
    assert "REVIEWING" not in result
    assert "result" not in result


def test_task_turn_prompt_multi_stage_offers_reject_with_target_range():
    """第 2 棒起：给 reject 指引 + target_stage 合法区间 + 前序节点简表。"""
    result = promptBuilder.build_task_turn_prompt(
        _TASK_ID, "验收功能", "检查交付结果", "IN_PROGRESS",
        current_stage=2, total_stages=4, stage_label="阿张", node_type="REVIEW",
        prev_stages=[
            {"index": 0, "owner_name": "李哥", "node_label": "执行"},
            {"index": 1, "owner_name": "小明", "node_label": "审核"},
        ],
    )

    assert "请直接开始审核" in result
    assert "- 当前节点: 第 3 / 4 棒 — 阿张（审核）" in result
    assert "前序节点: 0: 李哥（执行） → 1: 小明（审核）" in result
    assert 'action="reject"' in result
    assert "`target_stage` 取值 `0 .. 1`" in result
    # 不是最后一棒 ⇒ 文案说交棒，但动作仍是同一个 advance（不再分 DONE / REVIEWING 两套）
    assert "完成本棒后交棒给下一节点" in result


def test_task_turn_prompt_hides_stage_lines_when_context_degraded():
    """节点链读取失败时的降级形态：不出棒次行，但动作指引一条不少。

    调用方（`agentTurnRunner._build_task_stage_context`）异常时传默认值，
    通知**不得**因为读库失败而缺指令——否则模型只会 finish_action 空转。
    """
    result = promptBuilder.build_task_turn_prompt(_TASK_ID, "写周报", "整理进展", "IN_PROGRESS")

    assert "当前节点" not in result
    assert "前序节点" not in result
    assert 'action="advance"' in result
    assert 'action="hold"' in result
    # 总数未知 ⇒ 不得断言「即完成整单」（多棒任务会被误导成结单），改中性说法
    assert "完成本棒即完成整单" not in result
    assert "若是最后一棒则结单" in result


def test_task_turn_prompt_has_no_has_reviewer_parameter():
    """`has_reviewer` 必须从入口签名消失，且旧入口函数不再存在。

    多段执行链（如 `[EXEC(A), EXEC(B)]`）的 `reviewer_id` 恒为 `None`，按它分支
    会误导首棒直接结单——这条护栏防回潮。
    """
    import inspect

    params = inspect.signature(promptBuilder.build_task_turn_prompt).parameters
    assert "has_reviewer" not in params
    assert not hasattr(promptBuilder, "build_todo_task_turn_prompt")


# ─── 取消权限：认领前归创建人、认领后归当前持棒人（`taskService.can_cancel`）──────


def test_task_turn_prompt_without_cancel_permission_has_no_cancel_command():
    """无取消权限时不得给出必然被 `permission_denied` 拒绝的指令。"""
    result = promptBuilder.build_task_turn_prompt(
        _TASK_ID, "写周报", "整理进展", "TODO", can_cancel=False)

    assert 'action="cancel"' not in result
    assert "你无权自行取消任务" in result
    # 可执行的退路：hold 一定能落库，否则模型会卡在重试里
    assert 'action="hold"' in result
    assert "请当前持棒人或创建人取消" in result


def test_task_turn_prompt_with_cancel_permission_offers_cancel_command():
    """自己创建/自己持棒的任务才给出取消指令（反向检查，防空实现糊过上面那条）。"""
    result = promptBuilder.build_task_turn_prompt(
        _TASK_ID, "写周报", "整理进展", "IN_PROGRESS", can_cancel=True)

    assert 'action="cancel"' in result
    assert "你无权自行取消任务" not in result


def test_task_turn_prompt_cancel_instruction_is_mutually_exclusive():
    """两种文案互斥：任何组合下都不会同时出现「可取消」与「无权取消」。"""
    for can_cancel in (False, True):
        result = promptBuilder.build_task_turn_prompt(
            _TASK_ID, "写周报", "整理进展", "IN_PROGRESS", can_cancel=can_cancel)
        has_command = 'action="cancel"' in result
        has_denial = "你无权自行取消任务" in result
        assert has_command is can_cancel
        assert has_denial is (not can_cancel)


# ─── 任务通知注入「最近事件」 ─────────────────────────────────


_EVENT_LINE = "- 2026-10-26 02:41:35 REVIEWING→IN_PROGRESS（李哥）：加密逻辑未覆盖空口令用例"


def _turn_variants() -> list[dict]:
    """单棒与多棒两种通知形态（模板合一后文案同源，事件段必须两种都在）。"""
    return [
        {"current_stage": 0, "total_stages": 1, "stage_label": "李哥", "node_type": "EXECUTION"},
        {"current_stage": 1, "total_stages": 2, "stage_label": "阿张", "node_type": "REVIEW",
         "prev_stages": [{"index": 0, "owner_name": "李哥", "node_label": "执行"}]},
    ]


def test_task_turn_prompt_without_latest_event_has_no_event_section():
    """不传 latest_event 时两种形态都不出现「最近事件」段。"""
    for kwargs in _turn_variants():
        result = promptBuilder.build_task_turn_prompt(_TASK_ID, "写周报", "整理进展", "IN_PROGRESS", **kwargs)
        assert "最近事件" not in result


def test_task_turn_prompt_with_latest_event_in_all_variants():
    """两种形态都带上「最近事件」段、事件原文与截断口径提示。"""
    for kwargs in _turn_variants():
        result = promptBuilder.build_task_turn_prompt(
            _TASK_ID, "写周报", "整理进展", "IN_PROGRESS", latest_event=_EVENT_LINE, **kwargs)

        assert "最近事件：" in result
        assert _EVENT_LINE in result
        assert f"事件内容超过 {EVENT_CONTENT_MAX_CHARS} 字会被截断" in result
        assert "`get_task_event`" in result
        # 段落位置：在状态行之后、行动指引之前
        assert result.index("最近事件：") > result.index("- 状态: ")
        assert result.index("最近事件：") < result.index("无论成败")


def test_task_turn_prompt_blank_latest_event_hides_section():
    """latest_event 为空串 / 空白串时整段不出现（不留空标题）。"""
    for blank in ("", "   ", "\n"):
        result = promptBuilder.build_task_turn_prompt(
            _TASK_ID, "写周报", "整理进展", "IN_PROGRESS", latest_event=blank)
        assert "最近事件" not in result
        assert "get_task_event" not in result
        assert result == promptBuilder.build_task_turn_prompt(
            _TASK_ID, "写周报", "整理进展", "IN_PROGRESS")


def test_build_task_event_line_transition_format():
    """流转事件：`- YYYY-MM-DD HH:MM:SS FROM→TO（actor）：content`。"""
    line = promptBuilder.build_task_event_line(
        actor_name="李哥",
        from_status=TaskStatus.REVIEWING,
        to_status=TaskStatus.IN_PROGRESS,
        content="加密逻辑未覆盖空口令用例",
        created_at=datetime(2026, 10, 26, 2, 41, 35),
    )
    assert line == _EVENT_LINE


def test_build_task_event_line_comment_format():
    """评论事件（to_status 为空）：`- YYYY-MM-DD HH:MM:SS 评论（actor）：content`。"""
    line = promptBuilder.build_task_event_line(
        actor_name="小马哥",
        from_status=None,
        to_status=None,
        content="补充：注意兼容旧数据",
        created_at=datetime(2026, 10, 26, 3, 5, 27),
    )
    assert line == "- 2026-10-26 03:05:27 评论（小马哥）：补充：注意兼容旧数据"


def test_build_task_event_line_creation_event_without_content():
    """创建事件 content 为空时不出现裸冒号。"""
    line = promptBuilder.build_task_event_line(
        actor_name="系统",
        from_status=None,
        to_status=TaskStatus.TODO,
        content="",
        created_at=datetime(2026, 10, 26, 2, 44, 3),
    )
    assert line == "- 2026-10-26 02:44:03 创建为 TODO（系统）"
    assert "：" not in line


def test_build_task_event_line_collapses_multiline_content():
    """多行 note 折叠成单行（保证注入文本真是一行）。"""
    line = promptBuilder.build_task_event_line(
        actor_name="李哥",
        from_status="IN_PROGRESS",
        to_status="REVIEWING",
        content="F4 完成，请验收。\n\n【改动清单】\n1.\tsrc/dal/db/gtAgentTaskManager.py  ",
        created_at=datetime(2026, 10, 26, 2, 35, 48),
    )
    assert line == "- 2026-10-26 02:35:48 IN_PROGRESS→REVIEWING（李哥）：F4 完成，请验收。 【改动清单】 1. src/dal/db/gtAgentTaskManager.py"
    assert "\n" not in line


def test_build_task_event_line_truncates_long_content():
    """单条 content 超过共享上限即截断并加省略标记。"""
    long_content = "长" * (EVENT_CONTENT_MAX_CHARS + 50)
    line = promptBuilder.build_task_event_line(
        actor_name="李哥",
        from_status="IN_PROGRESS",
        to_status="REVIEWING",
        content=long_content,
        created_at=datetime(2026, 10, 26, 4, 0, 11),
    )
    assert line.startswith("- 2026-10-26 04:00:11 IN_PROGRESS→REVIEWING（李哥）：")
    assert line.endswith(EVENT_TRUNCATED_SUFFIX)
    body = line.split("：", 1)[1]
    assert body == "长" * EVENT_CONTENT_MAX_CHARS + EVENT_TRUNCATED_SUFFIX
    # 边界：恰好等于上限时不截断
    exact = promptBuilder.format_task_event_content("字" * EVENT_CONTENT_MAX_CHARS)
    assert exact == "字" * EVENT_CONTENT_MAX_CHARS
    assert EVENT_TRUNCATED_SUFFIX not in exact


def test_build_task_event_line_time_uses_local_timezone():
    """带时区的时间按应用本地时区展示。"""
    aware = datetime(2026, 10, 26, 2, 41, 22, tzinfo=timezone.utc)
    line = promptBuilder.build_task_event_line(
        actor_name="李哥",
        from_status="TODO",
        to_status="IN_PROGRESS",
        content="开工",
        created_at=aware,
    )
    expected_time = aware.astimezone().strftime("%Y-%m-%d %H:%M:%S")
    assert line == f"- {expected_time} TODO→IN_PROGRESS（李哥）：开工"
    # 无时间时不留多余空格
    assert promptBuilder.build_task_event_line(
        actor_name="李哥", from_status="TODO", to_status="IN_PROGRESS", content="开工", created_at=None
    ) == "- TODO→IN_PROGRESS（李哥）：开工"


def test_task_collaboration_guide_lists_get_task_event():
    """协作指南需包含按事件 id 查单条事件的工具 get_task_event。"""
    from service.agentService.promptRenderer import render_prompt

    out = render_prompt("system_prompt.j2")
    assert "`get_task_event`" in out


def test_task_collaboration_guide_does_not_promise_unsupported_status_forms():
    """系统提示**不得**写「可按状态或状态数组」「大小写不敏感」这类做不到的形态。

    `claude_sdk` 侧 `status` 是 `array` + 7 个大写 enum，单值 `"TODO"` 会被 schema 拒掉
    （实测 `{"status": "TODO"}` → REJECT: 'TODO' is not of type 'array'）。
    提示词对三种驱动都可见，写进去模型就会照着传。

    过滤参数的细节统一由**工具 schema/description** 承载（见 `tools.list_tasks` 的
    docstring 与 `test_task_tools.py`），提示词只写一句「按条件搜索」。
    """
    from service.agentService.promptRenderer import render_prompt

    out = render_prompt("system_prompt.j2")
    assert "状态或状态数组" not in out
    assert "可按状态、" not in out
    assert "大小写不敏感" not in out
    assert "不区分大小写" not in out


def test_task_collaboration_guide_does_not_enumerate_list_tasks_filters():
    """提示词里**不再枚举** `list_tasks` 的过滤参数。

    枚举过参数的旧版本有两个代价：一是每加/改一个参数都要同步改提示词（否则文案与
    真实签名脱节，本次改动的起因就是 `name_keyword` 的语义写反了）；二是这类细节在
    schema 里已经完整给出，重复一遍只是噪声。

    所以这里钉住「不枚举」：一旦有人把参数名写回提示词，本用例必红，提醒他确认
    是否真的需要重复 schema 里的信息。
    """
    from service.agentService.promptRenderer import render_prompt

    out = render_prompt("system_prompt.j2")
    line = next(l for l in out.splitlines() if "list_tasks" in l)

    assert "按条件搜索" in line
    for param in ("assignee", "reviewer", "status", "title_keyword", "open_only", "limit", "scope"):
        assert f"`{param}`" not in line, f"提示词不应枚举过滤参数 `{param}`（细节由工具 schema 承载）"


def test_task_collaboration_guide_referenced_tools_all_exist():
    """提示词里所有反引号工具名都必须在工具注册表里（防改名后提示词悄悄失效）。

    正则必须含数字：工具名可能带版本后缀（`query_tasks_v2`），只用 `[a-z_]+` 会把
    `_v2` 截断成 `query_tasks`，改坏时测试照样绿（本护栏第一版就踩过这个坑）。
    """
    import re

    from service.agentService.promptRenderer import render_prompt
    from service.funcToolService.core import load_func_tools

    registry = set(load_func_tools().keys())
    # 反引号里也会出现**参数**名 / **字段**名 / **错误码**（不是工具），逐个列白名单
    # 而不是放宽容错。长期记忆章节反引号里的这些词都不是工具名：
    #   content / summary / title / star_level / status —— 记忆字段与工具参数
    #   none —— 星标级别取值
    #   star_limit_exceeded / summary_star_limit_exceeded —— 配额错误码
    param_names = {"new_status", "note", "status", "assignee", "reviewer", "title_keyword",
                   "insert_immediately",
                   # v3 动作模型与节点链的字段名（不是工具）
                   "action", "stages", "target_stage",
                   # 长期记忆章节
                   "content", "summary", "title", "star_level", "status", "none",
                   "star_limit_exceeded", "summary_star_limit_exceeded"}

    text = render_prompt("system_prompt.j2")
    referenced = {
        n for n in re.findall(r"`([a-z][a-z0-9_]*)`", text)
        if n not in param_names
    }

    assert referenced, "至少应解析出若干工具名，否则护栏本身失效"
    assert referenced <= registry, f"提示词引用了不存在的工具: {sorted(referenced - registry)}"
    # 护栏有效性自检：带数字的工具名必须能被正则抓到
    assert "list_tasks" in referenced


def test_task_collaboration_guide_uses_action_verb_model():
    """任务工具章节必须写 v3 的三件事：`stages` 简写、`action` 动词模型、`list_tasks` 默认视角。

    这三条是模型唯一的行为依据（工具 schema 只说明参数类型，不说明「什么时候用哪个动词」），
    缺一条模型就会回去传 `new_status` 或按「有验收人」猜流转。
    """
    from service.agentService.promptRenderer import render_prompt

    out = render_prompt("system_prompt.j2")
    assert "stages=[首棒执行人ID" in out
    for verb in ("advance", "reject", "hold", "resume", "cancel", "comment"):
        assert f'action="{verb}"' in out, f"提示词未给出 action=\"{verb}\" 的指引"
    assert 'view="holding"' in out
    # 旧的 new_status 流转口径不得复活
    assert "new_status" not in out


@pytest.mark.asyncio
async def test_build_agent_system_prompt_includes_team_awareness_guide(monkeypatch):
    async def _build_dept_context(team_id: int, agent_name: str) -> str:
        assert team_id == 1
        assert agent_name == "alice"
        return "---\n组织信息：\n- 所在部门：产品部\n---"

    monkeypatch.setattr(promptBuilder, "_build_dept_context", _build_dept_context)
    monkeypatch.setattr(promptBuilder.configUtil, "get_language", lambda: "en")

    result = await promptBuilder.build_agent_system_prompt(
        team_id=1,
        agent_id=1,
        agent_name="alice",
        agent_display_name="Alice",
        template_name="pm",
        template_display_name="PM",
        template_soul="负责推进项目",
        workdir="/workspace/demo",
        base_prompt_tmpl="base prompt",
        identity_prompt_tmpl="我是 {agent_name}，角色 {template_name}\n\n{dept_context}\n\n{template_soul}",
    )

    assert "组织信息" in result
    assert "负责推进项目" in result
    assert "/workspace/demo" in result
    assert "get_dept_info" in result
    assert "get_room_info" in result
    assert "get_agent_info" in result
    assert "wake_up_agent" in result
    assert "我是 Alice" in result
    assert "角色 PM" in result
    assert "当前系统语言设置：en" in result
    assert "上一条 Agent/Operator 消息的正文语言" in result
    assert "系统通知不参与语言判断" in result


# ─── Skill 概要注入 tests ─────────────────────────────────────


@pytest.mark.asyncio
async def test_build_agent_system_prompt_includes_skill_summary(monkeypatch):
    """allow_skills 非空时，system prompt 末尾包含 Skill 概要。"""

    async def _build_dept_context(team_id: int, agent_name: str) -> str:
        return "---\n组织信息：\n- 所在部门：测试部\n---"

    monkeypatch.setattr(promptBuilder, "_build_dept_context", _build_dept_context)
    monkeypatch.setattr(promptBuilder.configUtil, "get_language", lambda: "zh-CN")

    # Mock skillService.get_skill
    mock_skill_info = type("SkillInfo", (), {
        "name": "code_review",
        "description": "代码审查技能包",
    })()
    monkeypatch.setattr(
        promptBuilder.skillService,
        "get_skill",
        lambda name: mock_skill_info if name == "code_review" else None,
    )

    result = await promptBuilder.build_agent_system_prompt(
        team_id=1,
        agent_id=1,
        agent_name="alice",
        agent_display_name="Alice",
        template_name="pm",
        template_display_name="PM",
        template_soul="负责推进项目",
        workdir="/workspace/demo",
        base_prompt_tmpl="base prompt",
        identity_prompt_tmpl="我是 {agent_name}，角色 {template_name}\n\n{dept_context}\n\n{template_soul}",
        allow_skills=["code_review"],
    )

    assert "可用技能" in result
    assert "load_skill" in result
    assert "code_review" in result
    assert "代码审查技能包" in result


@pytest.mark.asyncio
async def test_build_agent_system_prompt_all_skills_when_allow_skills_none(monkeypatch):
    """allow_skills 为 None 时，自动注入所有技能。"""

    async def _build_dept_context(team_id: int, agent_name: str) -> str:
        return "---\n组织信息：\n- 所在部门：测试部\n---"

    monkeypatch.setattr(promptBuilder, "_build_dept_context", _build_dept_context)
    monkeypatch.setattr(promptBuilder.configUtil, "get_language", lambda: "zh-CN")

    mock_skill_info = type("SkillInfo", (), {
        "name": "any_skill",
        "description": "任意技能",
    })()
    monkeypatch.setattr(
        promptBuilder.skillService,
        "get_all_skills",
        lambda: [mock_skill_info],
    )

    result = await promptBuilder.build_agent_system_prompt(
        team_id=1,
        agent_id=1,
        agent_name="alice",
        agent_display_name="Alice",
        template_name="pm",
        template_display_name="PM",
        template_soul="负责推进项目",
        workdir="/workspace/demo",
        base_prompt_tmpl="base prompt",
        identity_prompt_tmpl="我是 {agent_name}，角色 {template_name}\n\n{dept_context}\n\n{template_soul}",
        allow_skills=None,
    )

    assert "可用技能" in result


@pytest.mark.asyncio
async def test_build_agent_system_prompt_no_skill_when_allow_skills_empty(monkeypatch):
    """allow_skills 为空列表时，不注入 Skill 概要。"""

    async def _build_dept_context(team_id: int, agent_name: str) -> str:
        return "---\n组织信息：\n- 所在部门：测试部\n---"

    monkeypatch.setattr(promptBuilder, "_build_dept_context", _build_dept_context)
    monkeypatch.setattr(promptBuilder.configUtil, "get_language", lambda: "zh-CN")

    result = await promptBuilder.build_agent_system_prompt(
        team_id=1,
        agent_id=1,
        agent_name="alice",
        agent_display_name="Alice",
        template_name="pm",
        template_display_name="PM",
        template_soul="负责推进项目",
        workdir="/workspace/demo",
        base_prompt_tmpl="base prompt",
        identity_prompt_tmpl="我是 {agent_name}，角色 {template_name}\n\n{dept_context}\n\n{template_soul}",
        allow_skills=[],
    )

    assert "可用技能" not in result


@pytest.mark.asyncio
async def test_build_agent_system_prompt_skill_not_found_in_registry(monkeypatch):
    """allow_skills 中的某个 Skill 在注册表中不存在时，跳过该 Skill。"""

    async def _build_dept_context(team_id: int, agent_name: str) -> str:
        return "---\n组织信息：\n- 所在部门：测试部\n---"

    monkeypatch.setattr(promptBuilder, "_build_dept_context", _build_dept_context)
    monkeypatch.setattr(promptBuilder.configUtil, "get_language", lambda: "zh-CN")

    # get_skill 总返回 None → 所有 Skill 名都不在注册表中
    monkeypatch.setattr(promptBuilder.skillService, "get_skill", lambda name: None)

    result = await promptBuilder.build_agent_system_prompt(
        team_id=1,
        agent_id=1,
        agent_name="alice",
        agent_display_name="Alice",
        template_name="pm",
        template_display_name="PM",
        template_soul="负责推进项目",
        workdir="/workspace/demo",
        base_prompt_tmpl="base prompt",
        identity_prompt_tmpl="我是 {agent_name}，角色 {template_name}\n\n{dept_context}\n\n{template_soul}",
        allow_skills=["nonexistent_skill"],
    )

    # 全部 Skill 都找不到，不注入概要
    assert "可用技能" not in result


@pytest.mark.asyncio
async def test_build_agent_system_prompt_native_render_without_custom_tmpls(monkeypatch):
    """验证不传 base_prompt_tmpl 和 identity_prompt_tmpl 时原生通过 system_prompt.j2 渲染。"""
    async def _build_dept_context(team_id: int, agent_name: str) -> str:
        return "---\n部门：研发部\n---"

    monkeypatch.setattr(promptBuilder, "_build_dept_context", _build_dept_context)
    monkeypatch.setattr(promptBuilder.configUtil, "get_language", lambda: "zh-CN")

    result = await promptBuilder.build_agent_system_prompt(
        team_id=1,
        agent_id=10,
        agent_name="bob",
        agent_display_name="Bob",
        template_name="dev",
        template_display_name="后端开发",
        template_soul="写出高质量代码",
        workdir="/workspace/bob",
    )

    # 包含完整的行动指南原生内容
    assert "# 行动指南" in result
    assert "发言与行动规则" in result
    assert "完工即停" in result
    # 包含原生身份信息
    assert "你当前的名字：Bob（ID：10）" in result
    assert "你的身份：后端开发" in result
    assert "写出高质量代码" in result
    assert "部门：研发部" in result
    # 包含团队感知和任务系统
    assert "get_dept_info" in result
    assert "get_task_event" in result
    assert "/workspace/bob" in result



# ─── SYSTEM_PROMPT_TEMPLATE 结构完整性 tests ──────────────────────


def test_system_prompt_template_structure_and_placeholders():
    """system_prompt.j2 必须包含各关键职责与工具段落，以确保装配完整性。"""
    from service.agentService.promptRenderer import render_prompt

    out = render_prompt("system_prompt.j2", is_leader=True, is_root_leader=True)
    expected_sections = [
        "# 行动指南",
        "# 当前语言设置",
        "# 身份信息",
        "# 工作目录",
        "## 团队感知与沟通工具",
        "## 任务管理工具",
        "## 部门主管职责",
        "## 团队最高负责人职责",
    ]
    for sec in expected_sections:
        assert sec in out, f"system_prompt 缺失关键段落: {sec}"



# ─── 附件透传（#526 T3）────────────────────────────────────────────────────
#
# 契约（step2 §2.3-2）：渲染层在消息文本后追加
#   [附件: resource_id=42, filename="screenshot.png", mime_type="image/png"]
# 且**不得回写 `msg.content`**；纯图片消息（content 为空）仍要带发送者与时间。


def _msg_with_attachments(agent_id: int, display_name: str, content: str, attachments: list[dict]) -> GtRoomMessage:
    from model.dbModel.gtRoomMessage import dump_attachments

    m = _msg(agent_id, display_name, content, send_time=datetime(2024, 1, 1, 9, 30, 15))
    m.attachments_json = dump_attachments(attachments)
    return m


_IMAGE = {"resource_id": 42, "filename": "screenshot.png", "mime_type": "image/png"}
_IMAGE_LINE = '[附件: resource_id=42, filename="screenshot.png", mime_type="image/png"]'


def test_turn_update_prompt_renders_attachment_line_without_touching_content():
    msg = _msg_with_attachments(2, "Alice", "帮我看下这个报错", [_IMAGE])

    result = promptBuilder.build_turn_update_prompt("testRoom", [msg], exclude_agent_id=1)

    assert _IMAGE_LINE in result
    assert "帮我看下这个报错" in result
    assert msg.content == "帮我看下这个报错", "渲染附件提示不得回写 msg.content"


def test_turn_begin_prompt_renders_attachment_line():
    msg = _msg_with_attachments(2, "Alice", "截图在这里", [_IMAGE])

    result = promptBuilder.build_turn_begin_prompt_from_messages("testRoom", [msg], exclude_agent_id=1)

    assert _IMAGE_LINE in result
    assert "截图在这里" in result
    assert msg.content == "截图在这里"


def test_image_only_message_keeps_sender_and_time_context():
    """纯图片消息（content 为空）：附件行就是正文，但发送者与时间不能因此丢失。"""
    msg = _msg_with_attachments(2, "Alice", "", [_IMAGE])

    result = promptBuilder.build_turn_begin_prompt_from_messages("testRoom", [msg], exclude_agent_id=1)

    assert "sender: Alice" in result
    assert "sendTime: '2024-01-01 09:30:15'" in result
    assert _IMAGE_LINE in result


def test_multiple_attachments_render_one_line_each():
    second = {"resource_id": 43, "filename": "b.webp", "mime_type": "image/webp"}
    msg = _msg_with_attachments(2, "Alice", "两张", [_IMAGE, second])

    result = promptBuilder.build_turn_update_prompt("testRoom", [msg], exclude_agent_id=1)

    assert _IMAGE_LINE in result
    assert '[附件: resource_id=43, filename="b.webp", mime_type="image/webp"]' in result


def test_messages_without_attachments_have_no_attachment_line():
    """反向对照：没有附件就不得出现任何 `[附件:` 字样（否则「恒有」也能满足上面的判据）。"""
    msgs = [_msg(2, "Alice", "hello", send_time=datetime(2024, 1, 1, 9, 30, 15))]

    update = promptBuilder.build_turn_update_prompt("testRoom", msgs, exclude_agent_id=1)
    begin = promptBuilder.build_turn_begin_prompt_from_messages("testRoom", msgs, exclude_agent_id=1)

    assert "[附件:" not in update
    assert "[附件:" not in begin
