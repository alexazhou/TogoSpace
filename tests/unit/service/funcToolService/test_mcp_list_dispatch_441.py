"""#441：`list_mcp_servers` 对有参目标按 kind 分派（mcp → 原生 SDK）的判据。

修的是什么：`#291` 删掉 `kind=mcp` 直连路径后，`_call_spec` 的 kind 路由没跟着改 ——
已登记的 kind=mcp 条目被塞进只认 openapi/graphql 的 `mcp2cli`，于是同一件事
（列工具清单）console `mcp list <name>` 能成、Agent 工具 `list_mcp_servers` 必报
`mcp_invalid_kind`。

本文件钉六件事（都不是"成功即可"，每件都配了能自曝的方向）：

1. **命中 kind=mcp ⇒ 走原生 SDK 活体**：`view="live"`、`kind="mcp"`、
   `kind_source="registry"`，清单经 `mcpToolView.normalize_tools` 归一化；
   **且不得落回 mcp2cli**（`stub_mcp2cli.runtime_argvs` 为空）。
2. **未命中 + 显式 `kind="mcp"` ⇒ 早报并指路**（`mcp_kind_requires_registry`），
   **不连 SDK、不调 mcp2cli** —— 这条是契约的关键：`kind=mcp` 必须伴随注册表命中，
   否则是错误而不是回落（回落就会重新摔回本单要修的那个现象）。
3. **连不上就是失败**：SDK 抛异常 ⇒ `success=False`、`view="live"`，
   返回体里**没有** `tools` / `servers` —— 证明没有拿注册表配置冒充一份成功清单。
4. **与 console 共用同一份清单**：同一 stub 下，工具面与 `mcp list <name>` 的
   `count` / 工具名集合一致，console 文本渲染里出现同一批工具名。
5. **禁用项早报 `mcp_server_disabled`，不连服务**。
6. **无参是配置视角**（`view="registry"`），不发起任何连接。
"""

from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

import pytest

from container_db_schema import migrate_all
from model.dbModel.base import bind_database, unbind_database
from service import mcpRegistryService
from service.agentService import toolRegistry
from service.funcToolService import core as func_tool_core
from service.funcToolService import consoleMcp, mcpTool, mcpToolView, tools
from service.ormService import AioSqliteDatabase


@pytest.fixture
async def mcp_db(tmp_path: Path):
    db_path = tmp_path / "mcp_list_dispatch_441.db"
    applied = migrate_all(db_path, workspace_root=tmp_path)
    assert "0023_add_mcp_servers.sql" in applied
    db = AioSqliteDatabase(str(db_path), pool_params={"timeout": 30})
    bind_database(db)
    await db.aio_connect()
    try:
        yield db_path
    finally:
        await db.aio_close()
        unbind_database()


@pytest.fixture
def leader_ctx():
    return toolRegistry.ToolCallContext(agent_id=1, team_id=1, chat_room=None)


@pytest.fixture
def loaded_tools():
    func_tool_core.load_func_tools()
    func_tool_core.load_container_func_tools()


@pytest.fixture
def stub_mcp2cli(monkeypatch):
    """假 mcp2cli：只记录 argv。本文件的正例**不允许**它被调用（kind=mcp 不走这条路）。"""

    runtime_argvs: list[list[str]] = []

    class _Stub:
        @staticmethod
        def _main_impl(argv):
            runtime_argvs.append(list(argv))
            # 必须吐一段合法 JSON：#282 之后空输出会被判 `mcp2cli_empty_output`（失败），
            # 于是"openapi 仍走 mcp2cli"这条判据会因为 lacked output 而红，而不是因为分派错。
            __import__("sys").stdout.write(
                __import__("json").dumps({"tools": [{"name": "spec-tool"}]})
            )

        @staticmethod
        def to_kebab(key):
            return key.replace("_", "-")

    monkeypatch.setitem(__import__("sys").modules, "mcp2cli", _Stub)
    return SimpleNamespace(runtime_argvs=runtime_argvs)


class _Tool:
    """替身**对齐真实协议**：MCP SDK 的 Tool 是 pydantic 对象（有 `model_dump`、属性名
    `inputSchema`）。用裸 `SimpleNamespace` 会让 console `--output json` 走到
    `_jsonable` 的非 pydantic 分支、原样返回对象 —— 于是"JSON 形态"这条断言其实没测到
    真实路径（桩的形态不对，结论就不算数）。"""

    def __init__(self, name: str, description: str | None = None, input_schema=None) -> None:
        self.name = name
        self.description = description
        self.inputSchema = input_schema or {}

    def model_dump(self, mode: str | None = None):
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.inputSchema,
        }


class _SdkStub:
    """替 `mcpToolView.list_tools_via_sdk`：记录调用、按需返回/抛错。"""

    def __init__(self) -> None:
        self.calls: list[tuple[object, object, object]] = []
        self.result: list = []
        self.error: BaseException | None = None
        self.tools = [
            _Tool(
                name="get-a",
                description="取 A\n第二行不该进渲染首行",
                input_schema={
                    "type": "object",
                    "properties": {"q": {"type": "string"}},
                    "required": ["q"],
                },
            ),
            _Tool(name="get-b", description=None, input_schema={"properties": {}}),
        ]

    async def __call__(self, ref, *, team_id, agent_id):
        self.calls.append((ref, team_id, agent_id))
        if self.error is not None:
            raise self.error
        return self.result if self.result else list(self.tools)


@pytest.fixture
def sdk_stub(monkeypatch):
    stub = _SdkStub()
    monkeypatch.setattr(mcpToolView, "list_tools_via_sdk", stub)
    return stub


async def _register(name: str = "chrome_devtools", kind: str = "mcp") -> None:
    entry = await mcpRegistryService.save_server(
        name=name, kind=kind, target="https://mcp.example.com/mcp"
    )
    assert getattr(entry, "name", None) == name and getattr(entry, "kind", None) == kind


@pytest.mark.asyncio
async def test_registry_mcp_entry_lists_tools_via_sdk(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """判据 1：命中 kind=mcp ⇒ SDK 活体 + 归一化清单 + 不落回 mcp2cli。"""
    await _register()

    body = await tools.list_mcp_servers(name_or_target="chrome_devtools", _context=leader_ctx)

    assert body["success"] is True, body
    assert body["view"] == "live"
    assert body["kind"] == "mcp"
    assert body["kind_source"] == "registry"
    assert body["name"] == "chrome_devtools"
    assert body["count"] == 2
    assert [tool["name"] for tool in body["tools"]] == ["get-a", "get-b"]
    first = body["tools"][0]
    assert first["description"] == "取 A\n第二行不该进渲染首行"
    assert first["input_schema"]["required"] == ["q"]
    assert len(sdk_stub.calls) == 1, "命中 kind=mcp 应恰好连一次"
    assert stub_mcp2cli.runtime_argvs == [], "kind=mcp 不得落到 mcp2cli（会报 mcp_invalid_kind）"


@pytest.mark.asyncio
async def test_unregistered_explicit_mcp_kind_fails_early_and_never_connects(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """判据 2：未命中 + 显式 `kind="mcp"` ⇒ 早报指路，不连 SDK、不调 mcp2cli。"""
    body = await tools.list_mcp_servers(
        name_or_target="https://mcp.example.com/mcp", kind="mcp", _context=leader_ctx
    )

    assert body["success"] is False, body
    assert body["error_code"] == "mcp_kind_requires_registry", body
    assert body["view"] == "live"
    assert "mcp config add" in body["message"], "必须给出登记这一步的指路"
    assert sdk_stub.calls == [], "未登记的 MCP target 不得尝试直连"
    assert stub_mcp2cli.runtime_argvs == [], "也不得回落到 mcp2cli"


@pytest.mark.asyncio
async def test_live_view_does_not_fall_back_to_registry_config(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """判据 3：连不上 = 失败，返回体里不得出现任何"像清单"的数据（禁止拿配置冒充）。"""
    await _register()
    sdk_stub.error = RuntimeError("connection refused")

    body = await tools.list_mcp_servers(name_or_target="chrome_devtools", _context=leader_ctx)

    assert body["success"] is False, body
    assert body["view"] == "live"
    assert "connection refused" in body["message"]
    assert "tools" not in body, "失败体不得夹带工具清单"
    assert "servers" not in body, "失败体不得回落成注册表列表"
    assert body["kind"] == "mcp" and body["kind_source"] == "registry"


@pytest.mark.asyncio
async def test_tool_and_console_share_one_view(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """判据 4：工具面与 console `mcp list <name>` 用同一份数据来源与同一份渲染。"""
    await _register()

    via_tool = await tools.list_mcp_servers(
        name_or_target="chrome_devtools", _context=leader_ctx
    )
    # console 两种渲染档位各取一次：json 看结构化清单、text 看人读渲染（能力不降）。
    via_console_json = await consoleMcp.dispatch(
        "mcp", ["mcp", "list", "chrome_devtools", "--output", "json"], leader_ctx
    )
    via_console_text = await consoleMcp.dispatch(
        "mcp", ["mcp", "list", "chrome_devtools"], leader_ctx
    )

    assert via_tool["count"] == via_console_json["count"] == 2
    tool_names = [tool["name"] for tool in via_tool["tools"]]
    assert tool_names == ["get-a", "get-b"]
    # console 的 JSON 形态仍是 SDK 原始 dump（不因统一而退化），但工具名必须同批。
    assert [tool["name"] for tool in via_console_json["tools"]] == tool_names
    text = via_console_text["text"]
    assert "chrome_devtools：2 个工具" in text
    for name in tool_names:
        assert name in text
    assert len(sdk_stub.calls) == 3, "每个入口各连一次（同一数据来源，不共享缓存）"


@pytest.mark.asyncio
async def test_disabled_mcp_entry_reports_disabled_without_connecting(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """判据 5：禁用项 ⇒ `mcp_server_disabled`，且不发起连接。"""
    await _register()
    disabled = await mcpRegistryService.set_enabled("chrome_devtools", False)
    assert disabled is not None

    body = await tools.list_mcp_servers(name_or_target="chrome_devtools", _context=leader_ctx)

    assert body["success"] is False, body
    assert body["error_code"] == "mcp_server_disabled", body
    assert sdk_stub.calls == [], "禁用项不得连服务"
    assert stub_mcp2cli.runtime_argvs == []


@pytest.mark.asyncio
async def test_no_arg_is_registry_view_and_never_connects(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """判据 6：无参 = 配置视角（`view="registry"`），纯本地、零连接。"""
    await _register()

    body = await tools.list_mcp_servers(_context=leader_ctx)

    assert body["success"] is True and body["view"] == "registry"
    assert body["count"] == 1 and body["servers"][0]["name"] == "chrome_devtools"
    assert "tools" not in body
    assert sdk_stub.calls == [], "配置视角禁止连接任何 server"
    assert stub_mcp2cli.runtime_argvs == []


@pytest.mark.asyncio
async def test_openapi_entry_still_goes_through_mcp2cli(
    mcp_db, leader_ctx, loaded_tools, stub_mcp2cli, sdk_stub
):
    """反向：kind=openapi 的登记项仍走 mcp2cli（分派不得把 openapi 也吞进 SDK）。"""
    await _register(name="spec_a", kind="openapi")

    body = await tools.list_mcp_servers(name_or_target="spec_a", _context=leader_ctx)

    assert body["success"] is True, body
    assert body["view"] == "live" and body["kind_source"] == "registry"
    assert stub_mcp2cli.runtime_argvs, "kind=openapi 必须仍经 mcp2cli"
    assert stub_mcp2cli.runtime_argvs[-1][0] == "--spec"
    assert sdk_stub.calls == [], "kind=openapi 不得走 SDK 路径"
