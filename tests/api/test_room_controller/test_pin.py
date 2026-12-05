"""API 测试：`POST /teams/{team_id}/rooms/{room_id}/pin.json`（#465）。

为什么需要这一层：service 层的判据（`tests/integration/test_room_service/test_room_pin.py`）
证明的是「`set_room_pinned` 会写库」，但 Operator 真实路径是**这个 HTTP 接口**。
路由注册、请求体解析（`{"pinned": bool}`）、回显形状三者任一出错，
service 层都发现不了 —— 例如 `route.py` 少一行，前端会拿到 404 而所有单测全绿。

判据：
- pin 后接口回显 `status="pinned"` 且 `pinned_at` 非空；列表接口里同一房间也带着 `pinned_at`（A 的端到端一半）；
- 重复 pin 幂等（时间不刷新）；
- unpin 后回显两列为 null，列表里也回到 null；
- 不存在的房间 ⇒ 404（不静默成功）。
"""

import os
import sys

import aiohttp

from ...base import ServiceTestCase

_TEAM = "e2e"

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


class TestRoomPinApi(ServiceTestCase):
    """`pin.json` 的端到端行为（起真实后端）。"""

    requires_backend = True
    requires_mock_llm = True

    async def _get_team_id(self) -> int:
        async with aiohttp.ClientSession() as client:
            async with client.get(f"{self.backend_base_url}/teams/list.json") as resp:
                assert resp.status == 200
                data = await resp.json()
        team = next(t for t in data["teams"] if t["name"] == _TEAM)
        return team["id"]

    async def _get_first_room(self) -> tuple[int, int]:
        team_id = await self._get_team_id()
        async with aiohttp.ClientSession() as client:
            async with client.get(
                f"{self.backend_base_url}/rooms/list.json?team_id={team_id}"
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
        assert data["rooms"], "测试团队里应至少有一个房间"
        return team_id, data["rooms"][0]["gt_room"]["id"]

    async def _pin(self, team_id: int, room_id: int, pinned: bool) -> dict:
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/{room_id}/pin.json",
                json={"pinned": pinned},
            ) as resp:
                assert resp.status == 200, await resp.text()
                return await resp.json()

    async def _pin_of(self, team_id: int, room_id: int):
        async with aiohttp.ClientSession() as client:
            async with client.get(
                f"{self.backend_base_url}/rooms/list.json?team_id={team_id}"
            ) as resp:
                assert resp.status == 200
                data = await resp.json()
        room = next(r for r in data["rooms"] if r["gt_room"]["id"] == room_id)
        return room["gt_room"].get("pinned_at")

    async def test_pin_then_unpin_round_trip(self):
        """pin ⇒ 回显与列表都带时间；unpin ⇒ 都回到 null。"""
        team_id, room_id = await self._get_first_room()

        pinned = await self._pin(team_id, room_id, True)
        assert pinned["status"] == "pinned"
        assert pinned["room_id"] == room_id
        assert pinned["pinned_at"], "置顶后应回显 pinned_at"
        assert pinned["pin_order"] is None, "pin_order 本期不写值"
        assert await self._pin_of(team_id, room_id) == pinned["pinned_at"]

        unpinned = await self._pin(team_id, room_id, False)
        assert unpinned["status"] == "unpinned"
        assert unpinned["pinned_at"] is None
        assert unpinned["pin_order"] is None
        assert await self._pin_of(team_id, room_id) is None

    async def test_repeated_pin_is_idempotent(self):
        """重复置顶：第二次回显的时间与第一次相同（不刷新）。"""
        team_id, room_id = await self._get_first_room()

        first = await self._pin(team_id, room_id, True)
        second = await self._pin(team_id, room_id, True)

        assert second["pinned_at"] == first["pinned_at"], "重复置顶改变了置顶时间"

        # 收尾：不把测试状态留在库里（同类的其他用例可能读同一间房）
        await self._pin(team_id, room_id, False)

    async def test_pin_unknown_room_returns_error(self):
        """不存在的房间：HTTP 400 + `error_code=room_not_found`，不静默成功。

        断言具体状态码而不是「不等于 200」：路由不存在时 tornado 会回 **405**，
        「!= 200」那种写法在「接口根本没实现」的树上也会绿 —— 判据就没区分力了。
        """
        team_id = await self._get_team_id()
        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/teams/{team_id}/rooms/99999999/pin.json",
                json={"pinned": True},
            ) as resp:
                assert resp.status == 400, await resp.text()
                data = await resp.json()
        assert data.get("error_code") == "room_not_found", data
