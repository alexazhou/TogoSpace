from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from service import teamService


@pytest.mark.asyncio
async def test_clear_team_data_deletes_all_runtime_data(monkeypatch):
    """清空团队数据时应删除任务、历史、消息，并返回统计。"""
    monkeypatch.setattr(teamService, "stop_team_runtime", AsyncMock())
    # #433：清空团队数据现在也清资源（库记录 + team_<id>/ 目录）。这里只测编排，
    # 资源侧的语义由 tests/unit/service/test_resource_service.py 覆盖。
    delete_resources = AsyncMock(return_value={"records": 6, "files": 6, "dir_removed": True})
    monkeypatch.setattr(teamService.resourceService, "delete_all_team_resources", delete_resources)
    monkeypatch.setattr(teamService.gtScheduleJobManager, "delete_jobs_by_team", AsyncMock(return_value=3))
    monkeypatch.setattr(teamService.gtAgentTaskManager, "delete_tasks_by_team", AsyncMock(return_value=2))
    # v3：删任务前先清节点表（避免孤儿节点）
    monkeypatch.setattr(teamService.gtAgentTaskStageManager, "delete_stages_by_team", AsyncMock(return_value=2))
    monkeypatch.setattr(teamService.gtAgentHistoryManager, "delete_history_by_team", AsyncMock(return_value=5))
    monkeypatch.setattr(teamService.gtRoomMessageManager, "delete_messages_by_team", AsyncMock(return_value=10))
    monkeypatch.setattr(teamService.gtAgentActivityManager, "delete_activities_by_team", AsyncMock(return_value=8))
    monkeypatch.setattr(teamService.gtAgentMemoryManager, "delete_memories_by_team", AsyncMock(return_value=4))
    monkeypatch.setattr(teamService.gtRoomManager, "get_rooms_by_team", AsyncMock(return_value=[]))
    monkeypatch.setattr(teamService.gtRoomManager, "delete_rooms_by_ids", AsyncMock(return_value=0))
    reset_mock = AsyncMock()
    monkeypatch.setattr(teamService.gtRoomManager, "reset_room_runtime_state", reset_mock)

    result = await teamService.clear_team_data(1)

    assert result == {
        "tasks": 5, "histories": 5, "messages": 10, "rooms": 0,
        "activities": 8, "memories": 4, "resources": 6,
    }
    delete_resources.assert_awaited_once_with(1)
    teamService.gtRoomManager.delete_rooms_by_ids.assert_not_called()
    reset_mock.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_clear_team_data_deletes_non_dept_rooms(monkeypatch):
    """清空团队数据时应删除所有非 DEPT 房间，保留 DEPT 房间。"""
    monkeypatch.setattr(teamService, "stop_team_runtime", AsyncMock())
    # #433：清空团队数据现在也清资源（库记录 + team_<id>/ 目录）。这里只测编排，
    # 资源侧的语义由 tests/unit/service/test_resource_service.py 覆盖。
    delete_resources = AsyncMock(return_value={"records": 6, "files": 6, "dir_removed": True})
    monkeypatch.setattr(teamService.resourceService, "delete_all_team_resources", delete_resources)
    monkeypatch.setattr(teamService.gtScheduleJobManager, "delete_jobs_by_team", AsyncMock(return_value=0))
    monkeypatch.setattr(teamService.gtAgentTaskManager, "delete_tasks_by_team", AsyncMock(return_value=0))
    monkeypatch.setattr(teamService.gtAgentTaskStageManager, "delete_stages_by_team", AsyncMock(return_value=0))
    monkeypatch.setattr(teamService.gtAgentHistoryManager, "delete_history_by_team", AsyncMock(return_value=0))
    monkeypatch.setattr(teamService.gtRoomMessageManager, "delete_messages_by_team", AsyncMock(return_value=0))
    monkeypatch.setattr(teamService.gtAgentActivityManager, "delete_activities_by_team", AsyncMock(return_value=8))
    monkeypatch.setattr(teamService.gtAgentMemoryManager, "delete_memories_by_team", AsyncMock(return_value=0))

    rooms = [
        SimpleNamespace(id=1, tags=["DEPT"]),
        SimpleNamespace(id=2, tags=[]),
        SimpleNamespace(id=3, tags=None),
        SimpleNamespace(id=4, tags=["DEPT", "OTHER"]),
        SimpleNamespace(id=5, tags=["CUSTOM"]),
    ]
    monkeypatch.setattr(teamService.gtRoomManager, "get_rooms_by_team", AsyncMock(return_value=rooms))
    delete_mock = AsyncMock(return_value=3)
    monkeypatch.setattr(teamService.gtRoomManager, "delete_rooms_by_ids", delete_mock)
    reset_mock = AsyncMock()
    monkeypatch.setattr(teamService.gtRoomManager, "reset_room_runtime_state", reset_mock)

    result = await teamService.clear_team_data(1)

    assert result["rooms"] == 3
    assert result["activities"] == 8
    assert result["resources"] == 6
    # 只删除非 DEPT 房间: id 2 (tags=[]), 3 (tags=None), 5 (tags=["CUSTOM"])
    delete_mock.assert_awaited_once()
    deleted_ids = delete_mock.await_args.args[0]
    assert set(deleted_ids) == {2, 3, 5}
    reset_mock.assert_awaited_once_with(1)


@pytest.mark.asyncio
async def test_clear_agent_data_keeps_team_resources(monkeypatch):
    """`clear_agent_data` **不动团队资源**（产品口径：清 Agent 数据 ≠ 删团队数据）。

    资源属于团队级资料（`team_<id>/`），删某个 Agent 的历史时连带删掉别人上传的
    文件是不可逆的数据损失。这条用例把「不涉及」这件事钉成断言，而不是留在文档里。
    """
    history_mock = AsyncMock(return_value=1)
    memory_mock = AsyncMock(return_value=1)
    resources_mock = AsyncMock(return_value={"records": 0, "files": 0, "dir_removed": True})

    monkeypatch.setattr(
        teamService.gtAgentManager,
        "get_agent_by_id",
        AsyncMock(return_value=SimpleNamespace(id=5, team_id=1, name="阿张")),
    )
    monkeypatch.setattr(
        teamService.gtTeamManager, "get_team_by_id", AsyncMock(return_value=SimpleNamespace(id=1, name="demo"))
    )
    monkeypatch.setattr(teamService.gtAgentHistoryManager, "delete_history_by_agent", history_mock)
    monkeypatch.setattr(teamService.gtAgentMemoryManager, "delete_memories_by_agent", memory_mock)
    monkeypatch.setattr(teamService, "hot_reload_team", AsyncMock())
    monkeypatch.setattr(teamService.resourceService, "delete_all_team_resources", resources_mock)

    result = await teamService.clear_agent_data(5)

    assert result == {"histories": 1, "memories": 1}
    history_mock.assert_awaited_once_with(5)
    memory_mock.assert_awaited_once_with(5)
    resources_mock.assert_not_called()
