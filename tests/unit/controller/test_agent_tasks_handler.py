"""Agent 任务列表接口（`GET /agents/<id>/tasks.json`）：视角与排序口径回归。

v3 单棒接力后，这个接口的过滤条件由 `scope` / `mine` 合并成 `view`：
- 未完成视图 → `view="holding"`（当前持棒待办，零噪音）；
- 含已关闭视图 → `view="participated"`（创建人 / 各棒负责人 / 当前持棒人），
  修复原 `scope="self"` 在已完成视图下漏掉「自己担任中间节点」任务的问题。

另外两条口径必须钉住：
1. **必须显式传 `view`**：服务层 `view=None` 是团队级全量查询的专用契约
   （`TeamTasksHandler` 用），Agent 面板省掉它就会退化成全团队列表；
2. Agent 任务卡按「最近修改在前」，不能依赖服务层的优先级优先默认值。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from controller import agentController
from dal.db import gtAgentTaskManager
from exception import TogoException


def _patch_agent(monkeypatch, *, exists: bool = True) -> None:
    monkeypatch.setattr(
        agentController.gtAgentManager,
        "get_agents_by_ids",
        AsyncMock(return_value=[SimpleNamespace(id=3, team_id=7)] if exists else []),
    )


def _build_handler(query: dict[str, str]) -> object:
    handler = object.__new__(agentController.AgentTasksHandler)
    handler.request = SimpleNamespace(
        query_arguments={key: [value.encode()] for key, value in query.items()}
    )
    return handler


def _patch_list_tasks(monkeypatch) -> dict:
    received: dict = {}

    async def _list(**kwargs):
        received.update(kwargs)
        return {"success": True, "tasks": [], "count": 0, "total": 0, "limit": kwargs["limit"]}

    monkeypatch.setattr(agentController.taskService, "list_tasks", _list)
    return received


async def test_agent_tasks_handler_requests_holding_view(monkeypatch):
    """未完成视图：`view="holding"` + `owner_id=被查看的 Agent` + 最近修改在前。"""
    _patch_agent(monkeypatch)
    received = _patch_list_tasks(monkeypatch)

    captured: list = []
    handler = _build_handler({})
    handler.return_json = captured.append

    await handler.get("3")

    assert received["view"] == "holding"
    assert received["owner_id"] == 3
    # `owner_id` 是「被查看者」、`caller_id` 是发起者：两者都是 3，但键不能合并
    assert received["caller_id"] == 3
    assert received["open_only"] is True
    assert received["order"] == gtAgentTaskManager.ORDER_UPDATED_DESC
    assert received["team_id"] == 7
    assert captured == [{"success": True, "tasks": [], "count": 0, "total": 0, "limit": 30}]


async def test_agent_tasks_handler_requests_participated_view_with_include_closed(monkeypatch):
    """含已关闭视图：`view="participated"`（覆盖中间节点 / 各级审核棒）。"""
    _patch_agent(monkeypatch)
    received = _patch_list_tasks(monkeypatch)

    handler = _build_handler({"include_closed": "1", "limit": "500"})
    handler.return_json = lambda _data: None

    await handler.get("3")

    assert received["view"] == "participated"
    assert received["owner_id"] == 3
    assert received["open_only"] is False
    # limit 仍夹在 1..100
    assert received["limit"] == 100


@pytest.mark.parametrize("query", [{}, {"include_closed": "true"}])
async def test_agent_tasks_handler_always_passes_explicit_view(monkeypatch, query: dict[str, str]):
    """两种视图都必须显式给 `view`，绝不能省成默认值。

    服务层 `view=None` = 全团队查询（`TeamTasksHandler` 专用契约），
    Agent 面板若继承这个默认值，面板会变成「团队所有任务」。
    """
    _patch_agent(monkeypatch)
    received = _patch_list_tasks(monkeypatch)

    handler = _build_handler(query)
    handler.return_json = lambda _data: None

    await handler.get("3")

    assert received["view"] in {"holding", "participated"}
    assert received["view"] is not None


async def test_agent_tasks_handler_rejects_unknown_agent(monkeypatch):
    """Agent 不存在时直接报 `agent_not_found`，不触发列表查询。"""
    _patch_agent(monkeypatch, exists=False)
    service = AsyncMock()
    monkeypatch.setattr(agentController.taskService, "list_tasks", service)

    handler = _build_handler({})
    handler.return_json = lambda _data: None

    with pytest.raises(TogoException) as exc_info:
        await handler.get("3")

    assert exc_info.value.error_code == "agent_not_found"
    service.assert_not_called()
