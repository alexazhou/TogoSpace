"""`console resource` 命令组（#434 任务 6）：命令表、位置参数映射、与直调一致。

`help resource` 单独由 `test_console_meta` / `test_console_rc4_validation_matrix` 的
「逐命令渲染」判据兜住（它们按命令表全量遍历，新增命令自动进样本）；本文件只钉三件
任务书明确要求的事：

1. **五条命令齐备、资源词是 `resource`**，且每条都转发到**同名工具**
   （`ls` → `list_resources` 这类命名差异是容易抄错的地方）；
2. **位置参数映射**：`get` / `rm` / `download <id>` 的 `<id>` 落到 `resource_id`，
   `upload <file>` 落到 `file_path`（写错就变成「上传了错的路径」这类静默错误）；
3. **console 与直调结果一致**：同一个 service 替身，`console('resource ls ...')`
   的两跳结果必须与直接 `run_tool_call` 的结果逐字相同 —— 这条才是任务书
   「`console` 调用与直调结果一致」的判据，光看命令表存在证明不了它。
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock

import pytest

from exception import ForwardToolCall
from service.agentService import toolRegistry
from service.funcToolService import core as funcCore
from service.funcToolService import tools
from service.funcToolService.consoleTool import console
from service.roomService import ToolCallContext
from util import llmApiUtil

#: 命令 key → 目标工具（`ls` / `rm` 的命名映射是手抄的，必须逐条钉住）。
EXPECTED_COMMANDS: dict[str, str] = {
    "resource ls": "list_resources",
    "resource get": "get_resource",
    "resource upload": "upload_resource",
    "resource download": "download_resource",
    "resource rm": "delete_resource",
}


def _ctx(tool_name: str = "console") -> ToolCallContext:
    return ToolCallContext(agent_id=1, team_id=1, tool_name=tool_name)


def _registry() -> toolRegistry.AgentToolRegistry:
    funcCore.load_func_tools()
    funcCore.load_container_func_tools()
    registry = toolRegistry.AgentToolRegistry()
    for tool in funcCore.get_all_tools(include_container_tools=True):
        registry.register(tool, funcCore.run_tool_call)
    return registry


def _tool_call(name: str, args: dict) -> llmApiUtil.OpenAIToolCall:
    return llmApiUtil.OpenAIToolCall(
        id="tc_resource",
        function={"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
    )


async def _forward_args(command: str) -> tuple[str, dict[str, Any]]:
    """跑一遍 console，返回 (转发目标, 转发参数)。

    取 `forward.tool_args` 而非 `forward.args`：后者是 `BaseException.args`。
    """
    with pytest.raises(ForwardToolCall) as excinfo:
        await console(command, _context=_ctx())
    forward = excinfo.value
    return forward.tool_name, dict(forward.tool_args)


# --------------------------------------------------------------------------- #
# 1. 命令表
# --------------------------------------------------------------------------- #
def test_command_group_is_complete_and_points_to_the_right_tools():
    """五条命令齐备，且逐条映射到正确的工具名。"""
    from service.funcToolService import consoleRegistry

    table = consoleRegistry.get_table()
    actual = {cmd.key: cmd.tool_name for cmd in table.specs if cmd.decl.resource == "resource"}

    assert actual == EXPECTED_COMMANDS, actual


def test_resource_group_sits_between_task_and_container_in_help():
    """`RESOURCE_ORDER` 里的位置决定 help 摘要顺序（不是路由，但改动会被模型看见）。"""
    from service.funcToolService import consoleRegistry

    order = list(consoleRegistry.RESOURCE_ORDER)
    assert order.index("resource") == order.index("task") + 1
    assert order.index("resource") < order.index("container")


# --------------------------------------------------------------------------- #
# 2. 位置参数映射
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("command", "target", "expected"),
    [
        ("resource get 12", "get_resource", {"resource_id": 12}),
        ("resource rm 12", "delete_resource", {"resource_id": 12}),
        ("resource download 12", "download_resource", {"resource_id": 12}),
        ("resource upload /tmp/a.csv", "upload_resource", {"file_path": "/tmp/a.csv"}),
    ],
)
async def test_positional_arguments_map_to_declared_names(command, target, expected):
    """`<id>` / `<file>` 位置槽按声明顺序落到正确参数名。"""
    actual_target, args = await _forward_args(command)
    assert actual_target == target
    assert args == expected, args


async def test_options_and_aliases_reach_the_tool():
    """选项与短别名都映射到真参数名（`--mime` → `mime_type` 等）。"""
    target, args = await _forward_args(
        "resource ls --prefix /reports --mime image/ --creator -1 --kw 报告"
    )
    assert target == "list_resources"
    assert args["prefix"] == "/reports"
    assert args["mime_type"] == "image/"
    assert args["creator_id"] == -1
    assert args["keyword"] == "报告"

    target, args = await _forward_args(
        'resource upload /tmp/a.csv --path /reports/ --description "说明"'
    )
    assert target == "upload_resource"
    assert args["resource_path"] == "/reports/"
    assert args["description"] == "说明"
    assert args["file_path"] == "/tmp/a.csv"

    target, args = await _forward_args("resource download 7 --dest out/b.csv --overwrite")
    assert target == "download_resource"
    assert args["dest_path"] == "out/b.csv"
    assert args["overwrite"] is True


async def test_missing_positional_is_rejected_by_arity():
    """缺 `<id>` 必须在解析层被拒，不能带着 `resource_id=None` 往下走。"""
    result = await console("resource get", _context=_ctx())
    assert result["success"] is False
    assert result["error_code"] == "invalid_argument_count", result


# --------------------------------------------------------------------------- #
# 2b. 整数选项的「值域例外」（`Target.allow_non_positive`）
#
# console 的 integer 选项默认按**正整数**收敛（id 语义），但 `--creator-id -1`
# （Operator）与 `--offset 0`（第一页）都是合法值。这里同时钉两侧：例外参数放行，
# 同一命令的其它整数选项与位置槽**照旧**只收正整数 —— 只测放行那一侧的话，
# 「整条命令都放宽」也能绿。
# --------------------------------------------------------------------------- #
async def test_creator_id_and_offset_accept_non_positive_values():
    """`--creator-id -1`（Operator）与 `--offset 0`（首页）必须能转发下去。"""
    target, args = await _forward_args("resource ls --creator-id -1 --offset 0")
    assert target == "list_resources"
    assert args["creator_id"] == -1
    assert args["offset"] == 0

    # 长名与别名两条写法都要通（别名归一发生在收敛之后，漏一处就会打出不同结果）
    _, aliased = await _forward_args("resource ls --creator -1 --offset 0")
    assert aliased == args


@pytest.mark.parametrize("command", ["resource ls --limit 0", "resource ls --limit -5"])
async def test_other_integer_options_still_reject_non_positive(command):
    """反向对照：同一命令里没声明例外的整数选项照旧按正整数收敛。"""
    result = await console(command, _context=_ctx())
    assert result["success"] is False, result
    assert result["error_code"] == "invalid_target", result


@pytest.mark.parametrize("command", ["resource get 0", "resource rm -3"])
async def test_positional_id_slots_still_reject_non_positive(command):
    """位置槽走同一条收敛规则，例外不影响它们（防止「全局放宽」的改法蒙混）。"""
    result = await console(command, _context=_ctx())
    assert result["success"] is False, result
    assert result["error_code"] == "invalid_target", result


async def test_non_positive_does_not_mean_any_string():
    """例外只放宽符号，不放宽形态：`--creator-id abc` 仍是 `invalid_target`。"""
    result = await console("resource ls --creator-id abc", _context=_ctx())
    assert result["success"] is False, result
    assert result["error_code"] == "invalid_target", result


# --------------------------------------------------------------------------- #
# 3. console 与直调结果一致
# --------------------------------------------------------------------------- #
async def test_console_and_direct_call_return_identical_results(monkeypatch):
    """同一 service 替身下，两跳结果与直调结果逐字相同。

    替换的是 `resourceService.list_resources`（工具层的下游），而不是工具本身 ——
    这样 `console → 工具 → service` 的整条链都真的走了一遍。
    """
    from service import resourceService

    payload = {"items": [{"id": 1, "resource_path": "/a.csv"}], "total": 1, "limit": 50, "offset": 0}
    stub = AsyncMock(return_value=payload)
    monkeypatch.setattr(resourceService, "list_resources", stub)

    direct = await tools.list_resources(_context=_ctx(tool_name="list_resources"))

    registry = _registry()
    forwarded = await registry.execute_tool_call(
        _tool_call("console", {"command": "resource ls --prefix /reports"}),
        context=_ctx(),
    )

    assert forwarded.success is True, forwarded.result
    assert forwarded.result == direct, (forwarded.result, direct)
    # 转发确实带上了命令里的选项（不是空参数打到同一个默认结果）
    assert stub.await_args.kwargs["prefix"] == "/reports"
    assert stub.await_args.args[0] == 1, "team_id 是位置参数，必须来自上下文而不是命令"


async def test_tool_requires_agent_context():
    """缺上下文时工具都明确拒绝，而不是拿 `team_id=None` 去查库。"""
    from exception import TogoException

    results = [
        await tools.list_resources(_context=None),
        await tools.get_resource(resource_id=1, _context=None),
        await tools.delete_resource(resource_id=1, _context=None),
        await tools.upload_resource(file_path="/tmp/a.csv", _context=None),
        await tools.download_resource(resource_id=1, _context=None),
    ]
    for result in results:
        assert result["success"] is False, result
        assert "上下文" in result["message"], result

    # 异常类型没被吞成裸 Exception：`_require_resource_context` 抛的是 TogoException
    with pytest.raises(TogoException):
        tools._require_resource_context(None)
