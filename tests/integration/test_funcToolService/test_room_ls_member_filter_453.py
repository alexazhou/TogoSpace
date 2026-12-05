"""#453 集成：`room ls` 按成员过滤走**真实 console 入口**（`improve_01.md` §7「集成」）。

单元测试用替身证明判定逻辑，这里证明三件替身证不了的事：

1. **真入口可达**：`console("room ls --member …")` 的选项真被解析成工具参数（别名
   `--member` / `--member-id` 与长形态都要通），不是「单测里调函数能跑」；
2. **真库口径**：`members` 与过滤都读 `rooms.agent_ids`，含离职成员与 `OPERATOR(-1)`；
3. **`room get` 不受影响**：同一次真实调用里，单查分支的返回体不带 `count` /
   `applied_filters`。

为什么单开一个类而不是塞进 `test_console_tool.py`：那个类有「成员集合相同的房间不能重复
创建」的既有约束（`ROOM_DUPLICATE`）与用例顺序耦合，往里面加房间会把别人的用例弄红。
这里自建团队与房间，互不干扰。
"""

from __future__ import annotations

import json
import os
import sys

import pytest

import service.agentService as agentService
import service.ormService as ormService
import service.persistenceService as persistenceService
from constants import EmployStatus, RoleTemplateType, RoomType, SpecialAgent
from dal.db import gtAgentManager, gtRoleTemplateManager, gtRoomManager, gtTeamManager
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtRoleTemplate import GtRoleTemplate
from model.dbModel.gtRoom import GtRoom
from model.dbModel.gtTeam import GtTeam
from service.agentService.toolRegistry import AgentToolRegistry
from service.roomService import ToolCallContext
from util.llmApiUtil import OpenAIToolCall

from ...base import ServiceTestCase
from .test_console_tool import _build_registry

TEAM = "room_ls_member_filter_453"
OPERATOR_ID = int(SpecialAgent.OPERATOR.value)
SYSTEM_ID = int(SpecialAgent.SYSTEM.value)

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


def _tool_call(command: str, payload: dict | None = None) -> OpenAIToolCall:
    arguments: dict = {"command": command}
    if payload is not None:
        arguments["payload"] = payload
    return OpenAIToolCall(
        id="call_453", function={"name": "console", "arguments": json.dumps(arguments)},
    )


class TestRoomLsMemberFilter453(ServiceTestCase):
    """真入口：`room ls` 的成员过滤。"""

    _registry: AgentToolRegistry

    @classmethod
    async def async_setup_class(cls):
        await ormService.startup(cls._get_test_db_path())
        await persistenceService.startup()
        # `OPERATOR(-1)` 的成员记录由 `agentService.startup()` 建立（产品口径：服务启动即保证
        # 特殊成员存在）。不启它的话「按 `OPERATOR` / `操作者` 过滤」测的是一条生产上不存在的
        # 环境，会得到 not_found 的假红。
        await agentService.startup()

        team = await gtTeamManager.save_team(GtTeam(name=TEAM))
        cls.team_id = team.id
        template = await gtRoleTemplateManager.save_role_template(
            GtRoleTemplate(name="room_ls_453_role", soul="soul", type=RoleTemplateType.USER)
        )
        await gtAgentManager.batch_save_agents(
            team.id,
            [
                # display_name 与 name 不同：验证「界面上看到的名字也能过滤」。
                GtAgent(
                    team_id=team.id, name="alice", role_template_id=template.id,
                    i18n={"display_name": {"zh-CN": "阿丽丝", "en": "Alice"}},
                ),
                GtAgent(team_id=team.id, name="bob", role_template_id=template.id),
                # 离职成员：房间 agent_ids 是静态快照，他仍可能在房间里。
                GtAgent(
                    team_id=team.id, name="gone", role_template_id=template.id,
                    employ_status=EmployStatus.OFF_BOARD,
                ),
            ],
        )
        agents = {agent.name: agent for agent in await gtAgentManager.get_team_all_agents(team.id)}
        cls.agents = agents
        alice = agents["alice"].id
        bob = agents["bob"].id
        gone = agents["gone"].id

        await gtRoomManager.save_room(GtRoom(
            team_id=team.id, name="r_bob_only", type=RoomType.PRIVATE, agent_ids=[bob],
        ))
        await gtRoomManager.save_room(GtRoom(
            team_id=team.id, name="r_alice_bob", type=RoomType.PRIVATE, agent_ids=[alice, bob],
        ))
        await gtRoomManager.save_room(GtRoom(
            team_id=team.id, name="r_alice_gone", type=RoomType.PRIVATE, agent_ids=[alice, gone],
        ))
        # SYSTEM 不是人：即使历史数据里挂着它，也不该影响 members 与过滤结果。
        await gtRoomManager.save_room(GtRoom(
            team_id=team.id, name="r_operator_alice_system", type=RoomType.PRIVATE,
            agent_ids=[OPERATOR_ID, alice, SYSTEM_ID],
        ))

        cls._registry = _build_registry(is_root_leader=True)

    @classmethod
    async def async_teardown_class(cls):
        await agentService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()

    def _ctx(self) -> ToolCallContext:
        return ToolCallContext(
            agent_id=self.agents["alice"].id, team_id=self.team_id, tool_name="console",
        )

    async def _call(self, command: str) -> dict:
        result = await self._registry.execute_tool_call(_tool_call(command), self._ctx())
        return result.result

    # ---------------- ① 真入口：按名字 / 显示名 / any / all ----------------

    async def test_room_ls_filters_by_member_name(self):
        """`room ls --member alice`：返回的**每个**房间的 `members` 都含 alice。"""
        listed = await self._call("room ls --member alice")

        assert listed["success"] is True, listed
        names = [room["room_name"] for room in listed["rooms"]]
        assert names == ["r_alice_bob", "r_alice_gone", "r_operator_alice_system"], names
        assert all("alice" in room["members"] for room in listed["rooms"]), listed
        assert len(listed["rooms"]) == 3, listed

    async def test_room_ls_filters_by_display_name(self):
        """界面上的显示名（`阿丽丝`）同样能过滤到同一批房间。"""
        listed = await self._call("room ls --member 阿丽丝")

        assert listed["success"] is True, listed
        assert [room["room_name"] for room in listed["rooms"]] == [
            "r_alice_bob", "r_alice_gone", "r_operator_alice_system",
        ]

    async def test_room_ls_match_all_requires_everyone(self):
        """`--member alice --member bob --match all` 只要同时含两人的房间。"""
        listed = await self._call("room ls --member alice --member bob --match all")

        assert listed["success"] is True, listed
        assert [room["room_name"] for room in listed["rooms"]] == ["r_alice_bob"], listed

    async def test_room_ls_member_id_channel(self):
        """`--member-id` 是精确通道，绕过名称解析。"""
        bob_id = self.agents["bob"].id
        listed = await self._call(f"room ls --member-id {bob_id}")

        assert listed["success"] is True, listed
        assert [room["room_name"] for room in listed["rooms"]] == ["r_alice_bob", "r_bob_only"]
        assert set(listed) == {"success", "rooms"}, sorted(listed)

    # ---------------- ② 真库口径：离职成员 / OPERATOR / SYSTEM ----------------

    async def test_offboard_member_is_still_filterable(self):
        """离职成员仍在房间里 ⇒ 按名字必须查得到（只查在职会「看得见却查不到」）。"""
        listed = await self._call("room ls --member gone")

        assert listed["success"] is True, listed
        assert [room["room_name"] for room in listed["rooms"]] == ["r_alice_gone"], listed

    async def test_operator_is_filterable_and_system_is_not_in_members(self):
        """`OPERATOR(-1)` 是真实成员（可过滤）；`SYSTEM(-2)` 不是（不在 `members` 里）。"""
        by_operator = await self._call("room ls --member OPERATOR")
        assert by_operator["success"] is True, by_operator
        assert [room["room_name"] for room in by_operator["rooms"]] == [
            "r_operator_alice_system",
        ], by_operator

    async def test_members_never_include_system(self):
        """含 `SYSTEM` 的历史房间里，`members` 只有真人 + `OPERATOR`。"""
        listed = await self._call("room ls --member OPERATOR")
        room = listed["rooms"][0]

        assert "SYSTEM" not in room["members"], room
        assert room["member_count"] == len(room["members"]) == 2, room

    # ---------------- ③ 错误与不变性 ----------------

    async def test_unknown_member_reports_not_found(self):
        result = await self._call("room ls --member 没有这个人")

        assert result["success"] is False, result
        assert result["error_code"] == "not_found", result
        assert "没有这个人" in result["message"], result["message"]

    async def test_no_filter_response_has_no_new_fields(self):
        """无过滤的 `room ls` 顶层仍只有 `success` / `rooms`（与改动前逐字段一致）。"""
        listed = await self._call("room ls")

        assert set(listed) == {"success", "rooms"}, sorted(listed)
        assert len(listed["rooms"]) == 4, listed

    async def test_room_get_is_unaffected(self):
        """`room get <id>` 不受过滤参数影响：返回体是单数 `room`，不带 `count`。"""
        listed = await self._call("room ls --member bob")
        picked = listed["rooms"][0]["room_id"]

        detail = await self._call(f"room get {picked}")

        assert set(detail) == {"success", "room"}, sorted(detail)
        assert detail["room"]["room_id"] == picked

    async def test_room_ls_to_get_closure_still_works(self):
        """过滤后的结果里取的 `room_id` 仍能喂给 `room get`（#335 闭环不退化）。"""
        listed = await self._call("room ls --member alice")
        picked = listed["rooms"][0]["room_id"]

        detail = await self._call(f"room get {picked}")

        assert detail["success"] is True, detail
        assert detail["room"]["room_id"] == picked
