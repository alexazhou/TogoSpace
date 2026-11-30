"""#416：`get_agent_info` 详情模式补充 `model` / `effective_model` 单测。

分层口径：这里是**分支选择 + 值域契约**的单测，`llmService.resolve_model` 用替身注入，
因此能直接断言「有没有调用」「用什么入参调用」「返回值怎么拼」；真库里槽位/启用态
是否被正确解析属于 llmService 自己的测试，不在本单范围。

设计文档 §2.2 六场景 ↔ 用例映射：

| 场景 | 用例 |
| --- | --- |
| 1 默认未覆盖（`""` 跟随 `primary@system`） | `test_scenario1_default_follows_system_slot` |
| 2 显式配置系统槽位 | `test_scenario2_explicit_system_slot` |
| 3 显式指定同款模型 | `test_scenario3_explicit_same_model` |
| 4 显式指定其他模型 | `test_scenario4_explicit_other_model` |
| 5 解析失败降级 | `test_scenario5_value_error_degrades` / `test_scenario5_runtime_error_degrades` |
| 6 `claude_sdk` 驱动隔离 | `test_scenario6_claude_sdk_skips_resolve_model` / `test_scenario6_raw_string_driver_also_short_circuits` |

另有三条护栏：列表模式不带新键且**不触发解析**（`test_list_mode_*`）、
空白串归一为 None（`test_blank_model_normalized_to_null`）、
只捕获配置类异常（`test_programming_error_is_not_swallowed`）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

import service.agentService as agentService
import service.deptService as deptService
import service.llmService as llmService
import service.roomService as roomService
from constants import AgentStatus, DriverType, EmployStatus
from dal.db import gtScheduleJobManager
from model.dbModel.gtAgent import GtAgent
from service.funcToolService import tools
from service.roomService import ToolCallContext

TEAM_ID = 1


@pytest.fixture(autouse=True)
def _language_stub(monkeypatch):
    """详情分支会经 deptService 取部门路径，语言依赖全局 AppConfig；固定成 zh-CN。"""
    monkeypatch.setattr(tools.configUtil, "get_language", lambda: "zh-CN")
    yield


def _ctx() -> ToolCallContext:
    return ToolCallContext(agent_id=1, team_id=TEAM_ID, tool_name="get_agent_info")


def _agent(
    agent_id: int = 2,
    name: str = "bob",
    *,
    model: str = "",
    driver: Any = DriverType.NATIVE,
) -> GtAgent:
    return GtAgent(
        id=agent_id,
        team_id=TEAM_ID,
        name=name,
        role_template_id=21,
        employ_status=EmployStatus.ON_BOARD,
        model=model,
        driver=driver,
        i18n={},
    )


def _patch(monkeypatch, agents: list[GtAgent], resolve_model: Mock | None = None) -> Mock:
    """把 get_agent_info 的下游全部换成替身，返回 resolve_model 替身（默认恒报错兜底）。"""
    runtimes = [SimpleNamespace(gt_agent=agent, status=AgentStatus.IDLE) for agent in agents]
    monkeypatch.setattr(agentService, "get_team_agents", lambda team_id: runtimes)
    monkeypatch.setattr(deptService, "get_agent_depts", AsyncMock(return_value=[]))
    monkeypatch.setattr(roomService, "get_all_rooms", lambda: [])
    monkeypatch.setattr(
        gtScheduleJobManager, "get_first_unfinished_job", AsyncMock(return_value=None)
    )
    stub = resolve_model if resolve_model is not None else Mock(
        side_effect=AssertionError("本用例不应调用 resolve_model")
    )
    # 工具内部是 `from service import llmService` 后调 `llmService.resolve_model`，
    # 与这里 import 的是同一个模块对象，patch 模块属性对调用点生效。
    monkeypatch.setattr(llmService, "resolve_model", stub)
    return stub


def _resolve_to(model_name: str, provider_name: str) -> Mock:
    """resolve_model 替身：返回 (provider_cfg, model_cfg) —— 顺序与真实实现一致。"""
    return Mock(
        return_value=(
            SimpleNamespace(name=provider_name),
            SimpleNamespace(name=model_name),
        )
    )


async def _detail(monkeypatch, agent: GtAgent, resolve_model: Mock) -> dict:
    stub = _patch(monkeypatch, [agent], resolve_model)
    result = await tools.get_agent_info(agent_id=agent.id, _context=_ctx())
    assert result["success"] is True, result
    return result["agent"]


# =========================================================================== #
# 列表模式：字段零变化 + 零解析开销
# =========================================================================== #


@pytest.mark.asyncio
async def test_list_mode_has_no_model_keys_and_skips_resolution(monkeypatch):
    """无参列表：每一项都不含 `model` / `effective_model`，且**一次解析都不做**。

    两条都要断言：前者是契约（「不含新键」不能靠「我没加」来推），
    后者是设计目标（`agent ls` 不应因本单多付批量解析开销）。
    """
    stub = _patch(monkeypatch, [_agent(2, "bob"), _agent(3, "carol")])

    result = await tools.get_agent_info(_context=_ctx())

    assert result["success"] is True
    assert len(result["agents"]) == 2, "夹具没喂进数据时下面的断言会恒真"
    for entry in result["agents"]:
        assert "model" not in entry
        assert "effective_model" not in entry
        # 详情专属字段整体不越界，不只盯新加的两个。
        assert "rooms" not in entry
        assert "can_wake_up" not in entry
    assert stub.call_count == 0


# =========================================================================== #
# 场景 1-4：正常解析
# =========================================================================== #


@pytest.mark.asyncio
async def test_scenario1_default_follows_system_slot(monkeypatch):
    """DB 空串 ⇒ `model=None`（不回吐 `""`），effective 走默认槽位解析结果。"""
    stub = _resolve_to("deepseek-chat", "deepseek")

    agent = await _detail(monkeypatch, _agent(2, "bob", model=""), stub)

    assert agent["model"] is None
    assert agent["effective_model"] == "deepseek-chat@deepseek"
    # 空配置必须归一成 None 传给解者（None = 「取 default_models.primary」），
    # 传 "" 在真实实现里虽等价，但会把「未覆盖」表达成「显式空值」。
    assert stub.call_args.args == (None,)


@pytest.mark.asyncio
async def test_scenario2_explicit_system_slot(monkeypatch):
    """显式绑槽位 `primary@system`：model 原样返回配置值，effective 是槽位指向的模型。"""
    stub = _resolve_to("deepseek-chat", "deepseek")

    agent = await _detail(monkeypatch, _agent(2, "bob", model="primary@system"), stub)

    assert agent["model"] == "primary@system"
    assert agent["effective_model"] == "deepseek-chat@deepseek"
    assert stub.call_args.args == ("primary@system",)


@pytest.mark.asyncio
async def test_scenario3_explicit_same_model(monkeypatch):
    """显式钉死与默认同款模型：effective 相同，但 `model != None` 表明被单独覆盖过。"""
    stub = _resolve_to("deepseek-chat", "deepseek")

    agent = await _detail(
        monkeypatch, _agent(2, "bob", model="deepseek-chat@deepseek"), stub
    )

    assert agent["model"] == "deepseek-chat@deepseek"
    assert agent["effective_model"] == "deepseek-chat@deepseek"
    assert stub.call_args.args == ("deepseek-chat@deepseek",)


@pytest.mark.asyncio
async def test_scenario4_explicit_other_model(monkeypatch):
    """其他提供商的模型：拼装顺序必须是 `<model>@<provider>`。

    真实实现返回 `(provider_cfg, model_cfg)`，拼反了会得到
    `"anthropic@claude-sonnet-4-5"` —— 它看起来同样像合法标识，所以必须用
    provider/model 名字**不同**的夹具把顺序钉死。
    """
    stub = _resolve_to("claude-sonnet-4-5", "anthropic")

    agent = await _detail(
        monkeypatch, _agent(2, "bob", model="claude-sonnet-4-5@anthropic"), stub
    )

    assert agent["model"] == "claude-sonnet-4-5@anthropic"
    assert agent["effective_model"] == "claude-sonnet-4-5@anthropic"
    assert stub.call_args.args == ("claude-sonnet-4-5@anthropic",)


@pytest.mark.asyncio
async def test_blank_model_normalized_to_null(monkeypatch):
    """纯空白串与空串同义（DB 清洗残留），一律归一成 None。"""
    stub = _resolve_to("deepseek-chat", "deepseek")

    agent = await _detail(monkeypatch, _agent(2, "bob", model="   "), stub)

    assert agent["model"] is None
    assert stub.call_args.args == (None,)


# =========================================================================== #
# 场景 5：解析失败降级（查询本身不能报错）
# =========================================================================== #


@pytest.mark.asyncio
async def test_scenario5_value_error_degrades(monkeypatch):
    """模型被禁用/不存在 ⇒ ValueError 被捕获，`success` 仍 True，effective 为 None。"""
    stub = Mock(side_effect=ValueError("找不到提供商：disabled"))

    agent = await _detail(monkeypatch, _agent(2, "bob", model="bad@disabled"), stub)

    assert agent["model"] == "bad@disabled", "配置值要如实保留，否则看不出『配错了』"
    assert agent["effective_model"] is None


@pytest.mark.asyncio
async def test_scenario5_runtime_error_degrades(monkeypatch):
    """单测/未初始化 AppConfig 环境 ⇒ RuntimeError 也降级，不把详情查询打死。"""
    stub = Mock(side_effect=RuntimeError("AppConfig 未初始化，请先调用 configUtil.load(...)"))

    agent = await _detail(monkeypatch, _agent(2, "bob", model=""), stub)

    assert agent["model"] is None
    assert agent["effective_model"] is None


@pytest.mark.asyncio
async def test_programming_error_is_not_swallowed(monkeypatch):
    """程序缺陷（非配置类异常）必须照常抛出，不能伪装成「没配 LLM」。

    `effective_model=None` 是合法返回值；如果异常捕获范围宽到把 TypeError /
    AttributeError 也吞掉，字段类型错、None 参与运算这类缺陷就永远只有一个 null 可见。
    """
    stub = Mock(side_effect=TypeError("unsupported operand type(s)"))

    with pytest.raises(TypeError):
        await _detail(monkeypatch, _agent(2, "bob", model=""), stub)


# =========================================================================== #
# 场景 6：claude_sdk 驱动短路
# =========================================================================== #


@pytest.mark.asyncio
async def test_scenario6_claude_sdk_skips_resolve_model(monkeypatch):
    """claude_sdk 成员：effective 恒 None，且**没有调用** resolve_model。

    只断言结果为 None 不够——解析失败降级同样是 None。这里让替身一旦被调用就抛
    AssertionError（不属于被捕获的两类异常），把「按驱动短路」和「解析失败」分开。
    """
    stub = Mock(side_effect=AssertionError("claude_sdk 不应调用 resolve_model"))

    agent = await _detail(
        monkeypatch,
        _agent(2, "bob", model="claude-sonnet-4-5@anthropic", driver=DriverType.CLAUDE_SDK),
        stub,
    )

    assert agent["effective_model"] is None
    # 配置值仍如实返回：调用方要能看出「配了但不生效」。
    assert agent["model"] == "claude-sonnet-4-5@anthropic"
    assert stub.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("driver", ["claude_sdk", "CLAUDE_SDK"])
async def test_scenario6_raw_string_driver_also_short_circuits(monkeypatch, driver):
    """`driver` 是裸字符串时也必须短路。

    `GtAgent.driver` 是 `EnumField`：从库里读是枚举成员，但内存中新构造的对象/测试替身
    可能只挂了字符串。`"claude_sdk" == DriverType.CLAUDE_SDK` 恒为 False，
    直比会让 claude_sdk 成员被误报出本地默认模型（绿但结论错）。
    """
    stub = Mock(side_effect=AssertionError("裸字符串 driver 也应短路"))

    agent = await _detail(
        monkeypatch, _agent(2, "bob", model="", driver=driver), stub
    )

    assert agent["effective_model"] is None
    assert stub.call_count == 0


@pytest.mark.asyncio
async def test_non_claude_driver_string_still_resolves(monkeypatch):
    """反面对照：裸字符串 `"native"` 不能因为归一化被误判成 claude_sdk 而短路。"""
    stub = _resolve_to("deepseek-chat", "deepseek")

    agent = await _detail(monkeypatch, _agent(2, "bob", model="", driver="native"), stub)

    assert agent["effective_model"] == "deepseek-chat@deepseek"
    assert stub.call_count == 1
