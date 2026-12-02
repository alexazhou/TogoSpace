"""MCP 工具清单的视图层：**归一化与渲染的唯一实现**（工具面与 console 面共用）。

#441 之前「列工具清单」有两份走法：`_call_spec → mcp2cli`（只认 openapi / graphql）与
console `mcp list <name>` 的 MCP SDK 路径（`_list_from_ref`）。于是同一个已登记的
kind=mcp 条目，console 能列出工具、Agent 工具 `list_mcp_servers` 却必然报
`mcp_invalid_kind`。本模块把**清单的视图**（工具名 / 参数 schema / 人读渲染）收敛成
一份，供两边调用。

合并边界（#441 契约，写死在这里免得下次被"顺手合并"）：

- **合并**：归一化（`normalize_tool` / `normalize_tools`）与渲染（`render_tools_text`），
  即"同一份清单长得一样"；
- **不合并**：数据来源与失败语义。console 面走 SDK（`list_tools_via_sdk`），工具面按
  `kind` 分派（mcp → SDK，openapi/graphql → mcp2cli）。连不上就是失败——**任何一侧都
  不得回落到注册表配置冒充成功**（那是假绿，比报错更坏）。

为什么 `EX_CALL` 也放在这里：渲染尾行与 help / 错误指路共用同一个示例串。两处各抄一份
的话，改文案时两份一起改、判据照样绿，等于没测（同一纪律见 `consoleMcp` 顶部注释）。
"""

from __future__ import annotations

from typing import Any, Iterable

from service import mcpSessionService as sessions

#: `mcp call` 的固定示例（渲染尾行、help、错误指路共用这一份）。
EX_CALL = "mcp call <server-name>.<tool-name> --args '{\"key\":\"value\"}'"


def _attr(tool: Any, key: str, default: Any = None) -> Any:
    """按「属性优先、dict 回退」取值。

    属性优先是刻意保留的：console 面传进来的是 MCP SDK 的 pydantic 对象，改前
    渲染直接 `getattr(tool, "inputSchema")`；换成 `model_dump()` 会让渲染文本取决于
    SDK 的字段别名配置，输出可能漂移。属性取值则与改前逐字相同。
    """

    value = getattr(tool, key, None)
    if value is not None:
        return value
    if isinstance(tool, dict):
        return tool.get(key, default)
    return default


def _schema_of(tool: Any) -> dict[str, Any]:
    schema = _attr(tool, "inputSchema") or _attr(tool, "input_schema") or {}
    return schema if isinstance(schema, dict) else {}


def normalize_tool(tool: Any) -> dict[str, Any]:
    """一个工具 → 结构化视图：`{name, description, input_schema}`。

    只保留消费方真正需要的三件事。原始 SDK 对象的完整 dump（含 `title` / `annotations`
    等）在 console `--output json` 那条路上仍是 `_jsonable` 的职责 —— 那条契约不改，
    否则就是"为统一而降低 console 能力"。
    """

    return {
        "name": _attr(tool, "name", ""),
        "description": _attr(tool, "description"),
        "input_schema": _schema_of(tool),
    }


def normalize_tools(tools: Iterable[Any] | None) -> list[dict[str, Any]]:
    """工具清单 → 结构化视图列表（顺序保持来源顺序）。"""

    return [normalize_tool(tool) for tool in tools or []]


def render_tools_text(
    server: str, tools: list[Any], *, brief: bool = False, full: bool = False
) -> str:
    """工具清单的人读形态（`--brief` 只名字；`--all-parameters` 加参数表）。

    逐字沿用 console `mcp list` 既有输出（#441 前在 `consoleMcp._render_tools`），
    只换位置不换形态 —— console 侧用例按文本逐行断言，任何措辞变动都属退化。
    """

    lines = [f"{server}：{len(tools)} 个工具"]
    for tool in tools:
        schema = _schema_of(tool)
        props = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
        name = _attr(tool, "name", "")
        if brief:
            lines.append(f"  {name}")
            continue
        description = (_attr(tool, "description") or "").strip().splitlines()
        head = f"  {name}"
        if description:
            head += f"  — {description[0]}"
        lines.append(head)
        if full and props:
            for prop_name, spec in props.items():
                kind = (spec or {}).get("type", "any") if isinstance(spec, dict) else "any"
                required = prop_name in (schema.get("required") or [])
                lines.append(f"      {prop_name}: {kind}{'' if required else '（可选）'}")
    if not brief:
        lines.append(f"调用：{EX_CALL}")
    return "\n".join(lines)


async def list_tools_via_sdk(ref: Any, *, team_id: Any, agent_id: Any) -> list[Any]:
    """按 `ref` 取一次 `list_tools`（**SDK 数据来源的唯一实现**）。

    只负责"取"：连接的生命周期（活动 session 内复用 / 临时连接用完即关）由
    `sessions.acquire_connection` 的 lease 规则决定，本函数不缓存、不自建。
    失败不吞：异常原样向上抛，由调用方各自转译成自己的失败语义（console 抛
    `ConsoleError`、工具面返回 `success=False`）——这正是不合并失败语义的落点。
    """

    lease = await sessions.acquire_connection(team_id, agent_id, ref)
    try:
        result = await lease.connection.invoke("list_tools")
    finally:
        await lease.release()
    return list(getattr(result, "tools", None) or [])
