"""#504：单房间（无其它房间干扰）下，投一条消息后房间必须收敛到 IDLE 且**真实条数不再增长**。

**为什么要独立一个包 + 独立配置**：`tests/api/test_room_controller` 的后端上有 3 个 v6test
房间（`alice_private` / `public_group` / 部门房间），各房间的回合会同时跑；此时
`alice_private` 的条数增长不再只取决于它自己的回合（其它房间回合里的 `send_chat_msg`
也可能落到它身上），所以「条数不再增长」这条判据只能在**单房间**环境里钉，否则它测的
不是本单要保证的东西。收敛本身（回到 IDLE）在两种环境下都成立，两处都验。
"""
import asyncio
import os
import sys
import time

import aiohttp
import pytest

from ...base import ServiceTestCase

_TEAM = "v6test"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class TestRoomConvergence504(ServiceTestCase):
    requires_backend = True
    requires_mock_llm = True
    use_custom_config = True

    async def _team_id(self) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(t for t in data["teams"] if t["name"] == _TEAM)["id"]

    async def _room_id(self, team_id: int) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/list.json?team_id={team_id}") as resp:
                assert resp.status == 200
                data = await resp.json()
        return next(r for r in data["rooms"] if r["gt_room"]["name"] == "alice_private")["gt_room"]["id"]

    async def _wait_idle(self, team_id: int, room_id: int, query: str) -> dict:
        async with aiohttp.ClientSession() as client:
            async with client.get(
                f"{self.backend_base_url}/teams/{team_id}/rooms/{room_id}/wait_idle.json?{query}"
            ) as resp:
                assert resp.status == 200, await resp.text()
                return await resp.json()

    async def _db_messages(self, room_id: int) -> list:
        """真实消息条数（`messages/list.json` 返回全量，不是内存窗口 ≤100）。"""
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/rooms/{room_id}/messages/list.json") as resp:
                assert resp.status == 200
                return (await resp.json())["messages"]

    async def test_single_post_converges_to_idle_and_stops_growing(self):
        team_id = await self._team_id()
        room_id = await self._room_id(team_id)

        # 初始房间（未投递前）应已静止：系统开场消息 + 首轮 skip 回合
        boot = await self._wait_idle(team_id, room_id, "timeout_ms=15000")
        assert boot["status"] == "idle", f"房间初始就没有静止，后续判据无从验证：{boot}"
        before = len(await self._db_messages(room_id))

        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": "#504：投一条，房间应收敛"},
            ) as resp:
                assert resp.status == 200, await resp.text()

        started = time.monotonic()
        data = await self._wait_idle(team_id, room_id, "timeout_ms=20000")
        elapsed = time.monotonic() - started
        assert data["status"] == "idle", (
            "投一条消息后 20s 内没有回到 idle ⇒ mock 的 tool_call.id 很可能又被写成跨轮相同，"
            f"finish_action 被判已执行、回合永不结束（#498/#504）：{data}"
        )
        assert data["current_turn_agent_id"] is None, data
        assert data["has_unfinished_job"] is False, data

        after_idle = len(await self._db_messages(room_id))
        assert after_idle > before, f"投递后条数没有增加，探针可能没生效：{before} → {after_idle}"

        # 稳定期内真实条数不得再增长（**真实总数**，不是内存窗口计数）
        await asyncio.sleep(2.0)
        settled = len(await self._db_messages(room_id))
        assert settled == after_idle, (
            f"收敛到 idle 之后真实条数仍在增长：{after_idle} → {settled}（{elapsed:.2f}s 收敛）"
        )

        # 再投一条，仍应收敛（不是「只对第一条有效」）
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": "#504：第二条，仍应收敛"},
            ) as resp:
                assert resp.status == 200, await resp.text()
        second = await self._wait_idle(team_id, room_id, "timeout_ms=20000")
        assert second["status"] == "idle", second
        after_second = len(await self._db_messages(room_id))
        await asyncio.sleep(1.0)
        assert len(await self._db_messages(room_id)) == after_second, (
            f"第二条投递收敛后真实条数仍在增长：{after_second} → {len(await self._db_messages(room_id))}"
        )
