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

# 本文件 POST 的两条消息正文（要原样在差集里出现，见 `_assert_turn_really_ran`）
_POSTED_TEXT = "#504：投一条，房间应收敛"
_SECOND_TEXT = "#504：第二条，仍应收敛"

# mock 桩（`tests/mock_llm_server.py`）默认回复的固定开头：`Mock LLM 在 <room> 的回复`
_MOCK_REPLY_PREFIX = "Mock LLM 在 "
_ROOM = "alice_private"


def _msg(mid: int, content: str) -> dict:
    """构造 `messages/list.json` 里的消息形状（只保留判据用到的两个字段）。"""
    return {"id": mid, "content": content}


def _assert_turn_really_ran(before: list, after: list, posted_text: str, room_name: str) -> list:
    """断言「回合真的跑过」，而不只是「我 POST 的那条落了库」。

    **为什么不能只比总数**（#504 加固）：`len(after) > len(before)` 只要房间里有任何一条
    写入就成立，而 **POST 自己入库就能满足它** ⇒ 「POST 入库了、但房间根本没被调度去跑回合」
    这种情形下，`status=idle` / `current_turn=None` / `has_unfinished_job=False` 三条全成立、
    条数也「增加了」⇒ **四条判据全绿，而这条用例要证的事（回合跑过并收敛）根本没发生**。
    本文件另有 V2（固定 id ⇒ 回合不结束）/ V3（唯一 id 但不回 finish ⇒ 回合不结束）两格
    对照，它们都是「回合跑了收不了尾」，覆盖不到「压根没跑」，所以这一格必须单钉。

    判据性质：只看**差集**（`after` 里 id 不在 `before` 中的那些），要求同时成立——
      ① 我 POST 的那条**原样**出现在差集里（探针生效）；
      ② 差集里**至少有一条 mock 回复**（回合真的跑过）。
    缺 ② 就说明「只入库、没跑」，不是本用例要证的现象。
    """
    before_ids = {m["id"] for m in before}
    fresh = [m for m in after if m["id"] not in before_ids]
    contents = [str(m.get("content") or "") for m in fresh]
    assert posted_text in contents, (
        f"我 POST 的那条没有原样入库（探针可能没生效）：posted={posted_text!r}；差集内容={contents}"
    )
    assert any(c.startswith(_MOCK_REPLY_PREFIX) and room_name in c for c in contents), (
        "差集里只有「消息入库」、没有 mock 回复 ⇒ 房间根本没跑回合（不是「跑了并收敛」）："
        f"差集内容={contents}"
    )
    return fresh


def test_turn_ran_judgement_reds_when_only_post_landed():
    """**判据本身可单独打红**：「POST 入库、但房间没跑回合」这一份数据必须让它红。

    这正是加固前的漏网：同一份数据下，旧的 `len(after) > len(before)` 是**绿**的（下面第二条
    断言就是那个旧判据），所以它抓不住这个形态。
    """
    before = [_msg(1, "系统开场消息")]
    after = [_msg(1, "系统开场消息"), _msg(2, _POSTED_TEXT)]

    with pytest.raises(AssertionError, match="没有 mock 回复"):
        _assert_turn_really_ran(before, after, _POSTED_TEXT, _ROOM)

    assert len(after) > len(before), "旧判据（只比总数）在这份数据上是绿的——这就是它不够的原因"


def test_turn_ran_judgement_reds_when_post_missing():
    """反向也要打红：mock 回复在、但我 POST 的那条不在 —— 不许拿别的写入冒充自己的探针。"""
    before = [_msg(1, "系统开场消息")]
    after = [
        _msg(1, "系统开场消息"),
        _msg(2, f"{_MOCK_REPLY_PREFIX}{_ROOM} 的回复"),
    ]

    with pytest.raises(AssertionError, match="没有原样入库"):
        _assert_turn_really_ran(before, after, _POSTED_TEXT, _ROOM)


def test_turn_ran_judgement_passes_when_turn_really_ran():
    """正向对照：POST 那条 + 一条 mock 回复 ⇒ 通过，且返回的差集恰好是这两条。"""
    before = [_msg(1, "系统开场消息")]
    after = [
        _msg(1, "系统开场消息"),
        _msg(2, _POSTED_TEXT),
        _msg(3, f"{_MOCK_REPLY_PREFIX}{_ROOM} 的回复"),
    ]

    fresh = _assert_turn_really_ran(before, after, _POSTED_TEXT, _ROOM)

    assert [m["id"] for m in fresh] == [2, 3]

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
        before_msgs = await self._db_messages(room_id)
        before = len(before_msgs)

        async with aiohttp.ClientSession() as client:
            async with client.post(
                f"{self.backend_base_url}/rooms/{room_id}/messages/send.json",
                json={"content": _POSTED_TEXT},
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

        after_msgs = await self._db_messages(room_id)
        # 差集里必须同时有「我 POST 的那条」+「至少一条 mock 回复」：只比总数会放过
        # 「POST 入库了、但房间根本没跑回合」这一形态（见 `_assert_turn_really_ran`）。
        _assert_turn_really_ran(before_msgs, after_msgs, _POSTED_TEXT, _ROOM)
        after_idle = len(after_msgs)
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
                json={"content": _SECOND_TEXT},
            ) as resp:
                assert resp.status == 200, await resp.text()
        second = await self._wait_idle(team_id, room_id, "timeout_ms=20000")
        assert second["status"] == "idle", second
        after_second_msgs = await self._db_messages(room_id)
        _assert_turn_really_ran(after_msgs, after_second_msgs, _SECOND_TEXT, _ROOM)
        after_second = len(after_second_msgs)
        await asyncio.sleep(1.0)
        assert len(await self._db_messages(room_id)) == after_second, (
            f"第二条投递收敛后真实条数仍在增长：{after_second} → {len(await self._db_messages(room_id))}"
        )
