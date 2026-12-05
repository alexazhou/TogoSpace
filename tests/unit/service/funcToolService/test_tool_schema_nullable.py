"""#195：`Optional[T]` 不再剥成 `T` —— null 合法性由 schema 自己表达。

## 这两条判据防的是什么

改造前 `python_type_to_json_schema` 把 `Optional[T]` 剥成 `T`，「能不能传 null」在
schema 里丢失，于是校验层用 `_is_ignorable_null` 按**「是否必填」**放行 null。两条线
（默认值 / 注解是否含 None）不重合的 **19 个字段**（非必填、注解不含 None）因此接受
`null`，一路撞到 `NOT NULL constraint failed`，用户看到裸数据库错误。

## 为什么必须**一对**判据（缺一条都会做出错实现）

- `test_field_null_rejected_for_all_non_optional_params`：19 个字段传 null 必拒；
- `test_field_null_accepted_for_all_optional_params`：65 个 `Optional` 字段传 null
  必须**仍放行**。

（两个数字随 #196 更新：19→19 —— 表内 `save_agent.driver` 移出（见下）+ `delete_dept` /
`delete_room` 各新增一个 `dry_run: bool=False` 移入，净变化 0；41→62 见
`OPTIONAL_WITH_DEFAULT` 上方注释。）

只验第一条，会做出「一律拒 null」的实现（`get_time(timezone=null)`、`list_tasks(limit=null)`
这些现网合法用法全被误杀）；只验第二条，则本单的缺陷原封不动。

## 打底纪律（#189 踩过的坑）

判据必须「**合法打底 + 单点注入**」：打底要补齐**全部 required**，否则 `required` 错误
会前置遮住后置的 null 错误，判据假绿。
"""

from __future__ import annotations

import asyncio
import ast as _ast
import inspect
import json
import re
from typing import Any, Union, get_args, get_origin, get_type_hints

import pytest
from types import UnionType

from service.funcToolService import core as funcCore
from service.funcToolService import toolArgsValidation
from service.funcToolService.funcToolType import get_function_metadata
from service.roomService import ToolCallContext

#: 任务单 §1 列出的 19 个字段，#196 后仍为 19 个（移出 `save_agent.driver`、移入两个
#: `dry_run`；**外部锚点**，故意写死，从代码里现算会跟着实现一起漂移）。
#: 口径：默认工具组（33 个工具 / 103 个参数）中「有默认值、但注解不含 None」的参数。
#: （#196 后参数数 95 → 103：+3 个 `clear_fields`、+2 个 `dry_run`、+2 个 `name`、
#: +1 个 `get_dept_info.name`，改名 2 处不计数。）
#:
#: #196 更新（19 → 19，成员有换但数量不变）：新增 `delete_dept.dry_run` / `delete_room.dry_run` 两个
#: `bool=False` 参数，同属「有默认值、注解不含 None」⇒ 必须进本表，否则它们传 null
#: 的行为无人钉住。
#:
#: ⚠️ `save_agent.driver` **在本单移出本表**（-1 出、+2 入 ⇒ 仍 19）。这是本单唯一一处
#: 「原以为要收严、实测必须放宽」的字段，详见报告 §「null 冲突消化 · driver」：
#: PATCH 语义要求「省略 = 保持现值」可表达，而 Python 只有 `None` 默认值能表达它；
#: `driver: str = "tsp"` 会让「只改 model 的 PATCH」把 native 悄悄改回 tsp（本单
#: 实测抓到，见 commit 说明）。改成 `Optional[str] = None` 后，schema 自己声明了
#: nullable ⇒ null ≡ 未传，符合 #195「合法性由 schema 表达」的哲学，不是绕它。
NON_OPTIONAL_BUT_DEFAULTED: list[tuple[str, str]] = [
    ("send_chat_msg", "insert_immediately"),
    ("finish_action", "confirm_no_need_talk"),
    ("delete_dept", "recursive"),
    ("delete_dept", "dry_run"),
    ("delete_room", "dry_run"),
    ("create_task", "description"),
    ("create_task", "priority"),
    ("create_task", "note"),
    # #417：创建即搁置（取代 `status="ON_HOLD"`），`bool=False` 且有默认值
    ("create_task", "hold_on_create"),
    ("update_task", "note"),
    ("get_task_detail", "event_limit"),
    ("list_task_events", "limit"),
    ("list_tasks", "open_only"),
    ("memory_list", "include_archived"),
    ("memory_search", "limit"),
    ("memory_create", "star_level"),
    # #224→#273：MCP 注册表四工具里「有默认值、注解不含 None」的参数（+5 ⇒ 26）。
    ("save_mcp_server", "kind"),
    ("save_mcp_server", "note"),
    ("save_mcp_server", "overwrite"),
    ("list_mcp_servers", "kind"),
    ("set_mcp_server_enabled", "enable"),
    # #434 团队资源：`overwrite` / `limit` / `offset` 有默认值且注解**不含 None**
    # （null ≡ 非法输入，由 schema 拒绝；不是 PATCH 语义）。
    ("download_resource", "overwrite"),
    ("list_resources", "limit"),
    ("list_resources", "offset"),
]

#: 任务单 §4.2 的 41 个 `Optional` 字段 + #196 新增的 21 个 = 62 个，#198 再 +1
#: （`console.payload`）= 63 个，角色模板 PATCH 下沉再 +2（`save_role_template.type/soul`）
#: = **65** 个（同上：写死作外部锚点）。
#:
#: #196 更新（41 → 62，+21）：本单把 save 系列的定位/必填参数改成可选（PATCH 语义要求
#: 「未传」可达），并新增三个 `clear_fields: Optional[list[...]]`（详见报告 §「save 系列
#: required 放开」）。逐条对应：
#:   `update_agent` + name / role_template_name / clear_fields / driver (4)
#:   `update_dept`  + name / responsibility / manager_name
#:                    / member_names / clear_fields                   (5)
#:   `update_room`  + name / member_names / initial_topic
#:                    / clear_fields                                  (4)
#:   `update_task`  + new_status / reviewer_id / clear_fields         (3)
#: （`update_room.initial_topic` 由 `str=''` 改 `Optional[str]=None` 是**必须**的：`''` 无法
#: 区分「未传」与「清空」，而 #195 之后 null 也不再是豁免通道。）
#:
#: ## #198 更新（62 → 63，+1：`console.payload`）
#:
#: 补的是**判据覆盖缺口**，不是功能缺陷：`console(command="help", payload=None)` 一直
#: 是 `success=True`（行为正确），但 `payload: Optional[dict] = None` 这一条从 #195
#: 起就没进本表。缺口的具体危害：**改动前**若有人把 `payload` 改成非 Optional，
#: 62 组不会红（它只遍历清单，清单里没有这个字段）；**改动后**会红，且有两处独立报出
#: —— `test_field_lists_cover_every_optional_param`（签名现算 vs 清单）与
#: `test_console_payload_null_is_accepted`（端到端传 null 被拒）。
#:
#: 为什么是**并入本表**而不是另立一张：
#: - `console` 与其他工具同源（都在 `core.get_func_tool` 注册表里，`payload` 的 schema
#:   由同一个 `get_function_metadata` 产出，形态 `{"type": ["object","null"]}`）；
#: - 另立一张表意味着两张表各自记账，长期必然分叉 —— 而「分叉」正是本单要堵的东西。
#: - 代价只有一个：取函数的方式必须换（`console` 不在 `tools` 模块里，见
#:   `_tool_callable`），这是一次性的、且换完之后对全部 65 条统一。
#:
#: ## 角色模板 PATCH 下沉（63 → 65，+2：`save_role_template.type/soul`）
#:
#: `update_role_template` 保持 PATCH 语义：`type` / `soul` 的注解为 Optional
#: `Optional[str] = None`，schema 随之声明 nullable。新建时仍要求 soul、type 默认
#: USER 的兜底移到工具运行时（与 `save_agent` 的「schema 放开、运行时必填」同口径）。
#:
#: 这张表是**外部锚点**，变化必须显式写在这里 —— 所以本单改动它是有意留痕，
#: 不视为锚点腐化。
OPTIONAL_WITH_DEFAULT: list[tuple[str, str]] = [
    ("console", "payload"),
    ("create_container", "image"),
    ("create_container", "note"),
    ("create_task", "depends_on"),
    ("create_task", "parent_id"),
    ("create_task", "room_id"),
    ("delete_container", "container_id"),
    ("delete_container", "record_id"),
    ("delete_dept", "dept_id"),
    ("delete_dept", "name"),
    ("delete_room", "name"),
    ("delete_room", "room_id"),
    ("get_agent_info", "agent_id"),
    ("get_agent_info", "name"),
    ("get_dept_info", "dept_id"),
    ("get_dept_info", "name"),
    ("get_room_info", "name"),
    # #453：`room ls` 的过滤参数（两个都是 `Optional[list[...]] = None`，
    # 「省略 = 不过滤」是本单的口径，null 行为必须有锚点）。
    ("get_room_info", "member_ids"),
    ("get_room_info", "member_names"),
    ("get_room_info", "room_id"),
    # #464：`tag` 同属「省略 = 不过滤」，也是 `Optional[str] = None`。
    ("get_room_info", "tag"),
    ("get_time", "timezone"),
    ("list_role_templates", "keywords"),
    ("list_task_events", "before_id"),
    ("list_tasks", "limit"),
    # #417：`view` / `owner_id` 取代 `assignee` / `reviewer` / `scope` / `mine` / `include_upcoming`
    ("list_tasks", "owner_id"),
    ("list_tasks", "status"),
    ("list_tasks", "title_keyword"),
    ("list_tasks", "view"),
    # #202：`mcp_call` 的 3 个 `Optional[...] = None` 参数（`action` 有默认值但注解
    # 不含 None，属另一张表）。
    #
    # #314：console 按协议拆分后 `mcp_call` 被 `openapi_call` / `graphql_call` 顶掉
    # （两个工具的签名**逐字相同**：`target` + `action` + 3 个 Optional），所以原来那 3 条
    # 换成 6 条 —— 这不是新增覆盖，是把同一批字段挪到拆分后的真实签名上，否则 63 组会
    # 拿一个已不存在的工具去问 null 合法性（报「未注册」）。
    ("graphql_call", "args"),
    ("graphql_call", "extra"),
    ("graphql_call", "tool"),
    ("openapi_call", "args"),
    ("openapi_call", "extra"),
    ("openapi_call", "tool"),
    ("memory_create", "tags"),
    ("memory_update", "content"),
    ("memory_update", "star_level"),
    ("memory_update", "status"),
    ("memory_update", "summary"),
    ("memory_update", "tags"),
    ("memory_update", "title"),
    # #203：`container note` 的转发目标，3 个参数都是 Optional + None 默认。
    # `note=None` 与空串在 service 层是同一个意思（清空），所以 null 在这里必须
    # 被放行 —— 拦掉它会把「清空」这条合法用法一起打死。
    ("update_container_note", "container_id"),
    ("update_container_note", "note"),
    ("update_container_note", "record_id"),
    # #315 P0（变化 a）：`save_*` 拆成 `create_*` / `update_*`，本清单按新签名重定。
    # 拆分口径：`create_*` 只保留「新建时可省略」的参数（Optional + None 默认）；
    # `update_*` 保留「PATCH 可省略」的参数 + `clear_fields`；`*_id` 定位参数是必填 int
    # ⇒ 不在此表（null 必须被拒，归 `NON_OPTIONAL_BUT_DEFAULTED` 之外的必填口径）。
    ("create_agent", "allow_skills"),
    ("create_agent", "allow_tools"),
    ("create_agent", "driver"),
    ("create_agent", "i18n"),
    ("create_agent", "model"),
    ("update_agent", "allow_skills"),
    ("update_agent", "allow_tools"),
    ("update_agent", "clear_fields"),
    ("update_agent", "driver"),
    ("update_agent", "i18n"),
    ("update_agent", "model"),
    ("update_agent", "name"),
    ("update_agent", "role_template_name"),
    ("create_dept", "i18n"),
    ("create_dept", "member_names"),
    ("update_dept", "clear_fields"),
    ("update_dept", "i18n"),
    ("update_dept", "manager_name"),
    ("update_dept", "member_names"),
    ("update_dept", "name"),
    ("update_dept", "parent_name"),
    ("update_dept", "responsibility"),
    ("create_role_template", "i18n"),
    ("create_role_template", "type"),
    ("update_role_template", "i18n"),
    ("update_role_template", "soul"),
    ("update_role_template", "type"),
    ("create_room", "initial_topic"),
    ("create_room", "max_rounds"),
    ("update_room", "clear_fields"),
    ("update_room", "initial_topic"),
    ("update_room", "max_rounds"),
    ("update_room", "member_names"),
    ("update_room", "name"),
    # #417：`action` 动词取代 `new_status` / `workflow_action`；`reviewer_id` /
    # `clear_fields` 随 v2 验收人兼容层一起删除（改审核人走 `reassign_stage`）。
    ("update_task", "action"),
    ("update_task", "append_stages"),
    # #298：`depends_on: Optional[list[int]] = None`（省略=不改；`[]`=清空）
    ("update_task", "depends_on"),
    ("update_task", "reassign_stage"),
    ("update_task", "remove_stage_index"),
    ("update_task", "target_stage"),
    # #224→#273：MCP 注册表四工具的 Optional + None 默认参数（kind/note/overwrite 等
    # 「有默认值但注解不含 None」的进 NON_OPTIONAL_BUT_DEFAULTED 另一张表）。
    ("save_mcp_server", "name"),
    # kind（来源类型）与 protocol（MCP 传输方式）拆成两字段：protocol 为
    # `Optional[str] = None`（非 kind=mcp 时必须留空，null 是合法输入）。
    ("save_mcp_server", "protocol"),
    ("save_mcp_server", "config"),
    ("save_mcp_server", "target"),
    ("delete_mcp_server", "name"),
    ("list_mcp_servers", "name_or_target"),
    ("list_mcp_servers", "args"),
    ("list_mcp_servers", "extra"),
    ("list_mcp_servers", "tool"),
    ("set_mcp_server_enabled", "name"),
    # #434 团队资源：7 个 Optional + None 默认参数（upload 2 / list 4 / download 1）。
    ("upload_resource", "resource_path"),
    ("upload_resource", "description"),
    ("list_resources", "prefix"),
    ("list_resources", "mime_type"),
    ("list_resources", "creator_id"),
    ("list_resources", "keyword"),
    ("download_resource", "dest_path"),
]


def _ctx(tool_name: str) -> ToolCallContext:
    return ToolCallContext(agent_id=1, team_id=1, tool_name=tool_name)


def _declared_types(prop: dict) -> set[str]:
    declared = prop.get("type")
    if isinstance(declared, str):
        return {declared}
    return {item for item in declared or [] if isinstance(item, str)}


def _sample(prop: dict) -> Any:
    """按 schema 造一个**合法**值（按非 null 分支造）。"""

    if "enum" in prop:
        return prop["enum"][0]
    any_of = prop.get("anyOf")
    if isinstance(any_of, list):
        inner = [branch for branch in any_of if branch != {"type": "null"}]
        return _sample(inner[0]) if inner else "x"
    types = _declared_types(prop) - {"null"}
    type_name = next(iter(types)) if types else None
    if type_name == "array":
        return [_sample(prop.get("items") or {})]
    if type_name == "object":
        return {}
    return {"string": "x", "integer": 1, "number": 1.5, "boolean": True}.get(type_name, "x")


def _parameters(tool_name: str) -> dict:
    func_tool = funcCore.get_func_tool(tool_name)
    assert func_tool is not None, tool_name
    return get_function_metadata(tool_name, func_tool.callable)["parameters"]


def _tool_callable(tool_name: str):
    """按名字取工具的真实可调用对象（**唯一**取函数入口）。

    为什么不用 `getattr(tools, tool_name)`（#198）：`console` **不在 `tools` 模块里**，
    它定义在 `service.funcToolService.consoleTool`（`hasattr(tools, "console")` 为 False）。
    `getattr` 写法对 62 条里的 23 个工具恰好成立，于是「换一种取法」这件事一直没被触发 ——
    直到要把 `console` 纳进来才炸。

    为什么用注册表而不是给 `console` 开特例：开特例意味着两张清单各自记不同的取法，
    长期必然分叉。注册表是**唯一事实源**，对全部 63 条统一。

    ⚠️ **必须先 load**：未 load 时 `get_func_tool` 返回 `None`（实测）。本文件有
    `_loaded_tools` autouse fixture 保证，这里的 `assert` 是兜底 —— 报「未加载」而不是
    让上层 `AttributeError` 指向一个和根因无关的地方。
    """
    func_tool = funcCore.get_func_tool(tool_name)
    assert func_tool is not None and func_tool.callable is not None, (
        f"取不到工具 {tool_name!r} 的可调用对象："
        f"「未注册」与「未 load」都会走到这里（本文件应先经 `_loaded_tools` fixture）"
    )
    return func_tool.callable


#: 两组建的**代表项**：用来判定「注册表加载完整」。
#:
#: 为什么不用「注册表条数 > 0」：注册表是两个 dict（`_func_tools` 33 个 + 容器组 5 个），
#: 只 load 前一组时条数仍是 33 > 0，而容器组整组缺失 —— 实测其中 4 个字段正在
#: `OPTIONAL_WITH_DEFAULT` 里（`create_container.image/note`、
#: `delete_container.container_id/record_id`）。条数会骗人，代表项不会。
_LOAD_PROBES: tuple[tuple[str, str], ...] = (
    ("console", "默认组（_func_tools）"),
    ("create_container", "容器组（_container_func_tools）"),
)


def _registered_tool_names() -> list[str]:
    """**注册面**的全部工具名（两组都算，不受 D2 暴露面开关影响）。

    ⚠️ 这里**不能用 `funcCore.get_tools()`** —— 那是**暴露面**：
    `get_tools()` 会按 D2 开关（`resolve_effective_visibility(...).tool_visible`）
    过滤掉被 `console` 收敛的 16 个原工具。实测 D2 隐藏模式（`TOGOSPACE_KEEP_LEGACY_ADMIN_TOOLS=0`）下
    `get_tools(include_container_tools=True)` 只剩 22 个，现算会少 36 条，
    于是 `stale` 报「清单过期 36 项」—— **完全是误报，且指令是错的**
    （会让人去删正确的清单项）。

    判据要的是「**注册了哪些工具**」（签名事实），与「**暴露给模型哪些**」（D2 策略）
    是两个维度。用后者算前者，等于让一个开关决定判据结论。

    ⚠️ 也**不能调 `load_func_tools()` / `load_container_func_tools()` 来取名字**：
    那两个函数会**重建注册表**（`_func_tools = {}` 后重新填），于是「未加载」这个
    被测状态会被自己的枚举动作抹掉 —— 自检永远绿，等于没写（本单实测：第一版
    就是这么错的，`default_only` / `container_only` 两种状态都算出 63 条）。

    所以只能**只读**私有 dict，不做任何加载。读私有在这里是必要的：判断「加载了吗」
    不能用「能加载」的接口。`getattr(..., {})` 兜底是为了让名字改动时报空列表
    （随后 `_LOAD_PROBES` 自检会报「未加载完整」），而不是 `AttributeError`。
    """
    names = list(getattr(funcCore, "_func_tools", {}))
    names.extend(getattr(funcCore, "_container_func_tools", {}))
    return names


def _declared_optional_pairs() -> set[tuple[str, str]]:
    """从**真实签名**现算「有默认值 且 注解含 None」的全部参数（同一个口径）。

    这是双向闭环的「现算」一侧。口径必须与清单注释里写的一致：
      - 跳过 `_context` 等私有参数；
      - 必须有默认值（`p.default is not empty`）；
      - 注解是 `Union[X, None]`（含 `Optional[X]` 与 `X | None` 两种写法）。

    ⚠️ **先自检加载完整**（#198 第二版修的就是这里）：两组各断一个代表项。
    不自检的后果实测过 —— 注册表没加载全时，现算集合偏小，`stale` 会报
    「清单有过期项」，把人引去删正确的清单项（其中 4 条是容器工具的唯一覆盖）。
    那比「判据不红」更糟：**判据给出错误指令**。
    """
    loaded = set(_registered_tool_names())
    missing_groups = [
        f"{name}（{label}）" for name, label in _LOAD_PROBES if name not in loaded
    ]
    assert not missing_groups, (
        "注册表未加载完整，现算结果不可信（会在下面报出假的「清单过期」）：\n  "
        + "\n  ".join(missing_groups)
        + "\n本文件应有 `_loaded_tools` autouse fixture 先 load 两组；"
        "若是手动跑探针，请先调 `load_func_tools()` + `load_container_func_tools()`。"
    )

    computed: set[tuple[str, str]] = set()
    for name in sorted(loaded):
        func = _tool_callable(name)
        hints = get_type_hints(func)
        for param_name, param in inspect.signature(func).parameters.items():
            if param_name.startswith("_"):
                continue
            if param.default is inspect.Parameter.empty:
                continue
            hint = hints[param_name]
            origin = get_origin(hint)
            if origin in (Union, UnionType) and type(None) in get_args(hint):
                computed.add((name, param_name))
    return computed



#: schema 层拒绝文案的固定前缀 —— **从源码 import，本文件不再抄一份**。
#:
#: ⚠️ **不能只看 `error_code`**：`save_agent` / `save_dept` / `save_room` / `delete_dept` /
#: `delete_room` 的 `required` 在 #196 后为空（PATCH 语义要求「未传」可达），必填校验
#: 下移到运行时，且运行时给出的码**与 schema 层同码**（小马哥 12:02 硬条件 1）。
#: 于是「两个定位参数都不给」在运行时被拒时也会带 `invalid_tool_args` ——
#: 只看码会把 27 个合法 null 注入判成「被 schema 误拒」（本单实测）。
#: 判据要问的是「**schema 层**放不放行 null」，所以必须同时匹配层文案。
#:
#: ⚠️ 单一来源（小马哥 23:08 第②件）：这里**不再硬编码**，改为从
#: `toolArgsValidation.SCHEMA_LAYER_MARK` 取。原来本文件与 `test_tool_args_validation.py`
#: 各硬编码一份同样的字符串 —— 文案一改，两份常量一起改，判据照样绿，等于没测。
SCHEMA_LAYER_MARK = toolArgsValidation.SCHEMA_LAYER_MARK


def test_schema_layer_mark_matches_the_message_actually_emitted() -> None:
    """meta 断言（小马哥 23:08 第①件）：常量与 schema 层**真实产出**的文案同源。

    为什么需要这条兜底：第②件把常量收敛成单一来源后，「常量本身写错」或「文案改了但
    常量没改」仍然不会被任何用例发现 —— 因为 63 组只是拿常量去 `in` 匹配，
    两边一起漂就一起绿。这里**构造一次必被 schema 层拒的调用**（`create_task` 的
    `description` 传 `null`，它非 `Optional` 且非 `str`），直接断言：

      1. `error_code == INVALID_TOOL_ARGS`（层码没丢）
      2. `SCHEMA_LAYER_MARK in message`（常量真的出现在真实文案里）

    这条**不依赖** 63 组、19 组或任何一组的语义方向，只问「文案长什么样」。
    """

    async def _run() -> dict:
        return await funcCore.run_tool_call(
            json.dumps({"title": "t", "assignee_id": 38, "description": None}),
            _ctx("create_task"),
        )

    result = asyncio.run(_run())

    assert result.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS, (
        f"`create_task(description=None)` 应被 schema 层以 invalid_tool_args 拒绝，实际：{result}"
    )
    assert SCHEMA_LAYER_MARK in result.get("message", ""), (
        f"SCHEMA_LAYER_MARK={SCHEMA_LAYER_MARK!r} 没有出现在真实拒绝文案里："
        f"{result.get('message')!r} —— 常量与实际文案不同步"
    )


def _declares_nullable(prop: dict) -> bool:
    """schema 是否声明了 `null` 是合法值（**读源头**，不看文案、不看层）。

    ⚠️ **不许写成 `{"type": "null"} in prop.get("anyOf", [])`**：那是字典精确相等，
    只要 schema 生成器给 null 支补一个 `description` / `title` 就漏判，而漏判的正好是
    风险最高的那两条（`create_task.status` / `list_tasks.scope`，`Optional[Literal[...]]`，
    `_flatten_nullable` 专门为它们留了不扁平化分支）。实测反例：

        {"anyOf": [..., {"type": "null", "description": "未指定"}]}   → 精确相等为 False

    所以按字段判：`branch.get("type") == "null"`。两种形态都要认：

    - `{"type": ["string", "null"]}`                       ← `initial_topic` / `driver`
    - `{"anyOf": [{"enum": [...], "type": "string"}, {"type": "null"}]}` ← 上面那两条
    """
    declared = prop.get("type")
    if isinstance(declared, list) and "null" in declared:
        return True
    any_of = prop.get("anyOf")
    return isinstance(any_of, list) and any(
        isinstance(branch, dict) and branch.get("type") == "null" for branch in any_of
    )


async def _inject_null_schema_layer(tool_name: str, param_name: str) -> None:
    """**只在 schema 层**注入 `null`，不走端到端（不经过 `run_tool_call`）。

    与 `_inject_null` 分开是结构上的隔离，不是风格偏好：

    63 组的结论是「schema 声明并放行 null」。若它和 19 组共用 `_inject_null`
    （那个 helper 走 `run_tool_call` 端到端），就共用「走端到端」这个前提 ——
    哪天有人给 `_inject_null` 加个参数或改内部，63 组会**静默回到端到端**，而 63 组
    自己一行代码都没动过。独立函数把这条耦合物理切断，守卫判据
    （`test_optional_group_does_not_go_through_end_to_end`）只是防止有人再合并回去。

    ⚠️ **必须合法打底**（#189 踩过的坑）：把全部 `required` 填上再单点注入 null。
    不打底时 required 错误会**前置遮住** null 的结论（`update_task` 只传
    `{"clear_fields": None}` 会先报「缺少必填参数 task_id」），判据假红/假绿。

    三条断言缺一不可：
      ① `schema is not None` —— 否则下面两条都在空转（`validate_tool_args` 取不到
         schema 时**也返回 None**，只断言「放行」会让 schema 整段删掉还全绿）；
      ② `_declares_nullable(prop)` —— **真正被测的事实**，读注解层，不依赖文案；
      ③ `validate_tool_args(... ) is None` —— 校验器确实放行。
    """
    func_tool = funcCore.get_func_tool(tool_name)
    assert func_tool is not None, f"{tool_name} 未注册"
    func = func_tool.callable

    schema = toolArgsValidation.get_tool_parameters_schema(tool_name, func)
    assert schema is not None, f"{tool_name}.{param_name} 取不到 schema，判据无法成立"  # 锚点①

    prop = schema["properties"][param_name]
    assert _declares_nullable(prop), (  # 锚点②
        f"{tool_name}.{param_name} 的 schema 未声明 null 合法：{prop!r}"
    )

    # 合法打底：补齐全部 required，再单点注入 null。
    required = list(schema.get("required") or [])
    assert param_name not in required, f"{tool_name}.{param_name} 是必填参数，不属于本判据"
    args: dict[str, Any] = {
        name: _sample(schema["properties"][name]) for name in required
    }
    args[param_name] = None

    assert toolArgsValidation.validate_tool_args(  # 放行
        tool_name, args, func=func
    ) is None, f"{tool_name}.{param_name} 传 null 被 schema 层拒了"


def _rejected_by_schema(result: dict) -> bool:
    """该返回体是否由 **schema 层**（而非运行时必填校验）拒绝。"""
    return (
        result.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS
        and SCHEMA_LAYER_MARK in result.get("message", "")
    )


async def _inject_null(tool_name: str, param_name: str) -> dict:
    """合法打底（补齐全部 required）+ 单点注入 `null`，返回工具调用结果。"""

    parameters = _parameters(tool_name)
    required = list(parameters.get("required") or [])
    assert param_name not in required, f"{tool_name}.{param_name} 是必填参数，不属于本判据"

    args = {name: _sample(parameters["properties"][name]) for name in required}
    args[param_name] = None
    return await funcCore.run_tool_call(json.dumps(args), _ctx(tool_name))


@pytest.fixture(autouse=True)
def _loaded_tools():
    funcCore.load_func_tools()
    funcCore.load_container_func_tools()
    toolArgsValidation.clear_schema_cache()
    yield
    toolArgsValidation.clear_schema_cache()


def test_field_lists_match_signatures() -> None:
    """两张写死清单的每一项都必须与真实签名一致（防清单腐化：改签名后判据还在验旧字段）。

    ⚠️ 这条是**单向**的：它只问「清单里的项，签名是否仍然合法」，**从不问**
    「签名里合法但清单没有的项，是不是漏了」。

    ⇒ 清单少一项、少十项，只要剩下的都合法，它永远绿。缺口由此而来（#198 的
    `console.payload` 就是这么漏掉的：`payload: Optional[dict] = None` 从 #195 起
    就合法，但没人把它加进清单）。

    反向由 `test_field_lists_cover_every_optional_param` 补 —— 两条必须都在：
    这条保证「清单不透支」，那条保证「清单不遗漏」。
    """

    for tool_name, param_name in NON_OPTIONAL_BUT_DEFAULTED + OPTIONAL_WITH_DEFAULT:
        func = _tool_callable(tool_name)
        hints = get_type_hints(func)
        param = inspect.signature(func).parameters[param_name]
        assert param.default is not inspect.Parameter.empty, (tool_name, param_name)

        origin = get_origin(hints[param_name])
        has_none = origin in (Union, UnionType) and type(None) in get_args(hints[param_name])
        expected = (tool_name, param_name) in OPTIONAL_WITH_DEFAULT
        assert has_none is expected, (tool_name, param_name, hints[param_name])

    # #315 P0（变化 a）：删掉 4 个 `overwrite`（字段已删）⇒ 26 → 22。
    # #417：-2（`list_tasks.include_upcoming` / `list_tasks.mine` 随 v2 兼容层删除）
    #       +1（`create_task.hold_on_create` 取代 `status="ON_HOLD"`）⇒ 22 → 21。
    # #434：+3（`download_resource.overwrite` / `list_resources.limit` / `.offset`）⇒ 24。
    assert len(NON_OPTIONAL_BUT_DEFAULTED) == 24
    # #314：88 - 3（`mcp_call` 的 args/extra/tool）+ 6（`openapi_call` / `graphql_call`
    # 各 3 个同名字段）= 91。
    # #315 P0（变化 a）：`save_*` 拆分后 Optional+默认参数 91 → 99。
    # #417：-10（`create_task.reviewer_id/stages/status`、`list_tasks.assignee/reviewer/scope`、
    #       `update_task.clear_fields/new_status/reviewer_id/workflow_action` 删除）
    #       +3（`list_tasks.view`/`owner_id`、`update_task.action` 新增）⇒ 99 → 92。
    # #434：+7（团队资源 upload 2 / list 4 / download 1）⇒ 92 → 99。
    # #453：+2（`get_room_info.member_names` / `.member_ids`）⇒ 99 → 101。
    # #464：+1（`get_room_info.tag`）⇒ 101 → 102。
    assert len(OPTIONAL_WITH_DEFAULT) == 102


def test_field_lists_cover_every_optional_param() -> None:
    """**双向闭环**：从真实签名现算的集合，必须与两张清单的并集**逐项相等**。

    这条是真正堵住缺口的一条（#198）。原来的 `test_field_lists_match_signatures`
    只做「清单 → 签名」一个方向，清单漏项它抓不到：它遍历的是**清单**，清单里没有的
    字段根本不会被它看到。

    两个方向都要断，因为漏判的方向不同：
      - **现算有 / 清单无** = 漏收。新加了一个 `Optional` 参数、或者把某个参数从
        `X = <默认>` 改成 `Optional[X] = None`，而清单没跟上 ⇒ 该字段的 null 行为
        **无人钉住**。`console.payload` 就是这一种（#198 修复对象）。
      - **清单有 / 现算无** = 过期。某参数被改成非 Optional、或者被删掉，清单还留着
        ⇒ 判据在验一个不存在的字段（`test_field_lists_match_signatures` 能抓这一种，
        这里再抓一次是兜底：万一有人把那条删了，闭环仍在）。

    口径说明：现算侧 `_declared_optional_pairs()` 与清单注释里写的口径逐条对齐
    （跳过私有参数 / 必须有默认值 / `Union[X, None]` 两种写法都认）。
    """
    computed = _declared_optional_pairs()
    # 两侧必须分开比，不能拿「两表并集」跟现算集合比：
    #   - 漏收（missing）要拿**并集**比 —— 落在任何一张表里都算已登记；
    #   - 过期（stale）只能拿 `OPTIONAL_WITH_DEFAULT` 比 —— `NON_OPTIONAL_BUT_DEFAULTED`
    #     的定义就是「注解**不含** None」，它天然不在现算集合里，用并集比会把 19 条全判成过期。
    listed_both = set(NON_OPTIONAL_BUT_DEFAULTED) | set(OPTIONAL_WITH_DEFAULT)
    listed_optional = set(OPTIONAL_WITH_DEFAULT)

    missing = sorted(computed - listed_both)
    stale = sorted(listed_optional - computed)

    assert not missing, (
        "这些参数「有默认值 且 注解含 None」，但两张清单里都没有 ⇒ 它们的 null 行为无人钉住：\n"
        + "\n".join(f"  {tool}.{param}" for tool, param in missing)
        + "\n请加进 `OPTIONAL_WITH_DEFAULT`（这是外部锚点，改动要显式留痕）。"
    )
    assert not stale, (
        "这些清单项在真实签名里已不成立（参数被删 / 改成非 Optional / 已无默认值）：\n"
        + "\n".join(f"  {tool}.{param}" for tool, param in stale)
        + "\n\n⚠️ 先排除「注册表没加载全」再动手：`_declared_optional_pairs()` 已在开头断过两组"
        "\n   代表项（`console` / `create_container`），走到这里说明两组都在。若你是在"
        "\n   子集环境下（只 load 一组、或绕开了 `_loaded_tools` fixture）看到这条，"
        "\n   **不要删清单项** —— 那份清单是对的，缺的是加载。"
        "\n   确认签名真的变了，才从 `OPTIONAL_WITH_DEFAULT` 里删掉。"
    )



@pytest.mark.asyncio
async def test_field_null_rejected_for_all_non_optional_params() -> None:
    """19 个「有默认值但注解不含 None」的字段传 `null` ⇒ 全部 `invalid_tool_args`。

    这是本单的正面判据。改造前这 19 个**全部放行**（`_is_ignorable_null` 按「非必填」
    豁免），`create_task.description=null` / `note=null` 会一路走到数据库
    `NOT NULL constraint failed`。
    """

    failures: list[str] = []
    for tool_name, param_name in NON_OPTIONAL_BUT_DEFAULTED:
        result = await _inject_null(tool_name, param_name)
        if not _rejected_by_schema(result):
            failures.append(f"{tool_name}.{param_name} 未被 schema 拒：{result}")

    assert not failures, "以下字段传 null 仍被放行：\n" + "\n".join(failures)


@pytest.mark.asyncio
async def test_field_null_accepted_for_all_optional_params() -> None:
    """63 个 `Optional` 字段传 `null` ⇒ 全部**不得**报 `invalid_tool_args`（防「修过头」）。

    这些是现网合法用法（`{"timezone": null}` 走默认时区等）。把 null 一律拒掉会同时
    打挂它们，且没有任何现有用例会红 —— 所以这条判据不能省。

    注意断言的是「**不是** `invalid_tool_args`」而不是「`success is True`」：参数合法
    不代表业务成功（例如 `list_tasks` 三个过滤条件都不给会报 missing_target），本判据
    只管**校验层**放不放行。
    """

    failures: list[str] = []
    for tool_name, param_name in OPTIONAL_WITH_DEFAULT:
        try:
            await _inject_null_schema_layer(tool_name, param_name)
        except AssertionError as exc:
            failures.append(str(exc))

    assert not failures, "以下 Optional 字段的 null 合法性问题：\n" + "\n".join(failures)


@pytest.mark.asyncio
async def test_console_payload_null_is_accepted() -> None:
    """`console.payload` 传 `null` ⇒ 必须放行（#198 补的判据覆盖缺口）。

    为什么这条单独写、不并进 63 组的行为判据：63 组是**逐字段同口径**跑的
    （`_inject_null_schema_layer` 对每个 `(tool, param)` 做同样三件事），
    `console.payload` 并进去之后**也会被它覆盖**。这条补的是**另一层**：

    - 63 组走的是 schema 层（`get_tool_parameters_schema` + `validate_tool_args`）；
    - 这条走**端到端**（`run_tool_call`），验的是「模型真的这样调用时能不能过」。

    两层都要，因为它们的失败方式不同：schema 层对、运行时把 null 当非法值处理，
    63 组不会红而这条会。

    只断言「**不是** `invalid_tool_args`」，**不断言 `success is True`** —— 参数合法
    ≠ 业务成功（与 63 组现有口径一致）。具体到 `console(command="help", payload=None)`，
    实测 `success=True`，但这条判据不该依赖那个事实：`help` 的输出格式若变，
    这条会变成在测 help 而不是在测 null 通道。
    """
    result = await funcCore.run_tool_call(
        json.dumps({"command": "help", "payload": None}),
        _ctx("console"),
    )

    assert result.get("error_code") != toolArgsValidation.INVALID_TOOL_ARGS, (
        f"`console(command='help', payload=None)` 被拒了 —— payload 是 Optional，"
        f"null 必须等同于未传：{result}"
    )


@pytest.mark.asyncio
async def test_optional_enum_param_keeps_null_accepted() -> None:
    """`Optional[Literal[...]]` 的 null 必须放行（扁平化陷阱的钉子）。

    `update_task.action` / `list_tasks.view` 的 schema 是
    `{"anyOf": [{"enum": [...], "type": "string"}, {"type": "null"}]}`。
    若把这种形态扁平化成 `{"enum": [...], "type": ["string", "null"]}`，jsonschema 会
    对 `null` 实例先查 `enum`（null 不在其中）而报错 ⇒ 这两个合法用法被误杀。
    这条用例同时证明「`anyOf` 分支里的 enum 仍能拦住野值」（不是用「放行一切 null」
    换来的）。

    #417：原用 `create_task.status` / `list_tasks.scope`，两字段随 v2 兼容层删除；
    换成同一形态的两个现役字段（`Optional[Literal[...]]` + 默认 None）。
    """

    for tool_name, param_name in (("update_task", "action"), ("list_tasks", "view")):
        accepted = await _inject_null(tool_name, param_name)
        assert accepted.get("error_code") != toolArgsValidation.INVALID_TOOL_ARGS, accepted

    # 同一字段喂野字符串仍必须被拦（enum 没丢）。
    illegal = await funcCore.run_tool_call(
        '{"task_id": 1, "action": "__not_an_action__"}', _ctx("update_task")
    )
    assert illegal.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS, illegal
    # 文案必须与 #195 之前**逐字同形**：「只能取 [...] 之一」，而不是
    # 「不满足 anyOf 约束 [{'enum': ..., 'type': 'string'}, {'type': 'null'}]」。
    # 后者是 #195 首版引入的可见退化（38 的 S1）：anyOf 把 enum 的文案盖住了。
    # `_describe` 里由 `_unwrap_nullable_any_of` 把 Optional 形态降回内层约束来保住文案。
    assert "只能取" in illegal["message"], illegal
    assert "anyOf" not in illegal["message"], illegal
    assert "'claim'" in illegal["message"] and "'cancel'" in illegal["message"], illegal

    # 另一字段（`list_tasks.view`）同形：放行 null 不等于放行野值。
    illegal_view = await funcCore.run_tool_call(
        '{"view": "__not_a_view__"}', _ctx("list_tasks")
    )
    assert illegal_view.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS, illegal_view
    assert "'holding'" in illegal_view["message"], illegal_view


# --------------------------------------------------------------------------- #
# 4.3 / 4.4：`description` 与 `required` 零漂移
# --------------------------------------------------------------------------- #

#: 基线 `e2d633036091ff7f157f5318ff14c05272ea235d` 上实测的
#: 「全部 38 个工具的 description + 全部参数（当时 100 个）的 description + 工具级 required」
#: 的 sha256 摘要（排序后 JSON 序列化）。**故意写死**：这是外部锚点，不是从当前代码
#: 现算的（现算会跟着实现一起漂移，等于没断言）。
#:
#: 为什么不只依赖 `tests/fixtures/tool_schema_snapshot.json`：那份快照要用
#: `scripts/tool_schema_snapshot.py --update` 更新，如果谁「改了 description + 顺手
#: update 快照」，快照用例会绿。这条摘要要求**任何** description / required 变化都必须
#: 显式改这个常量，改的时候才会看见「我在动模型的接口说明」。
#:
#: #196 更新（100 → 108 参数，digest 重算）——**这是本单唯一一次动 #195 的锚点**，
#: 理由与代价见报告 §「为何动 #195 的 BASELINE_TEXT_DIGEST 锚点」。要点：
#:   1. 参数数 100 → 108（+8）。实测差集（新树 vs `5d231bf0` 旧树，逐工具）：
#:      `save_agent`  +`clear_fields`
#:      `save_dept`   +`clear_fields`
#:      `save_room`   +`clear_fields`
#:      `delete_dept` +`dry_run`
#:      `delete_room` +`dry_run`
#:      `get_dept_info`  +`name`（原仅 `dept_id`）
#:      `get_agent_info` +`agent_id` `name`，-`agent_name`（净 +1）
#:      `get_room_info`  +`room_id` `name`，-`room_name`（净 +1）
#:      合计 +8；**两个改名**（`agent_name`→`name`、`room_name`→`name`）是唯一被删的参数。
#:   2. 工具级 required 只在 5 处变化（其余 33 个工具 required 一字未动）：
#:      `save_agent`  `["name","role_template_name"]` → `[]`
#:      `save_dept`   `["name","responsibility","manager_name","member_names"]` → `[]`
#:      `save_room`   `["name","member_names"]` → `[]`
#:      `delete_dept` `["name"]` → `[]`
#:      `delete_room` `["name"]` → `[]`
#:      前三个是 PATCH 语义要求「未传」可达（报告 §「save 系列 required 放开」）；
#:      后两个是「按 id 删 / 按名删二选一」，单给 name 才是必填是错的（dry_run 也一样）。
#:   3. 逐条 description 与其余 35 个工具的 required **仍逐字不变**——这条锚点的语义
#:      没有被稀释，只是随接口扩容重算了基线。
#: 复核方式（可复现）：`git show 5d231bf0:src/...` 旧树算得 100 参数 /
#: digest `10a72bd6…`，与旧常量逐字相同 ⇒ 本单没有在「顺手」改 description。
#:
#: #196 P2 再次重算（`6365f3f7…` → `7ab24aee…`）：**只有一处 description 变化**，
#: `console.command` 末尾加「任意命令加 --help / -h 可看该命令的参数清单。」
#: 理由：P2 让 `--help` / `-h` 在任意位置可用（draft D12），这是模型必须知道的能力，
#: 不写进工具说明等于「实现了但没人知道」。工具数与参数数不变（38 / 108），
#: required 不变 —— 已实测快照 diff 里只有 `[console.command] 参数说明变化` 一条。
#:
#: 角色模板 PATCH 下沉再次重算（`7ab24aee…` → `06ef7b7c…`）：`save_role_template`
#: 的 `type` / `soul` 改成 Optional，工具级 required 从 `["name","type","soul"]`
#: 变为 `["name"]`；同时 `type` / `soul` 的参数说明改写为「新建必填 / 更新时省略
#: 保持现值」。`save_agent.name` 的说明补充「同名多行 ⇒ ambiguous_target」。
#: 工具数与参数数不变（38 / 108）。
#:
#: #202 重算（`a0dc4b19…` → `c62aa930…`）：**新增一个工具** `mcp_call`（6 个参数），
#: 其余 38 个工具的 description / required **一字未动**。工具数 38 → 39、参数数
#: 108 → 114，全部增量来自 `mcp_call`（`target` 必填；`action` 有默认值但不含 None；
#: `tool` / `args` / `kind` / `extra` 四个可选）。复核方式同 #196：把本常量换回旧值
#: 跑本用例，diff 里只应出现 `[mcp_call]` 一项。
#:
#: #202 复验重算（`c62aa930…` → `4fa78af7…`）：**只改 `mcp_call.extra` 一个参数的说明**，
#: 工具数 / 参数数 / 全部 required 不变（39 / 114）。原因：验收打回项 B4 实测确认
#: `kind=openapi` 下 `extra={"head": N}` 被上游静默忽略（`_handle_openapi_mode` 不把
#: `--head` 传给 `execute_openapi`，数组响应也照样返回全量），原说明却把 `head` 当示例
#: 在教模型用。改后说明写清 `head` 的适用范围与 `raw` / `toon` 的失效，并新增
#: `mcp_unsupported_extra` / `mcp_invalid_extra` 两个错误码。快照同步用
#: `python scripts/tool_schema_snapshot.py --update` 更新，diff 应只有 `[mcp_call.extra]` 一项。
#:
#: #273 重算（`24bedf14…` → 见下）：新增 4 个 MCP 注册表工具（save 6 参 / delete 1 参 /
#: list 5 参 / set 2 参，共 14 参）+ 改写 `mcp_call` 工具说明（注册表解析段：命中替换
#: target/kind + 注入凭证引用、`resolved_from_registry`/`name` 恒出现、
#: `mcp_name_kind_conflict` / `mcp_server_disabled`）。既有 40 个工具的
#: description / required 一字未动（快照结构化 diff 应只含 4 个新工具 + `mcp_call`）。
#: 工具数 40 → 44、参数数 125 → 139。快照同步 `python scripts/tool_schema_snapshot.py --update`。
#:
#: #273 打回修复（`1bb20f8b…` → 见下）：措辞修正——①「注册表别名」全部改「注册表
#: name」（`mcp_call.target`/`kind`、`save_mcp_server.overwrite`、`list_mcp_servers.kind`）；
#: ②删除「禁用⇒该 server 工具从可用工具列表消失」的不实描述（注册表从不进工具列表，
#: 无结构落地；三处：`set_mcp_server_enabled` / `mcpRegistryService.set_enabled` /
#: console help `mcp enable/disable`），改为如实写「禁用的落地语义=`mcp_call` 报
#: `mcp_server_disabled`」。工具数 44、参数数 139 不变。
#:
#: #277 重算（`adbf048a…` → 见下）：凭证改**原样存值**（Operator 20:21 需求）——
#: `save_mcp_server` 的 `config` 说明改写（不再要求 env: 引用、明文直接入库、
#: 查看面只见掩码）；`mcp_call` 注册表解析段说明同步（凭证值明文注入、出口打码）。
#: 工具数 44、参数数 139 不变。
#:
#: #279 重算（`39e8272a…` → 见下）：`credentials` → `config` 字段改名（Operator
#: 2026-11-16 00:04 需求，内容结构不变）——`save_mcp_server.config` 与 `mcp_call`
#: 相关参数名/说明同步改名；**工具数 44、参数数 139 不变**（纯改名，零增删参数）。
#:
#: kind/protocol 拆分重算（`15d263fc…` → 见下）：`save_mcp_server` 新增
#: `protocol: Optional[str] = None`（MCP 传输方式 stdio/sse/streamable_http，仅
#: kind=mcp 有意义，其余 kind 必须留空），`kind` / `target` / `config` 说明同步
#: 重写；**工具数 44、参数数 139 → 140**（+1 可选参数）。
#: #281 重算（`e9083278…` → `e15daaec…`）：**只有两处参数 description 变化**，
#: `mcp_call.extra` 与 `list_mcp_servers.extra` 各加一段「**不支持 session 开关**
#: （`--session` / `--session-start` / `--session-stop` / `--session-list`）：依赖 mcp2cli
#: 起会话 daemon（`sys.executable -c`），打包产物里没有 Python 解释器 ⇒ 起不来，传了直接
#: 报 mcp_unsupported_extra」（Operator 2026-11-16 02:27 追加范围）。**工具数 44、
#: 参数数 140 均不变**；其余 42 个工具的 description / required 逐字未动。
#:
#: #292 重算（`e15daaec…` → `bb47a715…`）：`exit_to_host` 新增
#: `keep_alive: bool = False` 并重写 description（保活挂起/五格文案的来源说明），
#: **工具数 44、参数数 140 → 141**（+1 可选参数）；其余 43 个工具的
#: description / required 逐字未动。
#: #298 重算（`bb47a715…` → `41db25ed…
#: 41db25edab3087e61fd4830ab00b8af7d4b724ae7df721c5b3793d52f11e369e`）：`update_task` 新增依赖变更能力——
#: ①工具说明扩写（`new_status`/`workflow_action`/节点调整/验收人变更/**依赖变更**五类意图
#: 互斥，`depends_on` 三态：省略=不改 / `[]`=清空 / `[..]`=整体替换）；②新增参数
#: `depends_on: Optional[list[int]] = None`（**工具数 44 不变、参数数 141 → 142**、
#: 全部 required 不变）。其余工具 description / required 逐字未动——复核方式：
#: 在 rebase 基点树（`e737c0c5`）上跑 `scripts/tool_schema_snapshot.py` 与本树 diff，
#: 只应出现 `[update_task]` 一项；基点树现算 digest 仍为 `bb47a715…`（旧常量逐字相同）。
#:
#: #291 再算（`41db25ed…` → 见下）：四个 MCP 注册表工具的 docstring 里，调用语法从
#: 已删除的 `mcp add/rm/ls` 改成 `mcp config add/remove/list` 与
#: `mcp call <server-name>.<工具名>`（只改文案，工具数与参数数不变：44 / 142，
#: 其中 142 = 141（#292 keep_alive）+ 1（#298 update_task.depends_on））。
#: 注：本值是在 #298 之后叠加 #291 文案改动重新计算的，不是 #291 分支上的 `6b5f912a…`
#: （那个是在 #298 之前算的），两者不可混用。
#:
#: #314 重算（`9369c9ff…` → `8359d5ea…`）：console 按协议拆分，**删 1 增 2** ——
#: `mcp_call`（`target`/`action`/`tool`/`args`/`extra`/`kind` 共 6 个参数）整个移除，
#: 换成 `openapi_call` 与 `graphql_call`（签名逐字相同：`target` + `action` +
#: `tool`/`args`/`extra` 三个 Optional，各 5 个参数）。工具数 44 → 45
#: （44 − 1 + 2），参数数 142 → 146（142 − 6 + 5 + 5）。
#: 其余 43 个工具的 description / required / 参数说明**逐字未动**——复核方式：
#: 在拆分前基线上跑 `_text_digest` 的同一段代码（或把本常量换回 `9369c9ff…` 跑本用例），
#: 结构化 diff 只应出现 `[mcp_call]` 消失 + `[openapi_call]` / `[graphql_call]` 两项。
# #315 P0（变化 a）：`save_*` 拆成 `create_*/update_*`（45→49 工具、146→163 参数），
# 新增 8 个工具的 description 与参数说明必须进基线，否则「说明漂移」在这 8 个工具上
# 无人钉住。digest 由改后代码现算，改动逐项登记在报告 §「6 项有意变化 · a」。
# #387 重算（`e936e044…` → `5d00a775…`）：webfetch 支持 `text/markdown`，docstring 里
# 「只支持 HTML / 纯文本」那句话要改成含 Markdown（否则模型看到的能力说明与实际行为不符）。
# **工具数 49 / 参数数 163 / required 全部不变**，只动 `webfetch.description` 一段文字；
# 复核方式：在 `294e55a0` 上现算结构并 diff，变化的工具只有 `['webfetch']` 且
# `description 变=True / required 变=False / params 变=False`。
# #388 重算（`5d00a775…` → `b1e55e0b…`）：webfetch 的工具说明瘦身（773 → 199 字符，
# 同口径含 `Args:` 段与缩进；模型可见口径 667 → 125），删掉重定向次数 / 超时 / 5MB /
# UA / 返回字段名 / 7 个 error_code 全列 / 导航残留提示，保留「用途、不跑 JS 与 SPA 空壳
# 别反复重试、不解析 PDF/Office/图片、超 100000 字符截断且注明原文长度」并新增
# 「内网/本机地址会被拒」。**工具数 49 / 参数数 163 / required 全部不变**，只动
# `webfetch.description` 一段文字（`tests/fixtures/tool_schema_snapshot.json` 的 diff
# 也只有这一行）；复核方式：在 `6c14eb96` 上现算结构并 diff，变化的工具只有
# `['webfetch']` 且 `description 变=True / required 变=False / params 变=False`。
# #388 重算（`5d00a775…` → `faa529c2…`）：webfetch 的工具说明瘦身，**判据只认模型可见口径**
# 764 → 144 字符（`294e55a0` 667 / 本单起点 `6c14eb96` 764 → 144；含 `Args:` 段与缩进的
# 原始 docstring 只是报数 773 / 878 → 218，不作判据）。删掉重定向次数 / 超时 / 5MB / UA /
# 返回字段名 / 7 个 error_code 全列 / 导航残留提示，保留「用途（含用于深入阅读）、不跑 JS
# 与 SPA 空壳别反复重试、不解析 PDF / Office / 图片、超 100000 字符截断且注明原文长度」
# 并新增「内网 / 本机地址会被拒」。**工具数 49 / 参数数 163 / required 全部不变**，只动
# `webfetch.description` 一段文字（`tests/fixtures/tool_schema_snapshot.json` 的 diff
# 也只有这一行）；复核方式：在 `6c14eb96` 上现算结构并 diff，变化的工具只有
# `['webfetch']` 且 `description 变=True / required 变=False / params 变=False`。
# #389 重算（`faa529c2…` → `bd2aab67…`）：在 #388 收口版上补「返回文本可能含导航/侧栏
# 残留，引用时不要当作正文内容」一句（模型可见 144 → **172**；含 `Args` 的原文 218 → 250
# 只报数、不作判据）。**工具数 49 / 参数数 163 / required 全部不变**，只动
# `webfetch.description` 一处。
# #416 重算（`bd2aab67…` → `ee56d0ac…`）：`get_agent_info` 详情模式新增 `model` /
# `effective_model`，工具首句 docstring 从「详情另含房间与可唤醒状态」改成「详情另含模型、
# 房间与可唤醒状态」——模型看到的接口说明必须与返回体一致，否则模型不知道 `agent get`
# 能查模型。**工具数 49 / 参数数 163 / required 全部不变**，只动 `get_agent_info.description`
# 一处；复核方式：在 `3f3d9555` 与改后代码上各现算结构化快照并 diff，变化的工具只有
# `['get_agent_info']` 且 `description 变=True / required 变=False / params 变=False`
# （`tests/fixtures/tool_schema_snapshot.json` 的 diff 同样只有这一行）。
# #417 重算（`ee56d0ac…` → `4a13f158…`）：任务接口统一（去 v2 兼容层）。**工具数 49 不变 /
# 参数数 163 → 155**，动到的只有三个任务工具（`tests/fixtures/tool_schema_snapshot.json`
# 的逐工具 diff 实测，除此之外无任何工具变化）：
#   `create_task`：required `["title","assignee_id"]` → `["title","stages"]`；
#       params −`assignee_id`/`reviewer_id`/`status`，+`hold_on_create`；`stages`/`note` 说明改写
#   `update_task`：params −`clear_fields`/`new_status`/`reviewer_id`/`workflow_action`，+`action`；
#       `note`/`target_stage`/`append_stages`/`remove_stage_index`/`reassign_stage`/`depends_on`
#       六处说明改写
#   `list_tasks`：params −`assignee`/`reviewer`/`scope`/`mine`/`include_upcoming`，+`owner_id`/`view`
# 这三处 description 是「模型看到的接口说明」，旧文案指向已删除的参数 ⇒ 必须同步改，
# 否则模型会继续按 `assignee_id` / `new_status` / `reviewer_id` 调用并全部报错。
# 复核方式：在 `5b3d8a54` 的父节点（`0a20b575`）与改后代码上各现算结构化快照并 diff，
# 变化的工具只有 `["create_task","update_task","list_tasks"]`。
# #432：`console` 的 `command` 示例换掉 `--remove-field` 死链（模型照抄必报 `unknown_option`）⇒ digest 重算；工具数 49 / 参数数 155 / required 全部不变，只动 `console.parameters.command.description` 一处。
# #434 重算（`f6520957…` → `fc921e10…`）：团队资源五工具（`upload_resource` 3 参 /
# `list_resources` 6 参 / `get_resource` 1 参 / `download_resource` 3 参 /
# `delete_resource` 1 参）。**工具数 49 → 54、参数数 155 → 169**（+5 工具 / +14 参数，
# 其中 required +4：`upload_resource.file_path` 与三个 `resource_id`；余 10 项为可选）。
# 变的是「新增 5 个模型可见工具」，不是既有工具的文案改写 —— 复核方式：在 `7bc459ad`
# 与改后代码上各现算结构化快照并 diff，差异键集应恰好是这 5 个工具名。
#
# #441 重算（`fc921e10…` → `2fb13d3e…`）：**只动 `list_mcp_servers` 一个工具**——
# 有参分支改按 kind 分派（kind=mcp 走原生 SDK，未登记 + 显式 kind=mcp 报
# `mcp_kind_requires_registry`），工具说明与 `kind` 参数说明随之改写；工具数 54 /
# 参数数 169 / required 全部不变。复核方式：在 `0bf7ba75` 与本树各现算结构化快照并
# diff，差异键集应恰好是 `{list_mcp_servers}`（description 与 parameters.kind.description
# 两处）。**这是「模型的接口说明确实该变」**：`kind=mcp` 从"必然失败"变成"需要登记"，
# 不写进说明等于实现改了而模型不知道。
# #442：放开资源上传源/下载目标的目录边界 ⇒ 两工具的 `description` + `file_path`/`dest_path` 说明改写（模型可见面要区分「宿主任意路径」与「容器仍限挂载目录内」）；**工具数 54 / 参数数 169 / required 全部不变**，变化的只有 `upload_resource` 与 `download_resource` 两条。**合入 #441 后全量重算（`2fb13d3e…` → `28467382…`）**：与 `0bf7ba75` 的结构化快照差异键集恰好 5 个 —— 本条 4 个（`upload_resource.description` / `upload_resource.parameters.file_path` / `download_resource.description` / `download_resource.parameters.dest_path`）+ #441 的 `list_mcp_servers.parameters.kind`。回滚自检：把本条四处文案退回旧文本重算，digest 恰好回到 `2fb13d3e…`。

# #443 重算（**相对 rebase 后基点 `4f5d1867`：`28467382…` → `da228856…`**）：编排权限按
# 「动作可逆性」收敛，`update_task` 的 `append_stages` / `remove_stage_index` /
# `reassign_stage` **三处参数说明**从旧权限口径（认领后仅持棒人 / 持棒人也能换人）改成新口径
# （加人=创建人+持棒人；减人/换人=仅创建人，且只能动尚未开始的节点）。不改文案的代价是模型
# 照旧「认领后找持棒人改链」，而服务层会回 `permission_denied` —— 工具说明必须与服务层权限一致。
# **口径写清「相对谁」**：相对 `4f5d1867`（= #441 + #442 已合入的主干）增量**恰好 3 项**；
# 相对本轮起点 `0bf7ba75` 累计 **8 项** = #441 的 1 项（`list_mcp_servers.parameters.kind`）
# + #442 的 4 项（`upload_resource.description` / `.file_path`、`download_resource.description`
# / `.dest_path`）+ 本条 3 项（`update_task` 三个编排参数说明）。
# **工具数 54 / 参数数 169 / required 全部不变**；结构化快照 diff（脚本 flatten 后逐项比对）
# 相对 `4f5d1867` 的差异键集实测 = 恰好这 3 项，无夹带。
# 复核方式（可复现，回滚自检）：只把 `src/service/funcToolService/tools.py` 换回 `4f5d1867` 版、
# 其余不动，用同一套 `_text_digest` 口径现算得 `28467382…`（与基点常量逐字相同）⇒ 本单没有
# 顺手改别的工具文案；换回改后版本得 `da228856…`。
#: #453：digest 变更（`da228856…` → `22e2a211…`）—— `get_room_info` 新增三个参数，而本摘要
#: **包含每个参数的 description**，所以新增参数必然改摘要。这是「模型看到的接口说明确实
#: 该变」的有意变更：那三句说明就是模型据以决定用 `--member` 还是 `--member-id` 的唯一依据。
#: 工具总数与 `required` 都没变（三个新参数都不是必填，`match` 的默认值也不进 required）。
#: #464：digest 变更（`22e2a211…` → `befde32f…`）—— `get_room_info` 新增 `tag`，本摘要包含
#: 每个参数的 description，故必然变。**增量已实测为恰好 1 项**：基线树跑同一套 `_text_digest`
#: 口径得 `22e2a211…`（与上一条常量逐字相同，探针可复现基点），交付树得 `befde32f…`，
#: 两侧 flatten 后逐键比对 = 新增 `['get_room_info.tag']` / 删除 `[]` / 内容变更 `[]`。
#: 工具数与 `required` 仍未变（`tag` 不是必填）。这句说明就是模型据以判断
#: 「tag=CONTROL 能一步拿到自己的控制房」的唯一依据，属于「接口说明确实该变」。
#: #466：digest 变更（`befde32f…` → `54d775b1…`）—— 任务状态拆分 `WAIT_REVIEW`，
#: 两处参数说明必须跟着变（否则模型不知道新状态存在 / 不知道它在依赖联动里也算「未完成」）：
#:   1. `list_tasks.status` —— 有效值枚举 7 → 8（插入 `WAIT_REVIEW`）；
#:   2. `update_task.depends_on` —— 「保持状态」集合补上 `WAIT_REVIEW`。
#: **增量已实测为恰好 2 项**：基线树（`b48d0027`）跑同一套 `_text_digest` 口径得 `befde32f…`
#: （与上一条常量逐字相同，探针可复现基点），交付树得 `54d775b1…`，两侧 flatten 后逐键比对 =
#: 内容变更 2 项（上述两处）/ 新增 `[]` / 删除 `[]`。工具数 54、参数数 173、`required` 全部不变。
#: 结构化快照 diff 同样只有这两个工具（`list_tasks.status.enum` 的插入位移算同一处变更）。
#: #467：digest 变更（`54d775b1…` → `e02009db…`）—— `get_room_info` 的 `tag` 参数说明改写：
#: 旧文写「`tag="CONTROL"` 且未按成员过滤时自动锁定自己」，那条能力已被 Operator 删除，
#: 说明若不同步，模型会继续用「只传 tag 就以为拿到自己的控制房」的写法 —— 工具说明必须与
#: 实现一致（现在只做标签过滤，定位自己必须显式给成员条件）。
#: **增量已实测为恰好 1 项**：基线树（`0.6_dev` `5b796cba`）跑同一套 `_text_digest` 口径得
#: `54d775b1…`（与上一条常量逐字相同，探针可复现基点），交付树得 `e02009db…`；
#: 两侧 flatten 后逐键比对 = 内容变更 1 项 `get_room_info.params.tag` / 新增 `[]` / 删除 `[]`。
#: 工具数 54 / 参数数 173 / `required` 全部不变；结构化快照 diff 同样只有这一句。
BASELINE_TEXT_DIGEST = "e02009dbcd3f5d51bd57da819f7c03b00eafbaac601c66a2b935ee48fe2ebc97"


def _text_digest() -> tuple[str, int, int]:
    """(摘要, 工具数, 参数数)：只收 description 与 required，**不含** schema 形态。"""

    import hashlib

    snapshot: dict[str, Any] = {}
    # 注册面枚举：description/required 是工具签名的事实，与 D2 暴露面无关。
    for tool in funcCore.get_all_tools(include_container_tools=True):
        name = tool.function.name
        func_tool = funcCore.get_func_tool(name)
        assert func_tool is not None, name
        metadata = get_function_metadata(name, func_tool.callable)
        snapshot[name] = {
            "description": metadata["description"],
            "required": list(metadata["parameters"].get("required") or []),
            "params": {
                param: prop.get("description")
                for param, prop in metadata["parameters"]["properties"].items()
            },
        }
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest(), len(snapshot), sum(
        len(body["params"]) for body in snapshot.values()
    )


def test_descriptions_and_required_do_not_drift() -> None:
    """108 个参数的说明与 required 与基线**逐字相同**（本单最高风险点）。

    #195 把生成器换成 pydantic `TypeAdapter` —— 它**不产出 docstring 描述**。如果
    `_parse_param_descriptions` 的合并被漏掉，模型会失去全部参数说明，而「全量测试
    全绿」是可能发生的（schema 形态全对、用例都不看 description 是否存在）。
    这条与 `test_all_local_tools_expose_param_descriptions_and_meaningful_description`
    互补：后者查「有没有」，这条查「是不是和改前逐字一样」。
    """

    digest, tools, params = _text_digest()

    # 38 → 39 / 108 → 114：`mcp_call`（#202）。40 → 44 / 125 → 139：MCP 注册表四工具
    # （#224 三工具 + #273 set_mcp_server_enabled，+`mcp_call` 说明改写）。
    # #291：44 / 141 不变，**只改文案**（digest 变）—— 四个注册表工具的 docstring 里
    # 写的调用语法从已删除的 `mcp add/rm/ls` 换成 `mcp config add/remove/list`
    # 与 `mcp call <server-name>.<工具名>`。不动文案的代价是模型看到指向不存在命令的
    # 说明，所以这是「模型接口说明确实该变」的有意变更。
    # #314：44 → 45 / 142 → 146 —— console 按协议拆分，`mcp_call`（6 参）删除、
    # `openapi_call` / `graphql_call`（各 5 参）新增 ⇒ 工具数 44 − 1 + 2、参数数
    # 142 − 6 + 5 + 5。来历见 `BASELINE_TEXT_DIGEST` 上方注释。
    # #315 P0：45→49 工具 / 146→163 参数（`save_*` 拆分：+8 工具、−4 `overwrite`、
    # +10 项 create_* 必填、+4 项 `*_id` 定位，余为各工具可选参数）。
    # #434：49 → 54 工具 / 155 → 169 参数（团队资源五工具，来历见 BASELINE_TEXT_DIGEST 上方）。
    assert tools == 54, tools
    # #453：169 → 172（`room ls` 三个过滤参数；`match` 有枚举默认值，`required` 不在其中，
    # 所以本文件盯的 `BASELINE_TEXT_DIGEST` 不变 —— 变的是参数个数）。
    # #464：172 → 173（`get_room_info.tag`）。它带说明文案，故 digest 也变了（见下方常量）。
    assert params == 173, params
    assert digest == BASELINE_TEXT_DIGEST, (
        "description 或 required 与基线不一致（摘要变化）。\n"
        "若确为有意变更，请先确认「模型看到的接口说明确实该变」，再更新本文件的 "
        "BASELINE_TEXT_DIGEST。"
    )


# --------------------------------------------------------------------------- #
# 65 组的「不走端到端」守卫（小马哥 23:08 第③件；#198 起 62 → 63，角色模板 PATCH 后 → 65）
#
# 判据要钉的是**调用链**（有没有间接走端到端），不是「关键字出现与否」。
# 65 组的通道原本是 `_inject_null` → `run_tool_call` 两跳，只盯第二跳会漏掉第一跳。
#
# 为什么用 AST 取函数体，而不是行号 / sed / awk / 关键字 grep：
#   - 行号：插一行就腐化（本单实测过 `source.index(f"async def {plan_name}(")` 直接崩）；
#   - 相邻函数名：改名就失效；
#   - 不带 `\b` 的子串匹配：`_inject_null_schema_layer`.count("_inject_null") == 1 ⇒ 误报红。
# 这三样都是**与结论无关的表示细节**，判据依赖它们就会在正确实现上假红。
# --------------------------------------------------------------------------- #


def _body_of_test_function(func_name: str) -> str:
    """取某个测试函数的**语句体**源码（剥掉 docstring 与 decorator）。

    `ast.unparse` 会丢弃全部注释（注释在 `ast.parse` 阶段就不进树），所以函数体里
    写「本判据不走 `_inject_null`」这类注释**不会**让下面的守卫假红 —— 只有真实调用
    才会被 `re.findall` 抓到。
    """
    path = __file__
    tree = _ast.parse(open(path, encoding="utf-8").read())
    node = next(
        n for n in _ast.walk(tree)
        if isinstance(n, (_ast.AsyncFunctionDef, _ast.FunctionDef)) and n.name == func_name
    )
    stmts = [
        stmt for stmt in node.body
        if not (
            isinstance(stmt, _ast.Expr)
            and isinstance(stmt.value, _ast.Constant)
            and isinstance(stmt.value.value, str)
        )
    ]
    return "\n".join(_ast.unparse(stmt) for stmt in stmts)


def test_optional_group_does_not_go_through_end_to_end() -> None:
    """63 组必须**直连 schema 层**，不得经 `_inject_null` / `run_tool_call` 两跳。

    结构上的保证在 `_inject_null_schema_layer`（独立函数），这条判据只是防止有人
    把 63 组改回共用 `_inject_null` —— 那会让「走端到端」这个前提悄悄复活：
    63 组自己的代码一行没动，结论却已经变成了端到端结果。

    `\\b` 词边界是必须的：`_inject_null_schema_layer` 里含 `_inject_null` 子串。
    """
    body = _body_of_test_function("test_field_null_accepted_for_all_optional_params")
    hits = sorted(set(re.findall(r"\b_inject_null\b|\brun_tool_call\b", body)))
    assert not hits, (
        f"63 组必须直连 schema 层，函数体里命中了：{hits} —— "
        "请改调 `_inject_null_schema_layer`（不要共用 `_inject_null`）"
    )
