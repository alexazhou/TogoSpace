"""`console` 的**元数据**级护栏（#154 CC6 + D2 开关）。

与 `test_console_tool.py`（集成）的分工：那边靠 DB 验证行为，这边**不碰 DB**，
只验证「模型看到的接口形态」和「暴露面开关」——它们是最容易被无意改坏、
又最难在集成测试里定位的两项。
"""

from __future__ import annotations

import json

import pytest

from service.funcToolService import consoleCommands as cc
from service.funcToolService import consoleRegistry
from service.funcToolService import core as func_tool_core
from service.funcToolService import toolSpec
from service.funcToolService.consoleTool import HELP_DETAIL, HELP_SUMMARY, console
from service.funcToolService.funcToolType import get_function_metadata
from service.funcToolService import tools as legacy


# ---------------------------------------------------------------------------
# CC6：help 体积实测（判据要求「报实测数字」，不允许把 draft 的估算当结论）
# ---------------------------------------------------------------------------

def _token_count(text: str) -> int:
    """用 litellm 计 token —— 与生产 `compact.estimate_tokens` 同一实现。

    不自己写 `len/4`：那样量出来的数和线上真实消耗不是一把尺子，报告里的百分比
    就成了「估算的估算」。
    """
    import litellm

    return litellm.token_counter(
        model="gpt-4o", messages=[{"role": "user", "content": text}]
    )


BOTH_TOOLS = (
    "get_time",
    "get_dept_info", "get_agent_info", "get_room_info",
    "wake_up_agent", "start_chat", "reload_team",
    "list_role_templates", "get_role_template",
    "create_dept", "update_dept", "delete_dept",
    "create_agent", "update_agent",
    "create_room", "update_room", "delete_room",
    "create_role_template", "update_role_template", "delete_role_template",
    "create_task", "update_task", "get_task_detail", "list_tasks",
    "upload_resource", "list_resources", "get_resource", "download_resource", "delete_resource",
    "save_mcp_server", "delete_mcp_server", "list_mcp_servers", "set_mcp_server_enabled",
)


def test_cc6_help_is_far_smaller_than_the_both_tool_schemas():
    """help 精简表 + console schema 的 token 必须显著小于 16 个原工具 schema 之和。

    `draft_v_console.md` §8 写的是「净省 50% 以上」——那是**估算**。本用例把
    「显著更省」这个方向钉死（阈值取 50%，即 draft 的口径），同时报告实测值；
    实测远高于 50%，但**结论以实测为准，不以 draft 为准**。
    """
    legacy_schemas = [
        get_function_metadata(name, getattr(legacy, name)) for name in BOTH_TOOLS
    ]
    console_schema = get_function_metadata("console", console)

    legacy_tokens = _token_count(json.dumps(legacy_schemas, ensure_ascii=False))
    console_tokens = _token_count(json.dumps([console_schema], ensure_ascii=False))
    help_tokens = _token_count(HELP_SUMMARY)

    # 最保守口径：把 help 也算成常驻成本（实际上它只在模型主动敲 help 时才产生）。
    saved = legacy_tokens - console_tokens - help_tokens
    ratio = saved / legacy_tokens

    print(
        f"\n[CC6 实测] 28 个 BOTH 工具 schema={legacy_tokens} tokens；"
        f"console schema={console_tokens}；help={help_tokens}；"
        f"净省={saved} tokens（{ratio:.1%}，最保守口径含 help）"
    )

    # #434：28 → 33（团队资源五工具进 BOTH 组）⇒ 54 工具 = 33 BOTH + 3 CONSOLE_ONLY + 18 TOOL_ONLY
    assert len(BOTH_TOOLS) == 33, "被收敛工具集合必须仍是 33 项（#434：54 = 33 BOTH + 3 CONSOLE_ONLY + 18 TOOL_ONLY）"
    assert ratio > 0.5, f"净省必须超过 draft 声称的 50%，实测 {ratio:.1%}"


def test_cc6_help_detail_is_on_demand_only():
    """`help` 默认只返回精简表；全量详情表**不随默认 help 输出**（否则省的 token 又回来了）。"""
    assert len(HELP_SUMMARY) < len(json.dumps(HELP_DETAIL, ensure_ascii=False)) / 2
    for resource in ("dept", "agent", "room", "role"):
        assert resource in HELP_SUMMARY
    # 详情文本里才有的东西不应出现在精简表里。
    assert "PATCH 语义" not in HELP_SUMMARY


def test_cc6_console_schema_shape():
    """console 的 schema 必须只有 command(必填) + payload(可选)，不多不少。

    #195 起 `payload` 的 `type` 是 **`["object", "null"]`**：注解是 `Optional[dict]`，
    生成器改用 pydantic `TypeAdapter` 后 nullability 直接写进 schema（改造前是剥成
    `{"type": "object"}`，靠校验层的 null 豁免兜住）。断言从「单值字符串」改成
    「恰好这两个类型的列表」——仍钉住「是 object」，同时钉住「可 null」。
    """
    meta = get_function_metadata("console", console)
    assert meta["name"] == "console"
    assert meta["parameters"]["required"] == ["command"]
    assert list(meta["parameters"]["properties"]) == ["command", "payload"]
    assert meta["parameters"]["properties"]["payload"]["type"] == ["object", "null"]
    assert meta["description"].strip(), "description 不能为空（模型据此决定何时用）"


# ---------------------------------------------------------------------------
# D2：原 16 个工具的单点开关（`ToolVisibility` 的 4 态解析）
# ---------------------------------------------------------------------------

def _effective(name: str) -> "ToolVisibility":
    """按当前环境解析某个已加载工具的可见性。"""
    from constants import ToolVisibility

    func_tool = func_tool_core.get_func_tool(name)
    assert func_tool is not None, f"工具未加载: {name}"
    return func_tool_core.resolve_effective_visibility(func_tool.visibility)


def test_d2_keep_legacy_by_default(monkeypatch):
    """默认（无环境变量）必须**保留**全部 BOTH 工具——D2 明确要求默认值 = 保留。"""
    from constants import ToolVisibility

    monkeypatch.delenv(toolSpec.ENV_KEEP_LEGACY_TOOLS, raising=False)
    func_tool_core.load_func_tools()
    assert func_tool_core.keep_legacy_admin_tools() is True
    for name in BOTH_TOOLS:
        assert _effective(name) == ToolVisibility.BOTH, name


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off", " off "])
def test_d2_switch_off_hides_all_both_tools(monkeypatch, value):
    """开关置假 ⇒ **全部** BOTH 工具降为 `CONSOLE_ONLY`（含 task / mcp 八件，变化 d）。"""
    from constants import ToolVisibility

    monkeypatch.setenv(toolSpec.ENV_KEEP_LEGACY_TOOLS, value)
    func_tool_core.load_func_tools()
    for name in BOTH_TOOLS:
        effective = _effective(name)
        assert effective == ToolVisibility.CONSOLE_ONLY, name
        assert effective.tool_visible is False
        assert effective.console_visible is True
    assert _effective("console") == ToolVisibility.TOOL_ONLY
    # 变化 d：`task` 四工具与 `mcp` 四工具不再豁免，同样收敛为 CONSOLE_ONLY。
    for name in ("list_tasks", "get_task_detail", "update_task", "create_task",
                 "save_mcp_server", "delete_mcp_server", "list_mcp_servers", "set_mcp_server_enabled"):
        assert _effective(name) == ToolVisibility.CONSOLE_ONLY, name


@pytest.mark.parametrize("value", ["1", "true", "", "yes", "garbage"])
def test_d2_switch_is_fail_safe(monkeypatch, value):
    """无法识别的值按**保留**处理：少暴露工具的后果比多暴露严重得多。"""
    from constants import ToolVisibility

    monkeypatch.setenv(toolSpec.ENV_KEEP_LEGACY_TOOLS, value)
    func_tool_core.load_func_tools()
    for name in BOTH_TOOLS:
        assert _effective(name) == ToolVisibility.BOTH, name


def test_d2_get_tools_respects_switch_for_exposure_only(monkeypatch):
    """开关只改 `get_tools()` 的**暴露面**；`get_all_tools()` 注册面不受影响。

    注册面与暴露面分离是 #166-A 的修法：Driver 用 `get_all_tools()` 注册，
    模型暴露面用 `get_tools()`。隐藏模式下已收敛工具仍注册，只是不再暴露。
    """
    # ⚠️ 必须**显式**清掉环境变量再测默认态：不能假定进程环境是干净的。
    # 隐藏模式全量回归是用 `TOGOSPACE_KEEP_LEGACY_ADMIN_TOOLS=0` 起的，
    # 这里若只 setenv 不 delenv，第一步的「默认态」断言就会红（#166 踩过）。
    monkeypatch.delenv(toolSpec.ENV_KEEP_LEGACY_TOOLS, raising=False)
    func_tool_core.load_func_tools()
    exposed_default = {t.function.name for t in func_tool_core.get_tools()}
    assert "console" in exposed_default
    assert set(BOTH_TOOLS) <= exposed_default

    monkeypatch.setenv(toolSpec.ENV_KEEP_LEGACY_TOOLS, "0")
    exposed_off = {t.function.name for t in func_tool_core.get_tools()}
    all_off = {t.function.name for t in func_tool_core.get_all_tools()}
    assert "console" in exposed_off, "console 本身必须始终暴露（收敛的前提）"
    assert not (set(BOTH_TOOLS) & exposed_off), "开关置假后 BOTH 工具不得再暴露"
    assert set(BOTH_TOOLS) <= all_off, (
        "注册面必须仍是全量：console 的第 2 跳要靠它找到转发目标（#166-A）"
    )



# ---------------------------------------------------------------------------
# 命令表的静态约束（加命令时最容易漏的两项）
# ---------------------------------------------------------------------------

def test_every_command_declares_legacy_tool():
    """每条命令都必须填 `legacy_tool`（#160 起它是**转发目标**）。

    漏填的后果不是「少个字段」，而是 fail-closed 把命令变成永久不可用（转发目标为空
    → 第 2 跳在注册表里查不到 → 按「未知工具」拒绝）；更糟的是如果实现改成
    「没填就按原样执行」，那就是给所有人开了 Admin 后门。
    """
    for cmd in consoleRegistry.get_table().specs:
        assert cmd.tool_name, f"命令 `{cmd.key}` 未声明等价原工具"


def test_every_legacy_tool_has_a_category():
    """`legacy_tool` 必须能在 `CATEGORY_CONFIG` 里查到——否则那个工具不在任何
    `Category:*` 里，任何身份的 allow_specs 都展开不到它，命令永久不可用。"""
    from service.agentService.toolRegistry import CATEGORY_CONFIG

    for cmd in consoleRegistry.get_table().specs:
        assert cmd.tool_name in CATEGORY_CONFIG, (
            f"命令 `{cmd.key}` 声明的 {cmd.tool_name} 不在 CATEGORY_CONFIG 里，权限无从校验"
        )


def test_both_tool_set_matches_expectation():
    """`BOTH` 工具集合必须与独立期望表完全一致（不多不少）。

    旧版这里钉的是 `LEGACY_CONVERGED_TOOLS` 的 16 项；P0 删掉那张名单后，D2 的语义
    变成「所有 BOTH 统一收敛」，所以 BOTH 集合本身成了必须钉死的契约：
    漏声明一个 `BOTH` ⇒ 该工具在隐藏模式下暴露面漏收敛；多声明 ⇒ 模型面被悄悄收走。
    """
    declared = {
        name for name, spec in toolSpec.declared_specs() if spec.visibility.name == "BOTH"
    }
    assert declared == set(BOTH_TOOLS), (
        f"BOTH 集合变了：多 {sorted(declared - set(BOTH_TOOLS))} / 少 {sorted(set(BOTH_TOOLS) - declared)}"
    )


def test_console_registered_as_basic():
    """`console` 入口必须注册为 BASIC（否则没 Admin 的人连 `dept ls` 都没有）。"""
    from constants import ToolCategory
    from service.agentService.toolRegistry import CATEGORY_CONFIG

    assert CATEGORY_CONFIG["console"] == ToolCategory.BASIC


# ---------------------------------------------------------------------------
# #218：重复选项的新语义必须**写进 help**（模型据此决定写法，不靠试错）
# ---------------------------------------------------------------------------

def test_help_summary_documents_repeat_option_semantics() -> None:
    """`help` 摘要里必须写明「数组聚合 / 标量报错 / 布尔幂等」三条（#218 判据 3）。

    钉住的是**可操作的信息**而不是某句固定措辞：数组型必须能看出「可重复 + 聚合」，
    标量型必须出现新错误码 `duplicate_option`（模型据此改写成逗号形式），布尔开关
    必须写明重复无害。三条缺一条，模型就会用错写法再撞错。
    """
    from service.funcToolService import consoleTool as ct

    summary = ct.HELP_SUMMARY
    assert "数组" in summary and "聚合" in summary, f"help 没写数组型可重复聚合：{summary}"
    assert "duplicate_option" in summary, f"help 没写标量重复的新错误码：{summary}"
    assert "布尔" in summary, f"help 没写布尔开关重复无害：{summary}"


def test_help_detail_no_longer_says_only_the_last_wins() -> None:
    """旧语义文案必须从 `task update` 的 help 里消失（翻案要落到模型可见面）。

    只断「旧文案不在」还不够——空字符串也能让它通过，所以同时断新文案在。
    """
    from service.funcToolService import consoleTool as ct

    detail = ct._help_text(["help", "task", "update"])["text"]
    assert "只有最后一个生效" not in detail, f"#187-④ 的旧语义仍留在 help 里：{detail}"
    # #417：数组型参数现在是 append-stages / depends-on，help 改成逐选项标注
    # 「形态：CSV / JSON 数组 / 重复出现」，比一句笼统的「可重复出现」更可执行。
    assert "或重复出现" in detail, f"数组型选项的形态提示没写进 help：{detail}"
    assert "duplicate_option" in detail, f"help 没给出标量重复的错误码：{detail}"
