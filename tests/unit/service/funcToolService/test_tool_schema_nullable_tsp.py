"""TSP 路径的 null 判据：**两条入口同口径，一律按 schema 严格**（#195 / #461）。

## 现状（#461 之后）

`toolArgsValidation` 有**两个** schema 来源，但**不再有第二套 null 口径**：

- 本地路径：`get_tool_parameters_schema(name, func)` —— schema 由本仓库
  `python_type_to_json_schema` 产出（#195 起改用 TypeAdapter，能表达 nullability）；
- 外部路径：`validate_tool_args(name, args, schema=...)` —— schema 由调用方给
  （唯一调用方 `tspDriver._execute_tsp_tool`，取自 `_tsp_tools[name].function.parameters`）。

| 路径 | `null` 处置 |
| --- | --- |
| 本地（`func=`） | 严格：schema 没声明 `null` ⇒ 拒 |
| 外部（`schema=`） | 严格：**同一口径**，不再有 `_is_ignorable_null` 豁免 |

## 历史（别当成现行口径）

### B1：为什么曾经需要外部豁免（38 打回，`#195`）

gtsp v0.4.19 的 schema **一个 null 分支都没有**，11 工具 / 39 property 里 **26 个
「非必填但 schema 无 null」**；直连 gtsp 本体实测 14/26 **ACCEPT** null
（`read_file.encoding`、`grep_search.path` 等）。当时若按 schema 严格，就会误杀对端
合法写法 ⇒ 于是按「**schema 来源**」分流：外部路径放行「单个非必填字段整体为 null」
（分流依据是来源，**不是**「字段是否必填」——后者会把 19 个注解不含 None 的本地字段
一起放过，撞到 `NOT NULL constraint failed`）。

### #461：豁免为什么可以删了

`#456` 把 TeamAgent 对齐到能表达 null 的 gtsp（TSP dev `4979554`）后，真实 schema 的
43 个 property 里「**非必填但不可空**」= **0 个**（所有非必填字段都已声明可空、所有
不可空字段都必填）。评估实测：
1. 56 条 null 注入输入逐条比对「豁免开 vs 豁免关」⇒ **差异 0**；
2. 给豁免装计数器 ⇒ 调用 26 次、**返回 True = 0 次**（从未生效）；
3. 删掉豁免跑全量门 ⇒ 只有本文件的 2 条「按来源分流」旧判据红，其余全绿。

⇒ 结论：删除。它现在**指认不出任何仍在挡的输入**，却会在将来出现「非可空 · 非必填」
字段时**静默放过**本该被拒的 null（漏报比误报危险）。详细读数与残余风险见
`docs/tech/12_common/tool_args_validation.md` §5。

## 本文件仍要守住的边界（删豁免不等于放宽）

- 真实 gtsp schema：30 个可空字段传 `null` ⇒ **必须放行**（回归 B1 的守卫）；
- **非可空但非必填**字段传 `null` ⇒ **必须拒**（这正是删除豁免后的新口径；真实 schema
  上不可达，用合成 schema 钉）；
- 根节点 `null` / 数组元素 `null` / 必填字段 `null` ⇒ **必须拒**（H1 / H2 / 必填边界）。
"""

from __future__ import annotations

import datetime
import gc
import hashlib
import json

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from service.funcToolService import core as funcCore
from service.funcToolService import toolArgsValidation
from service.roomService import ToolCallContext

_REPO_ROOT = Path(__file__).resolve().parents[4]
#: 真实 gtsp schema 的快照（`gtsp-* schema -o` 的产物，含 `__provenance__`）。
#: 用它是为了「不依赖运行时能起 gtsp」也能复现 B1；另有 `test_gtsp_live_schema_matches_fixture`
#: 保证快照没腐化。
_GTSPS_SCHEMA_FIXTURE = _REPO_ROOT / "tests" / "fixtures" / "gtsp_tool_schema.json"

#: 38 报的 B1 名单：gtsp 11 工具中「非必填但 schema 无 null」的字段。
#: 写死作**外部锚点**（从 schema 现算会跟着被测代码一起漂移）。
#:
#: **v0.6.0 重评（#391）**：26 → 30。gtsp v0.5.0 是 11 工具 / 39 property / 26 个此类字段；
#: v0.6.0 升到 11 工具 / **43** property（`process_output` 新增 4 个可选参），这 4 个
#: 全部「非必填 + schema 无 null」，按本名单的定义必须并入，否则豁免面会出现 4 个
#: 无判据的洞。依据（都可复现）：
#:  1. `gtsp-* schema -o` 实测：4 个新参数 `type` 分别为 `integer` / `integer` /
#:     `integer` / `boolean`，无一含 null 分支；`process_output.required` 仍只有
#:     `["process_id"]`；
#:  2. 直连 gtsp v0.6.0 实测（`pytspclient` 走 stdio，`process_id=proc_nope`）：
#:     4 个参数分别传 `null` ⇒ 全部越过参数校验、走到执行层报
#:     `[resource/not_found] process "proc_nope" not found`（与 `block: null` 同形）；
#:     改传错误类型（`stdout_offset="abc"` / `include_output="yes"`）⇒ 报
#:     `[protocol/invalid_params] invalid unmarshal…`。⇒ 对端**接受 null、拒绝错类型**，
#:     正是 B1 的判定依据（我们的严格校验若拒 null 就是误杀对端合法写法）。
_GTSPS_NULL_CASES: list[tuple[str, str]] = [
    ("list_dir", "depth"),
    ("list_dir", "ignore_patterns"),
    ("list_dir", "limit"),
    ("list_dir", "recursive"),
    ("read_file", "encoding"),
    ("read_file", "end_line"),
    ("read_file", "start_line"),
    ("write_file", "encoding"),
    ("edit", "allow_multiple"),
    ("edit", "instruction"),
    ("grep_search", "case_sensitive"),
    ("grep_search", "context"),
    ("grep_search", "exclude_pattern"),
    ("grep_search", "fixed_strings"),
    ("grep_search", "include_pattern"),
    ("grep_search", "max_matches_per_file"),
    ("grep_search", "path"),
    ("grep_search", "total_max_matches"),
    ("glob", "case_sensitive"),
    ("glob", "path"),
    ("execute_bash", "description"),
    ("execute_bash", "run_in_background"),
    ("execute_bash", "task_timeout"),
    ("execute_bash", "timeout_action"),
    ("process_output", "block"),
    ("process_output", "timeout"),
    # ↓ v0.6.0 新增（#391 重评，依据见名单上方注释）
    ("process_output", "stdout_offset"),
    ("process_output", "stderr_offset"),
    ("process_output", "tail_lines"),
    ("process_output", "include_output"),
]


def _ctx(tool_name: str) -> ToolCallContext:
    return ToolCallContext(agent_id=1, team_id=1, tool_name=tool_name)


def _rebuild_driver():
    """构造一个 TspAgentDriver（client 用 MagicMock，进程视为存活）。"""

    from service.agentService.driver.base import AgentDriverConfig
    from service.agentService.driver.tspDriver import TspAgentDriver

    host = MagicMock()
    host.gt_agent = MagicMock(id=1)
    host.tool_registry = MagicMock()
    driver = TspAgentDriver(host, AgentDriverConfig(driver_type="tsp", options={}))
    driver._client = MagicMock()
    driver._client.process = MagicMock()
    driver._client.process.returncode = None
    driver._client.call_tool = AsyncMock(return_value=MagicMock(output={"success": True}))
    return driver


@pytest.fixture(autouse=True)
def _loaded_tools():
    funcCore.load_func_tools()
    funcCore.load_container_func_tools()
    toolArgsValidation.clear_schema_cache()
    yield
    toolArgsValidation.clear_schema_cache()


@pytest.fixture(scope="module")
def gtsp_tools() -> list[dict[str, Any]]:
    payload = json.loads(_GTSPS_SCHEMA_FIXTURE.read_text(encoding="utf-8"))
    tools = payload["tools"]
    assert isinstance(tools, list) and len(tools) == 11, len(tools)
    return tools


@pytest.fixture(scope="module")
def gtsp_schemas(gtsp_tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {tool["name"]: tool["input_schema"] for tool in gtsp_tools}


def _legal_value(prop: dict[str, Any]) -> Any:
    """按 gtsp schema 造一个**合法值**（按非 null 分支造）。"""

    declared = prop.get("type")
    type_name = next((t for t in (declared if isinstance(declared, list) else [declared]) if t and t != "null"), None)
    if type_name == "array":
        return []
    if type_name == "object":
        return {}
    if type_name == "integer":
        return 1
    if type_name == "number":
        return 1.5
    if type_name == "boolean":
        return False
    return "x"


def _gtsp_args(schema: dict[str, Any], field: str) -> dict[str, Any]:
    """合法打底（补齐全部 required）+ 单点把 `field` 置 `null`。"""

    properties = schema.get("properties") or {}
    required = list(schema.get("required") or [])
    assert field not in required, f"{field} 是必填，不属于 B1 名单"
    args = {name: _legal_value(properties[name]) for name in required}
    args[field] = None
    return args


# --------------------------------------------------------------------------- #
# ① 本地路径：TSP driver 拿到的本地工具 schema 来自新生成器
# --------------------------------------------------------------------------- #


def test_tsp_driver_local_tools_carry_new_schema() -> None:
    """TSP driver 拿到的本地工具 schema 必须是新形态（nullability 已在 schema 里）。

    `_local_tools` 就是 `_register_host_tools()` 注册给模型的那批工具；它们的
    `parameters.model_dump()` 与校验层用的是同一份结构，所以这里直接断言形态：
    - `get_time.timezone`（`Optional[str]`）⇒ `type` 含 `"null"`；
    - `create_task.priority`（`str`，有默认值）⇒ `type` 恰为 `"string"`，**不含** null。
    若将来有人给 TSP 路径塞回一份旧形态 schema，这条立刻红。
    """

    driver = _rebuild_driver()
    by_name = {tool.function.name: tool for tool in driver._local_tools}

    assert "get_time" in by_name and "create_task" in by_name

    timezone = by_name["get_time"].function.parameters.model_dump()["properties"]["timezone"]
    assert timezone["type"] == ["string", "null"], timezone

    priority = by_name["create_task"].function.parameters.model_dump()["properties"]["priority"]
    assert priority["type"] == "string", priority


# --------------------------------------------------------------------------- #
# ② 同口径判据（本文件的核心）：**同一份 schema、同一个字段**，两条入口给**相同**结论
# --------------------------------------------------------------------------- #


def test_both_entry_points_are_strict_about_null() -> None:
    """**两条入口同口径**：schema 没声明 `null` 的字段传 `null`，本地与外部都必须拒。

    ⚠️ 这条钉的是「不再按 schema 来源分流」这一新口径（#461 删除 `_is_ignorable_null`
    后的正面判据）。历史三色（保留在 docstring 里，避免下一个人误以为要改回去）：

    - B1 之前（基线 `e2d63303`）：两条入口都**放行**（豁免按「是否必填」切）；
    - `#195` 首版（B1 打回）：两条入口都**拒**，但当时外部 schema 确实表达不出 null，
      所以按来源分流是正解；
    - `#461` 之后：外部 schema 已能表达 nullability ⇒ 两条入口**都严格**。

    只断言一侧会漏掉「两条入口行为不同」的实现；也正因如此，旧口径下的
    「本地拒 / 外部放行」现在必须反过来——这是**口径变更**，不是迁就失败。
    """

    # `create_task.description` 是 `str` + 有默认值 ⇒ 生成的 schema 里 `type: "string"`，
    # 不含 null；同一份 schema 喂给两条入口，结论必须一致。
    local = funcCore.get_func_tool("create_task")
    assert local is not None
    args = {"title": "t", "stages": [38], "description": None}

    local_rejected = toolArgsValidation.validate_tool_args(
        "create_task", args, func=local.callable,
    )
    assert local_rejected is not None, "本地路径未拦住 create_task.description=null"
    assert local_rejected.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS

    local_schema = toolArgsValidation.get_tool_parameters_schema("create_task", local.callable)
    assert local_schema is not None
    assert local_schema["properties"]["description"].get("type") == "string", local_schema[
        "properties"
    ]["description"]
    external_rejected = toolArgsValidation.validate_tool_args(
        "create_task", args, schema=local_schema,
    )
    assert external_rejected is not None, (
        "外部路径仍按「来源」分流（非必填字段 null 被放行）—— #461 已删除该豁免"
    )
    assert external_rejected.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS

    # 互锁（反向）：schema **声明了** null 的字段，两条入口都必须放行 ——
    # 否则「删豁免」会被实现成「外部一律拒 null」，把对端合法写法重新打成 B1。
    accept_args = {"title": "t", "stages": [38], "depends_on": None}
    assert local_schema["properties"]["depends_on"]["type"] == ["array", "null"], local_schema[
        "properties"
    ]["depends_on"]
    assert toolArgsValidation.validate_tool_args(
        "create_task", accept_args, func=local.callable,
    ) is None
    assert toolArgsValidation.validate_tool_args(
        "create_task", accept_args, schema=local_schema,
    ) is None


# --------------------------------------------------------------------------- #
# ③ 真实 gtsp schema：30 个可空字段传 null 必须放行（B1 的正面判据）
# --------------------------------------------------------------------------- #


def test_gtsp_real_schema_accepts_null_for_all_listed_fields(gtsp_schemas) -> None:
    """用**真实 gtsp schema**（非手造）逐个覆盖 B1 名单的每个字段 ⇒ 全部放行。

    手造 schema 发现不了 B1（首版那条用例就是手造的、断言「必拒」，把错误行为钉成了
    期望值）。这里的数据来自 `gtsp-* schema -o`，是**外部锚点**。

    三色读数（实测，见 report §B1）：
    - 基线 `e2d63303`：26/26 放行；
    - 首版交付 `2b90245b`：**26/26 全拒**（B1 就是这里暴露的）；
    - 本版：26/26 放行。

    #391（gtsp v0.6.0）：名单 26 → **30**，新增的是 `process_output` 的 4 个可选参。
    它们不是「顺便加两条让它绿」——是 v0.6.0 schema 实测多出 4 个「非必填且无 null」字段，
    且直连 gtsp 实测接受 null（依据见 `_GTSPS_NULL_CASES` 上方注释）。少列一个，
    那条参数被严格校验拒掉时无人发现。
    """

    assert len(_GTSPS_NULL_CASES) == 30

    failures: list[str] = []
    for tool_name, field in _GTSPS_NULL_CASES:
        schema = gtsp_schemas[tool_name]
        args = _gtsp_args(schema, field)
        result = toolArgsValidation.validate_tool_args(tool_name, args, schema=schema)
        if result is not None:
            failures.append(f"{tool_name}.{field} 被拒：{result.get('message')}")

    assert not failures, "gtsp 合法 null 被误杀：\n" + "\n".join(failures)


def test_gtsp_schema_nullable_fields_match_b1_list(gtsp_tools) -> None:
    """B1 名单与 gtsp schema 的**双向**同步守卫（原名 `test_gtsp_schema_really_cannot_express_null`）。

    ## 历史意图（保留原文，别删成「当前口径」）

    >>> 原 docstring：B1 的**前提**判据 —— gtsp 这份 schema 自身一个 null 都没表达。
    >>> 如果哪天 gtsp 升级到能表达 null（`type: [t, "null"]`），那「保留豁免」的理由就
    >>> 弱了 —— 这条会红，提醒重新评估分流规则，而不是让理由悄悄过期。

    它**按设计红了**：`#456` 把 TeamAgent 对齐到新 gtsp（TSP dev `4979554`）后，schema 里
    30 个可选参数变成 `type: [T, "null"]`。这正是当初写这条判据要等的那一天 ——
    「保留 null 豁免」的理由已弱化；`#461` 评估后确认豁免在真实 schema 上**一次都不生效**
    （56 条输入差异 0、计数器返回 True 0/26 次），**已删除**（依据见本文件头与
    `docs/tech/12_common/tool_args_validation.md` §5）。

    ## 本判据现在守什么（单向 → 双向）

    原断言「schema 可空字段集合恒为空」是一次性的期望，使命完成后无法继续看守任何东西；
    改为与 `_GTSPS_NULL_CASES`（B1 名单）**逐个集合相等**，两边都咬：

    - gtsp 以后**新增**可空字段 ⇒ 红（名单不补，豁免面就多一个无判据的洞）；
    - gtsp 以后**收回**可空 ⇒ 红（名单还留着它，正面判据会把对端合法写法误杀）；
    - 有人手改名单 ⇒ 红。

    名单在 TeamAgent 侧独立维护（外部锚点），不是从 schema 反推的自证。
    """

    null_expressible: set[str] = set()
    total_props = 0
    for tool in gtsp_tools:
        schema = tool["input_schema"]
        for name, prop in (schema.get("properties") or {}).items():
            total_props += 1
            declared = prop.get("type")
            types = declared if isinstance(declared, list) else [declared]
            if "null" in types:
                null_expressible.add(f"{tool['name']}.{name}")

    listed = {f"{tool}.{field}" for tool, field in _GTSPS_NULL_CASES}
    assert total_props == 43, total_props
    assert null_expressible == listed, (
        "gtsp schema 的可空字段集合与 B1 名单不一致（两边必须一起改到位，别只改一边）：\n"
        f"  仅 schema 有（需补进 _GTSPS_NULL_CASES）：{sorted(null_expressible - listed)}\n"
        f"  仅名单有（schema 已不允许 null，需从名单删）：{sorted(listed - null_expressible)}"
    )


# --------------------------------------------------------------------------- #
# ④ 反面：删豁免 ≠ 放宽 —— H1 / H2 / 必填边界仍必须拒
# --------------------------------------------------------------------------- #


def test_external_schema_still_rejects_root_null(gtsp_schemas) -> None:
    """根节点 null（H1）：整份参数是 `null` ⇒ 外部路径**仍必须拒**。"""

    schema = gtsp_schemas["read_file"]
    result = toolArgsValidation.validate_tool_args("read_file", None, schema=schema)
    assert result is not None, "外部路径放过了根节点 null（H1 回潮）"
    assert result.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS


def test_external_schema_still_rejects_required_field_null(gtsp_schemas) -> None:
    """必填字段整体 null ⇒ 外部路径**仍必须拒**（豁免面不含必填）。"""

    schema = gtsp_schemas["read_file"]
    assert "file_path" in (schema.get("required") or [])
    result = toolArgsValidation.validate_tool_args("read_file", {"file_path": None}, schema=schema)
    assert result is not None, "外部路径放过了必填字段 null"
    assert result.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS


def test_external_schema_still_rejects_element_level_null(gtsp_schemas) -> None:
    """容器元素级 null（H2）：`len(path)>=2` ⇒ 外部路径**仍必须拒**。"""

    schema = gtsp_schemas["list_dir"]
    result = toolArgsValidation.validate_tool_args(
        "list_dir", {"dir_path": "x", "ignore_patterns": [None]}, schema=schema,
    )
    assert result is not None, "外部路径放过了元素级 null（H2 回潮）"
    assert result.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS


def test_external_schema_rejects_null_for_non_nullable_optional_field() -> None:
    """**删除豁免后唯一会变的那一格**：非可空但非必填的字段传 `null` ⇒ 拒。

    为什么这条必须用**合成 schema**：真实 gtsp schema 的 43 个 property 里
    「非必填但不可空」= **0 个**（实测，见文件头），这一格在真实 fixture 上**没有样本**。
    而它恰恰是「删掉豁免」唯一会改变结论的输入类 —— 不钉住的话，将来真出现这类字段时
    （或有人把豁免加回来）没人会发现。

    三个互锁，缺一条都可能做出错实现：
    - 传 `null` ⇒ 拒（豁免不能再放行）；
    - **省略**该字段 ⇒ 放行（拒的是 `null`，不是「可选」这个属性）；
    - 同一份 schema 把该字段声明成 `type: [T, "null"]` ⇒ 放行（拒的依据是 schema，
      不是「外部一律拒非必填 null」这种粗实现）。
    """

    schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "max_depth": {"type": "integer", "description": "可省略，但不可为 null"},
        },
        "required": ["path"],
    }
    assert "max_depth" not in schema["required"]

    rejected = toolArgsValidation.validate_tool_args(
        "synthetic_read", {"path": "x", "max_depth": None}, schema=schema,
    )
    assert rejected is not None, (
        "非可空但非必填的字段传 null 被放行了 —— `_is_ignorable_null` 又回来了（#461 已删）"
    )
    assert rejected.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS

    assert toolArgsValidation.validate_tool_args(
        "synthetic_read", {"path": "x"}, schema=schema,
    ) is None, "省略可选字段被拒了（拒的应是 null，不是可选性）"

    nullable = json.loads(json.dumps(schema))
    nullable["properties"]["max_depth"]["type"] = ["integer", "null"]
    assert toolArgsValidation.validate_tool_args(
        "synthetic_read", {"path": "x", "max_depth": None}, schema=nullable,
    ) is None, "schema 声明了可空却被拒 —— 删豁免被实现成了「外部一律拒 null」"


def test_gtsp_nullable_enum_accepts_null(gtsp_schemas) -> None:
    """`enum` 型可选字段（第 5 类输入）：`execute_bash.timeout_action` 的 null 必须放行。

    gtsp 对 `enum` 型可选字段用 `enum: [..., null]` + `type: [string, null]` 双写
    （不是 `anyOf`），null 靠 `enum` 与 `type` 两支同时成立才合法。这条钉两件事：
    - null ⇒ 放行（否则删豁免后会把对端合法写法打成 B1）；
    - **非法枚举值仍拒**（互锁：不是「这个字段一律放行」）。
    """

    schema = gtsp_schemas["execute_bash"]
    prop = schema["properties"]["timeout_action"]
    assert prop["type"] == ["string", "null"], prop
    assert None in prop["enum"], prop

    assert toolArgsValidation.validate_tool_args(
        "execute_bash", {"command": "echo hi", "timeout_action": None}, schema=schema,
    ) is None, "timeout_action=null 被拒了（删豁免误伤对端合法写法）"

    bad = toolArgsValidation.validate_tool_args(
        "execute_bash", {"command": "echo hi", "timeout_action": "nope"}, schema=schema,
    )
    assert bad is not None, "非法枚举值被放行了"
    assert bad.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS


# --------------------------------------------------------------------------- #
# ⑤ 端到端：非法 null 仍不得越过进程边界
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_tsp_execute_rejects_illegal_null_before_crossing_process_boundary() -> None:
    """端到端：**必填**字段传 null ⇒ 不进 `call_tool`（非法参数不得越过进程边界）。

    ⚠️ 这条原先是「非必填字段传 null 必拒」，那是 B1 的错误期望（对端其实接受）。
    现在靶子换成**真正非法**的形态：必填字段整体 null。豁免面不含必填字段
    （`path[0] in required ⇒ return False`），所以这条在任何一版实现下都必须绿 ——
    它防的是「为了修 B1 把豁免放大成『null 一律放过』」。
    """

    from util import llmApiUtil

    schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "路径"},
            "depth": {"type": "integer", "description": "深度"},
        },
        "required": ["path"],
    }
    tool = llmApiUtil.OpenAITool(
        function=llmApiUtil.OpenAIFunction(
            name="remote_read",
            description="remote read",
            parameters=llmApiUtil.OpenAIFunctionParameter(type="object", properties={}, required=[]),
        )
    )
    tool.function.parameters = schema  # type: ignore[assignment]

    driver = _rebuild_driver()
    driver._tsp_tools = {"remote_read": tool}

    # 必填字段 null ⇒ 拒，且不越界
    result = await driver._execute_tsp_tool(json.dumps({"path": None}), _ctx("remote_read"))
    assert result.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS, result
    driver._client.call_tool.assert_not_called()

    # 对照（#461 换靶）：非必填字段 null **不再**因为「非必填」被放行 —— 这份 schema 里
    # `depth` 是 `type: integer`（没说可空）⇒ 必须拒，且同样不得越过进程边界。
    rejected_optional = await driver._execute_tsp_tool(
        json.dumps({"path": "x", "depth": None}), _ctx("remote_read"),
    )
    assert rejected_optional.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS, (
        rejected_optional,
    )
    driver._client.call_tool.assert_not_called()

    # 反面互锁：schema **自己声明了**可空 ⇒ 放行并真的调用（删豁免不许退化成「一律拦」）
    nullable_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "depth": {"type": ["integer", "null"]},
        },
        "required": ["path"],
    }
    tool.function.parameters = nullable_schema  # type: ignore[assignment]
    await driver._execute_tsp_tool(json.dumps({"path": "x", "depth": None}), _ctx("remote_read"))
    driver._client.call_tool.assert_called_once()


# --------------------------------------------------------------------------- #
# ⑦ 事件 1113 形态表第 8 行：外部路径必须放行「schema 自己声明了可 null」的字段
# --------------------------------------------------------------------------- #


def test_external_schema_accepts_optional_null() -> None:
    """远端·Optional 字段传 null ⇒ 放行（事件 1113 形态表第 8 行）。

    gtsp 那份 schema 里**一个 null 分支都没有**，所以「远端 Optional null」在真实
    gtsp schema 上 0 条可测。这里按 38 给的办法：**拿本地 schema 走 `schema=` 入口模拟**
    —— 验证的是「外部路径对『schema 自己表达了 null』的字段仍会放行」。

    ## 为什么这条不能省（变异实测，M16）

    只打破**这一格**的变异（外部路径里，对 schema 自己声明了 null 的字段也拒）：

    ```
    M16 → 本用例 1 红；其余既有 38 条用例全绿（含 H1/H2/26 字段那几条）
    ```

    ⇒ 本文件原有的 `test_null_policy_is_decided_by_schema_source_not_by_requiredness`
    **不覆盖这一格**：那条会被「外部一律拒所有顶层 null」的粗变异打红，但换成精确变异
    （只拒「声明可 null」的那些）它就绿了。**红得宽 ≠ 打中了这一格。**
    """

    func_tool = funcCore.get_func_tool("create_task")
    assert func_tool is not None
    schema = toolArgsValidation.get_tool_parameters_schema("create_task", func_tool.callable)
    assert schema is not None

    # `depends_on` 在本地 schema 里是 `type: ["array","null"]` ⇒ 外部路径也必须放行
    accepted = toolArgsValidation.validate_tool_args(
        "create_task", {"title": "t", "stages": [38], "depends_on": None}, schema=schema,
    )
    assert accepted is None, accepted

    # 互锁：同一字段喂非法类型仍必须拒（不是「外部一律放行」）
    rejected = toolArgsValidation.validate_tool_args(
        "create_task", {"title": "t", "stages": [38], "depends_on": "not-a-list"}, schema=schema,
    )
    assert rejected is not None, "外部路径对非法类型也放行了"
    assert rejected.get("error_code") == toolArgsValidation.INVALID_TOOL_ARGS



# --------------------------------------------------------------------------- #
# ⑥ 快照防腐：checked-in 的 gtsp schema 必须与真实二进制一致
# --------------------------------------------------------------------------- #


@pytest.mark.skipif(sys.platform != "darwin", reason="本机快照取自 darwin；其他平台由 CI 另行覆盖")
def test_gtsp_live_schema_matches_fixture(gtsp_tools) -> None:
    """现场跑 `gtsp-* schema -o` 与 checked-in 快照逐字节比对（防快照腐化）。

    如果 gtsp 升级导致 schema 变化，这条先红 —— 那时不是「改快照让它绿」，
    而是要重新评估 B1 名单（26 个字段可能变了）与「保留豁免」的理由是否还成立。
    """

    import appPaths

    binary = appPaths.get_gtsp_binary_path()
    assert "gtsp" in binary

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "schema.json"
        proc = subprocess.run(
            [binary, "schema", "-o", str(out)], capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode == 0, proc.stderr
        live = json.loads(out.read_text(encoding="utf-8"))

    assert live == gtsp_tools, "gtsp schema 与 tests/fixtures/gtsp_tool_schema.json 不一致"

    # 本用例要起真实子进程；显式回收，避免把 GC 时点推到后续用例上
    # （未回收的 transport 在别人用例里触发 PytestUnraisableExceptionWarning）。
    gc.collect()


# --------------------------------------------------------------------------- #
# ⑦ provenance 守护：`__provenance__` 三字段此前**无任何判据**（#239 验收 D1）
#
# 背景：`__provenance__` 记的是「这份快照从哪个二进制的哪次 dump 来」。它此前全仓
# 无读者 —— 实测把三个字段全改成假值（`deadbeef…` / `2020-01-01` / `v0.4.19`），
# 本文件照样 10 passed。后果：升 gtsp 时**只刷了 schema、忘了改 provenance**，
# 文件里记的信息是错的，却永远绿。
#
# 三条判据各自锚到一个**外部来源物**，而不是互相自证：
#   md5        ← 二进制真实字节
#   version    ← 二进制 `--version` 实收
#   dumped_at  ← fixture 引入仓库的日期（外部常量，不随文件内容漂移）
# --------------------------------------------------------------------------- #

#: 快照取自哪个二进制 —— 与 `__provenance__.source` 的第一段一致
#: （`assets/execute/gtsp/gtsp-darwin-arm64`）。
#:
#: 这里**刻意写死 darwin-arm64**、不用 `appPaths.get_gtsp_binary_path()`：后者按
#: **当前主机平台**解析（linux CI 上拿到 `gtsp-linux-amd64`），它的 md5 与 darwin
#: 快照记录的值必然不同 ⇒ 会造出一条与代码无关的假红。而 md5 只看字节、不需要执行
#: 权限 ⇒ 这条判据**在 ubuntu CI 上也是真跑的**（`test.yml` 的 checkout 带 `lfs: true`）。
_GTSPS_SNAPSHOT_BINARY = _REPO_ROOT / "assets" / "execute" / "gtsp" / "gtsp-darwin-arm64"

#: Git LFS 指针文件的首行。CI/本地若没拉 LFS，工作区里的「二进制」就是这个一百多字节
#: 的文本，md5 必然与 provenance 不符 —— 那是**环境问题**，不是快照腐化，必须 skip。
_LFS_POINTER_MAGIC = b"version https://git-lfs.github.com/spec/v1"

#: fixture 首次进入仓库的日期（`b6e1a5ca`，2026-11-12）。`dumped_at` 不可能早于它。
#: 写死作外部锚点：若改成「读 fixture 自己」就退化成自证。
_GTSPS_FIXTURE_INTRODUCED_ON = datetime.date(2026, 11, 12)


def _provenance() -> dict[str, Any]:
    payload = json.loads(_GTSPS_SCHEMA_FIXTURE.read_text(encoding="utf-8"))
    prov = payload.get("__provenance__")
    assert isinstance(prov, dict), "fixture 缺 __provenance__"
    return prov


def _snapshot_binary_bytes(path: Path) -> bytes:
    """读快照二进制的真实字节；拿到 LFS 指针时 **skip**（既不是 pass 也不是 fail）。"""
    assert path.exists(), f"快照二进制不存在: {path}"
    data = path.read_bytes()
    if data.startswith(_LFS_POINTER_MAGIC):
        pytest.skip(
            f"{path.name} 是 Git LFS 指针（{len(data)} B），实体未拉取；"
            "本判据要校验真实字节，请先 `git lfs pull`（不是快照腐化，故 skip 而非 fail）"
        )
    return data


def test_gtsp_schema_provenance_binary_md5() -> None:
    """`provenance.binary_md5` 必须等于快照所取二进制的真实字节 md5。

    这条能咬住的典型事故：升 gtsp 换了二进制、只刷了 schema 的 `tools`，忘了改
    `binary_md5` —— 文件里记的「从哪个二进制 dump 来」是错的，但此前永远绿。
    """

    prov = _provenance()
    # 一致性前提：provenance 的 `source` 与本文写死的快照文件名必须是同一个，
    # 否则「md5 锚到哪个文件」就变成无约束的猜测。
    assert _GTSPS_SNAPSHOT_BINARY.name in prov["source"], (
        f"provenance.source 未指向本文校验的二进制 {_GTSPS_SNAPSHOT_BINARY.name}: {prov['source']!r}"
    )

    actual = hashlib.md5(_snapshot_binary_bytes(_GTSPS_SNAPSHOT_BINARY)).hexdigest()
    assert prov["binary_md5"] == actual, (
        f"provenance.binary_md5={prov['binary_md5']!r} 与 {_GTSPS_SNAPSHOT_BINARY.name} "
        f"实际 md5={actual!r} 不符 —— 升 gtsp 后请同步刷新 __provenance__"
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="--version 需要执行 darwin 二进制；ubuntu CI 上本判据不覆盖")
def test_gtsp_schema_provenance_gtsp_version() -> None:
    """`provenance.gtsp_version` 必须等于二进制 `--version` 的实收输出。

    可执行文件用 `appPaths.get_gtsp_binary_path()`（按平台解析，Intel mac 上是
    darwin-amd64 —— 版本常量各平台一致，比 `gtsp_version` 无碍）；md5 那条才必须
    钉死 darwin-arm64 快照文件本身。
    """

    import appPaths

    binary = appPaths.get_gtsp_binary_path()
    _snapshot_binary_bytes(Path(binary))  # LFS 指针 ⇒ skip

    proc = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    actual = proc.stdout.strip()

    prov = _provenance()
    assert prov["gtsp_version"] == actual, (
        f"provenance.gtsp_version={prov['gtsp_version']!r} 与 {binary} --version 实收 {actual!r} 不符"
    )


def test_gtsp_schema_provenance_dumped_at() -> None:
    """`provenance.dumped_at` 必须是合法 `YYYY-MM-DD`，且不早于 fixture 引入仓库的日期。

    上限（今天 +1 天）只防粗大笔误（如写成 `2126-11-15`），留一天余量吸收时区/时钟差。
    """

    raw = _provenance()["dumped_at"]
    try:
        dumped = datetime.date.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        pytest.fail(f"provenance.dumped_at 不是合法的 YYYY-MM-DD: {raw!r}（{exc}）")

    assert dumped >= _GTSPS_FIXTURE_INTRODUCED_ON, (
        f"provenance.dumped_at={raw} 早于 fixture 引入仓库的日期 {_GTSPS_FIXTURE_INTRODUCED_ON}"
    )
    assert dumped <= datetime.date.today() + datetime.timedelta(days=1), (
        f"provenance.dumped_at={raw} 在未来（今天 {datetime.date.today()}），疑似笔误"
    )
