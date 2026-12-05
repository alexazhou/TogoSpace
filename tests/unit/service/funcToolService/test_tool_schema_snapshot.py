"""#73 / #75：工具 schema 快照护栏（替代不可复现的哈希指纹）。

把 `tools.py` 里每个本地工具的 **description、参数说明、参数 JSON Schema
（type / enum / array…）与工具级 required**，与已提交的
`tests/fixtures/tool_schema_snapshot.json` 逐字段对比。任何变化都会让本测试变红，
且失败信息是**结构化 diff**（哪个工具的哪句话 / 哪个参数的 schema / required 变了，
改前→改后），**禁止只给哈希**。

如为有意变更：运行

    python scripts/tool_schema_snapshot.py --update

更新快照，**并在 commit message 里说明变更原因**。本测试**不自动更新快照**
（不允许 CI 静默改写）；`--update` 是唯一合法的快照更新入口。

顺带记两条写工具 docstring 的口径（#72 收口时定）：
- 私有参数（`_context` 等）不要写进 `Args:` 段 —— 不在签名合法参数名集合里，
  会被当成续行并入上一个参数的说明；
- 参数说明里别夹 `NOTE:` / `TODO:` 这类标签行 —— 想给模型看的内容写首段或参数说明本身。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
SCRIPT_PATH = REPO_ROOT / "scripts" / "tool_schema_snapshot.py"


def _load_snapshot_module():
    """按文件路径加载 `scripts/tool_schema_snapshot.py`（复用同一份口径，避免各写一套）。"""
    spec = importlib.util.spec_from_file_location("tool_schema_snapshot", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None, f"无法加载脚本：{SCRIPT_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tool_schema_matches_committed_snapshot():
    """工具 schema（description + 每个参数的说明）必须与快照文件完全一致。

    失败时输出的是逐工具的结构化 diff（改前→改后），而不是哈希值 —— 目的是让人
    一眼看出「模型的工具说明到底哪句被改了」，而不是只知道「变了」。
    """
    module = _load_snapshot_module()

    expected = module.load_snapshot()
    actual = module.build_snapshot()

    assert actual == expected, module.format_diff(expected, actual)


# ---------------------------------------------------------------------------
# C-2：参数**声明顺序**（快照看不见的那一维）
# ---------------------------------------------------------------------------
#
# 为什么不塞进快照文件：`scripts/tool_schema_snapshot.py:96` 用
# `json.dumps(..., sort_keys=True)` 序列化，`parameters` 这个 dict 的键会被排序 ⇒
# 快照里根本没有声明顺序。实测：交换 `create_room` 的 `initial_topic` / `max_rounds`
# （两个都非必填）后，快照对比测试仍然 `1 passed`，一行不红。
#
# 必填参数看起来「有保护」，但那是偶然的：交换两个必填参数会让 `required` 数组顺序变，
# 快照才顺带红；两个非必填参数互换则完全没有信号。
#
# 所以这里选**方案 ②**（fixture 零 diff）：**现场**用 `get_function_metadata()` 取
# `parameters.properties` 的真实键序（实测该 dict 保序 = `inspect.signature` 顺序），
# 与下面这份固定清单逐工具比对。不选方案 ①（快照里加 `parameter_order` 字段）的原因：
# 那要全量重排 fixture（26 个工具、128 个参数的重排噪声），而收益与方案 ② 完全等价
# —— 都能看见顺序变化；方案 ② 的 diff 只有本文件这几行。
#
# 维护口径：**新增/删除/重排参数都要同步改这张表**。这是有意的——参数顺序是模型看到的
# 接口形态的一部分（必填在前更易被正确填充），变化必须显式、可读、有人签字。
_DECLARED_PARAMETER_ORDER: dict[str, list[str]] = {
    # 管理控制台（#154）：`command` 必填在前，`payload` 可选在后。
    # 顺序有意固定——把 `payload` 放前面会让模型先想配置再想命令，实测更易生成错命令。
    "console": ["command", "payload"],
    # #417：`stages` 成为唯一必填业务参数（取代 `assignee_id`，`reviewer_id`/`status` 随 v2
    # 兼容层删除），顺序按「标题 → 节点链（核心且必填）→ 描述 → 优先级 → 组织关系
    # （parent/depends/room）→ 创建即搁置 → 说明」重排；`hold_on_create` 与 `note`
    # 有意放在末尾（开关与备注不参与前半段语义决策）。
    "create_task": ["title", "stages", "description", "priority", "parent_id", "depends_on", "room_id", "hold_on_create", "note"],
    # #196：`dry_run` 追加在末尾（只预演不落库），老参数位置不动。
    "delete_dept": ["name", "dept_id", "recursive", "dry_run"],
    # #224：MCP 注册表。`delete_mcp_server` 只有定位参数；`list_mcp_servers` 首参
    # `name_or_target` 必须排第一 —— console 的 `mcp ls` 走 DIRECT，位置参数按
    # schema 声明顺序映射，第 0 位就是它（设计稿 §3.3 的宽签名约束）。
    "delete_mcp_server": ["name"],
    "set_mcp_server_enabled": ["name", "enable"],
    "delete_role_template": ["role_name"],
    "delete_room": ["name", "room_id", "dry_run"],
    "finish_action": ["confirm_no_need_talk"],
    # #196：定位统一为「按 id 优先、按名次之」——`agent_name` 改名 `name`，并新增 `agent_id`。
    "get_agent_info": ["agent_id", "name"],
    "get_dept_info": ["dept_id", "name"],
    "get_role_template": ["role_name"],
    # #453：`room ls` 按成员过滤。定位（room_id / name）在前，过滤（member_names /
    # member_ids / match）在后 —— 先确定「查哪个」，再决定「按谁筛」。
    # #464：`tag` 追加在末尾（标签是过滤条件里最窄的一维，放在成员过滤之后）。
    "get_room_info": ["room_id", "name", "member_names", "member_ids", "match", "tag"],
    "get_task_detail": ["task_id", "event_limit"],
    "get_task_event": ["event_id"],
    "get_time": ["timezone"],
    # #224→#273：`name_or_target` 必填排第一（console `mcp ls` 的 DIRECT 位置参数映射落点）；
    # 其余四个（tool/args/kind/extra）与 `mcp_call` 的有参 list 分支一一对应，保证
    # `mcp ls <url> --tool x` 这类既有用法委托 `mcp_call` 时选项面不收窄。
    "list_mcp_servers": ["name_or_target", "tool", "args", "kind", "extra"],
    "list_role_templates": ["keywords"],
    "list_task_events": ["task_id", "limit", "before_id"],
    # #417：`view`（视角）+ `owner_id`（对象）取代 `assignee`/`reviewer`/`scope`/`mine`/
    # `include_upcoming`。顺序「先视角与对象，后过滤条件（status / title_keyword），
    # 最后开关（open_only）与截断（limit）」——模型先想「看谁的哪一类」，再想怎么筛。
    "list_tasks": ["view", "owner_id", "status", "title_keyword", "open_only", "limit"],
    "load_skill": ["skill_name"],
    "openapi_call": ["target", "action", "tool", "args", "extra"],
    "graphql_call": ["target", "action", "tool", "args", "extra"],
    # #224→#273：`mcp add` 的登记参数按「name → 来源类型 → 连接描述 → 说明 → 凭证 → 覆盖」
    # 排列；`name` 必填在前。
    "save_mcp_server": ["name", "kind", "protocol", "target", "note", "config", "overwrite"],
    # 长期记忆工具（#134）。参数顺序统一「先定位（memory_id / query）、后修改字段、
    # 最后是可选开关」：memory_list 只有开关；memory_update 的 memory_id 必填在最前。
    "memory_create": ["title", "summary", "content", "star_level", "tags"],
    "memory_list": ["include_archived"],
    "memory_read": ["memory_id"],
    "memory_search": ["query", "limit"],
    "memory_update": ["memory_id", "title", "summary", "content", "star_level", "status", "tags"],
    "reload_team": [],
    # #434 团队资源：`upload` 的位置槽 `file_path` 必填在前（console
    # `resource upload <file>` 按声明顺序映射第 0 个位置参数），逻辑路径与说明随后；
    # `download` 的 `resource_id` 必填在前（`resource download <id> [dest]`）；
    # `ls` 按「范围 → 类型 → 人 → 关键词 → 分页」排，与 `list_*` 系口径一致。
    "upload_resource": ["file_path", "resource_path", "description"],
    "list_resources": ["prefix", "mime_type", "creator_id", "keyword", "limit", "offset"],
    "get_resource": ["resource_id"],
    "download_resource": ["resource_id", "dest_path", "overwrite"],
    "delete_resource": ["resource_id"],
    # #315 P0（变化 a）：`save_*` 拆成 `create_*` / `update_*`，参数顺序按新签名重定基线。
    "create_agent": ["name", "role_template_name", "model", "driver", "allow_tools", "allow_skills", "i18n"],
    "update_agent": ["agent_id", "name", "role_template_name", "model", "driver", "allow_tools", "allow_skills", "i18n", "clear_fields"],
    "create_dept": ["name", "responsibility", "manager_name", "parent_name", "member_names", "i18n"],
    "update_dept": ["dept_id", "name", "responsibility", "manager_name", "member_names", "parent_name", "i18n", "clear_fields"],
    "create_role_template": ["name", "soul", "type", "i18n"],
    "update_role_template": ["name", "soul", "type", "i18n"],
    "create_room": ["name", "member_names", "initial_topic", "max_rounds"],
    "update_room": ["room_id", "name", "member_names", "initial_topic", "max_rounds", "clear_fields"],
    "send_chat_msg": ["room_name", "msg", "insert_immediately"],
    "start_chat": ["agent_name"],
    # #158：`update_task` 增加验收人变更能力。顺序「先定位、后流转/评论、最后改验收人」：
    # `task_id` 必填在前；`reviewer_id`（改人）与 `clear_fields`（撤销）在末尾
    # （老参数的位置与顺序一律不动，避免影响既有调用方的填充习惯）。
    # #227（task v3）：追加 5 个工作流参数（老参数位置与顺序不动）。
    # #298：依赖变更 `depends_on` 追加在末尾（老参数位置与顺序一律不动）。
    # #417：v2 兼容层（`new_status`/`reviewer_id`/`clear_fields`/`workflow_action`）删除，
    # `action` 动词接管流转。新顺序「定位 → 动作 + 说明 → 动作参数（`target_stage` 属
    # reject）→ 节点编排 → 依赖」，旧的五段分隔不再存在，故整体重排：
    # `action` 紧跟 `task_id`（它是必读的第二件事），`depends_on` 仍留末尾。
    "update_task": [
        "task_id", "action", "note", "target_stage", "append_stages", "remove_stage_index",
        "reassign_stage", "depends_on",
    ],
    "wake_up_agent": ["agent_name"],
    "web_search": ["query"],
    # #191：`webfetch` 只有一个必填参数 `url`，位置无从调整，仅登记以纳入护栏。
    "webfetch": ["url"],
    # 容器沙箱工具（#109 第 5 步）。参数顺序按「先 ID、后记录编号」：
    # `container_id` 是常规寻址方式，`record_id` 只用于还没有 Docker ID 的预记录。
    "create_container": ["image", "note"],
    "enter_container": ["container_id"],
    "exit_to_host": ["keep_alive"],
    "list_containers": [],
    "delete_container": ["container_id", "record_id"],
    # #203：`container note <id> <text>` 的两个位置参数按这个顺序映射
    # （`_handle_direct` 的 `positional[i] → param_names[i]`），所以 `note` **必须**在
    # `record_id` 之前：调换会让第二个位置参数（说明文本）落到记录编号上。
    # 这条顺序是命令行的对外契约，不是内部风格，动它等于改命令语法。
    "update_container_note": ["container_id", "note", "record_id"],
}


def _live_parameter_order() -> dict[str, list[str]]:
    """现场取每个本地工具的 `parameters.properties` 键序（= 声明顺序，不排序）。"""
    module = _load_snapshot_module()
    module._ensure_src_on_path()

    from service.agentService.toolRegistry import CATEGORY_CONFIG
    from service.funcToolService.funcToolType import get_function_metadata

    order: dict[str, list[str]] = {}
    for tool_name in sorted(CATEGORY_CONFIG):
        # **必须复用脚本里的解析函数**：`tools.py` 之外还有本地工具模块
        # （#154 的 `console` 在 `consoleTool.py`）。两边各写一套 `getattr(tools, ...)`
        # 会让新工具在这条用例里静默跳过，顺序护栏对它失效且不报错。
        func = module._resolve_local_func(tool_name)
        if func is None:  # 非函数意义上的本地工具（如 TSP 的进程内工具）
            continue
        order[tool_name] = list(get_function_metadata(tool_name, func)["parameters"]["properties"])
    return order


def _format_order_diff(expected: dict[str, list[str]], actual: dict[str, list[str]]) -> str:
    """逐工具列出「参数声明顺序」的差异（改前 → 改后），供失败信息用。"""
    lines: list[str] = []
    for tool_name in sorted(set(expected) - set(actual)):
        lines.append(f"[{tool_name}] 基表里有、代码里没有（工具被删了？）")
    for tool_name in sorted(set(actual) - set(expected)):
        lines.append(
            f"[{tool_name}] 代码里新增了工具，基表未登记：实际参数顺序 {actual[tool_name]!r}"
        )
    for tool_name in sorted(set(expected) & set(actual)):
        old, new = expected[tool_name], actual[tool_name]
        if old == new:
            continue
        lines.append(f"[{tool_name}] 参数顺序变化：")
        lines.append(f"  - 旧: {old!r}")
        lines.append(f"  + 新: {new!r}")
        if sorted(old) == sorted(new):
            lines.append("  （集合相同、仅顺序不同 —— 快照看不到这一维，正是本用例要抓的）")
        else:
            lines.append("  （参数集合也变了：新增/删除参数请同步更新基表）")
    return "\n".join(lines)


def test_parameter_declaration_order_matches_baseline():
    """参数**声明顺序**必须与基表一致（快照因 `sort_keys=True` 看不见顺序）。

    这条专治「交换两个非必填参数」：`create_room` 的 `initial_topic` / `max_rounds`
    互换后，快照测试仍会绿，只有本用例会红。
    """
    actual = _live_parameter_order()
    diff = _format_order_diff(_DECLARED_PARAMETER_ORDER, actual)

    assert not diff, (
        "工具参数声明顺序与基表不一致（注意：`tests/fixtures/tool_schema_snapshot.json` "
        "因序列化用了 `sort_keys=True`，**看不到**顺序变化，所以滑到这里才被发现）。\n"
        "若为有意变更，请同步修改本文件顶部的 `_DECLARED_PARAMETER_ORDER`"
        "并在 commit message 里说明为什么调整顺序。\n\n" + diff
    )


def test_parameter_order_baseline_covers_every_snapshot_tool():
    """基表必须与快照里的工具集**完全一致** —— 防止新工具静默绕过顺序护栏。

    没有这条，「加了一个新工具但忘了登记基表」会让顺序护栏悄悄失效（新工具永远不被检查）。
    """
    module = _load_snapshot_module()
    snapshot_tools = set(module.build_snapshot())
    baseline_tools = set(_DECLARED_PARAMETER_ORDER)
    live_tools = set(_live_parameter_order())

    assert baseline_tools == live_tools, (
        f"参数顺序基表与代码里的工具集不一致："
        f"缺 {sorted(live_tools - baseline_tools)}；多 {sorted(baseline_tools - live_tools)}"
    )
    assert snapshot_tools == live_tools, (
        f"快照与代码里的工具集不一致："
        f"快照缺 {sorted(live_tools - snapshot_tools)}；快照多 {sorted(snapshot_tools - live_tools)}"
    )
