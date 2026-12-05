"""`GET /stats/token-usage.json` 的 API 判据（#480）：真后端、真库、真 HTTP。

分层：脏数据解析与四维分桶的纯逻辑在 `tests/unit/service/test_token_usage_service.py`；
这里只验「从 HTTP 进来、到库里出去」这一段：参数校验、日期边界（含端点 / 半开区间）、
下钻过滤、以及真实 SQL 路径下四个维度的 `total` 与逐项之和是否守恒。

造数方式与其它 controller 测试一致：后端是独立子进程，测试进程不持有 ormService 绑定，
所以用裸 sqlite3 往同一个库文件写行，写完立刻 commit + close。

**时间戳必须写死**：本接口按 `created_at` 过滤/分桶，靠「插入顺序 = 时间单调」蒙对等于没测。
"""

from __future__ import annotations

import os
import sqlite3
import sys

import aiohttp

from ...base import ServiceTestCase

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")


def _usage(prompt: int, completion: int, total: int, *, model: str | None = None) -> str:
    """造一条 usage JSON（可选带 #480 新增的 model 字段）。"""
    parts = [
        f'"prompt_tokens": {prompt}',
        f'"completion_tokens": {completion}',
        f'"total_tokens": {total}',
        '"compact_stage": "none"',
        '"overflow_retry": false',
    ]
    if model is not None:
        parts.append(f'"model": "{model}"')
    return "{" + ", ".join(parts) + "}"


class TestTokenUsageStatsController(ServiceTestCase):
    requires_backend = True

    # ------------------------------------------------------------------ 造数

    def _agent_rows(self) -> list[tuple[int, int, str]]:
        """返回后端测试库里 (agent_id, team_id, name)；库由后端启动时按预设团队建好。"""
        with sqlite3.connect(self._get_test_db_path()) as conn:
            # 只取真实成员：`-2`(SYSTEM) / `-1`(OPERATOR) 是特殊 agent，label 走专用 i18n 文案，
            # 拿它们做「成员显示名」断言会验到另一套逻辑（见 test_special_agent_filter_is_allowed）。
            rows = conn.execute("SELECT id, team_id, name FROM agents WHERE id > 0 ORDER BY id").fetchall()
        assert len(rows) >= 2, f"测试库里的 agent 不足以验证分维度：{rows}"
        return rows

    def _seed_history(
        self, agent_id: int, seq: int, created_at: str, usage: str | None, *, role: str = "ASSISTANT",
    ) -> None:
        with sqlite3.connect(self._get_test_db_path()) as conn:
            conn.execute(
                "INSERT INTO agent_histories"
                " (agent_id, seq, role, status, usage, created_at, updated_at)"
                " VALUES (?, ?, ?, 'SUCCESS', ?, ?, ?)",
                (agent_id, seq, role, usage, created_at, created_at),
            )
            conn.commit()

    async def _get(self, session: aiohttp.ClientSession, query: str) -> tuple[int, dict]:
        async with session.get(f"{self.backend_base_url}/stats/token-usage.json?{query}") as resp:
            return resp.status, await resp.json()

    # ------------------------------------------------------------------ 判据

    async def test_four_dimensions_share_one_total_and_add_up(self):
        """四个维度必须给出同一个 `total`，且各自 `items` 逐项相加等于它（守恒）。"""
        agent_a, team_a, name_a = self._agent_rows()[0]
        agent_b, team_b, name_b = self._agent_rows()[1]

        self._seed_history(agent_a, 9001, "2026-12-01 10:00:00.000001",
                           _usage(100, 10, 110, model="precise@svc"))
        self._seed_history(agent_a, 9002, "2026-12-01 23:59:59.999999", _usage(200, 20, 220))
        self._seed_history(agent_b, 9003, "2026-12-02 00:00:00.000000", _usage(300, 30, 330))

        expected_total_tokens = 110 + 220 + 330
        totals = []
        async with aiohttp.ClientSession() as session:
            for group_by, expected_items in (("day", 2), ("team", None), ("agent", 2), ("model", None)):
                status, body = await self._get(
                    session, f"group_by={group_by}&from=2026-12-01&to=2026-12-02"
                )
                assert status == 200, (group_by, body)
                assert body["success"] is True
                assert body["group_by"] == group_by
                assert body["total"]["total_tokens"] == expected_total_tokens, group_by
                assert body["total"]["count"] == 3, group_by
                for field in ("prompt_tokens", "completion_tokens", "total_tokens", "count"):
                    summed = sum(item[field] for item in body["items"])
                    assert summed == body["total"][field], f"{group_by} 维度 {field} 不守恒：{body}"
                if expected_items is not None:
                    assert len(body["items"]) == expected_items, group_by
                totals.append(body["total"]["total_tokens"])
                if group_by == "day":
                    assert [item["key"] for item in body["items"]] == ["2026-12-01", "2026-12-02"]
                if group_by == "agent":
                    labels = {item["key"]: item["label"] for item in body["items"]}
                    assert labels[agent_a] == name_a, labels
                    assert labels[agent_b] == name_b, labels
        assert len(set(totals)) == 1, f"四个维度给出的总计不一致：{totals}"

    async def test_model_dimension_prefers_usage_model_then_falls_back(self):
        """#480：`usage.model` 优先；历史行回落 `agents.model`，两类行分别计数。"""
        agent_a, _team_a, _name = self._agent_rows()[0]
        agent_b = self._agent_rows()[1][0]
        with sqlite3.connect(self._get_test_db_path()) as conn:
            agent_model = conn.execute("SELECT model FROM agents WHERE id = ?", (agent_b,)).fetchone()[0]

        self._seed_history(agent_a, 9101, "2026-11-20 09:00:00", _usage(1, 1, 2, model="precise@svc"))
        self._seed_history(agent_b, 9102, "2026-11-20 10:00:00", _usage(3, 3, 6))  # 无 model ⇒ 回落

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=model&from=2026-11-20&to=2026-11-20")
        assert status == 200, body
        by_key = {item["key"]: item for item in body["items"]}
        assert "precise@svc" in by_key, by_key
        assert by_key["precise@svc"]["legacy_count"] == 0, by_key["precise@svc"]
        fallback_key = agent_model or ""
        assert fallback_key in by_key, by_key
        assert by_key[fallback_key]["legacy_count"] == 1, by_key[fallback_key]
        assert by_key[fallback_key]["label"] == (agent_model or "未设置")
        # 回落的行数在总计里也要能看到（前端据此提示「部分数据是按当前模型归属」）
        assert body["total"]["legacy_count"] == 1, body["total"]

    async def test_dirty_rows_do_not_fail_and_are_counted_as_skipped(self):
        """NULL / 坏 JSON / 无 token 字段的历史行：200 + 明确跳过计数，不 500、不静默吞。"""
        agent_id = self._agent_rows()[0][0]
        self._seed_history(agent_id, 9201, "2026-11-25 08:00:00", None)               # NULL
        self._seed_history(agent_id, 9202, "2026-11-25 08:00:01", "broken{")          # 坏 JSON
        self._seed_history(agent_id, 9203, "2026-11-25 08:00:02", '{"compact_stage": "none"}')  # 无 token
        self._seed_history(agent_id, 9204, "2026-11-25 08:00:03", _usage(5, 5, 10))   # 正常行

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=day&from=2026-11-25&to=2026-11-25")
        assert status == 200, body
        assert body["total"]["count"] == 1 and body["total"]["total_tokens"] == 10, body
        assert body["skipped"] == {
            "rows": 3, "null_usage": 1, "invalid_usage": 1, "no_token_fields": 1,
        }, body
        # 三类跳过 + 计入 = 扫到的总行数（可对账，不是「大约」）
        assert body["rows_scanned"] == body["total"]["count"] + body["skipped"]["rows"]

    async def test_date_range_includes_both_endpoints(self):
        """`from` / `to` 含端点：起点当天 00:00 与终点当天 23:59:59.999999 都要算进来。"""
        agent_id = self._agent_rows()[0][0]
        self._seed_history(agent_id, 9301, "2026-11-10 00:00:00.000000", _usage(1, 0, 1))
        self._seed_history(agent_id, 9302, "2026-11-12 23:59:59.999999", _usage(2, 0, 2))
        # 区间外各一侧：前一天 23:59:59 与后一天 00:00:00
        self._seed_history(agent_id, 9303, "2026-11-09 23:59:59.999999", _usage(4, 0, 4))
        self._seed_history(agent_id, 9304, "2026-11-13 00:00:00.000000", _usage(8, 0, 8))

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=day&from=2026-11-10&to=2026-11-12")
        assert status == 200, body
        assert body["total"]["total_tokens"] == 3, body
        assert [item["key"] for item in body["items"]] == ["2026-11-10", "2026-11-12"]

    async def test_filters_narrow_by_team_and_agent(self):
        """`team_id` / `agent_id` 下钻：过滤后总计只含该范围的行。"""
        agent_a, team_a, _ = self._agent_rows()[0]
        agent_b, team_b, _ = self._agent_rows()[1]
        self._seed_history(agent_a, 9401, "2026-11-28 10:00:00", _usage(10, 0, 10))
        self._seed_history(agent_b, 9402, "2026-11-28 11:00:00", _usage(20, 0, 20))

        async with aiohttp.ClientSession() as session:
            status, all_body = await self._get(session, "group_by=agent&from=2026-11-28&to=2026-11-28")
            assert status == 200
            status, agent_body = await self._get(
                session, f"group_by=agent&from=2026-11-28&to=2026-11-28&agent_id={agent_b}"
            )
            assert status == 200, agent_body
            assert agent_body["total"]["total_tokens"] == 20, agent_body
            assert agent_body["filters"] == {"team_id": None, "agent_id": agent_b}, agent_body

            if team_a != team_b:  # 预设团队里两个 agent 通常同队；同队时跳过团队过滤断言
                status, team_body = await self._get(
                    session, f"group_by=team&from=2026-11-28&to=2026-11-28&team_id={team_a}"
                )
                assert status == 200, team_body
                assert team_body["total"]["total_tokens"] == 10, team_body
        assert all_body["total"]["total_tokens"] == 30, all_body

    async def test_default_window_is_last_30_days(self):
        """不给 `from`/`to` 时默认最近 30 天：40 天前的行不进来，今天的不落。"""
        from datetime import date, timedelta

        agent_id = self._agent_rows()[0][0]
        today = date.today()
        old_day = (today - timedelta(days=40)).isoformat()
        self._seed_history(agent_id, 9501, f"{old_day} 10:00:00", _usage(1000, 0, 1000))

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=day")
        assert status == 200, body
        assert body["from"] == (today - timedelta(days=29)).isoformat(), body
        assert body["to"] == today.isoformat(), body
        assert old_day not in {item["key"] for item in body["items"]}, body

    async def test_special_agent_filter_is_allowed(self):
        """`agent_id` 允许负数：SYSTEM(-2) / OPERATOR(-1) 是真实 agent，也能下钻统计。"""
        self._seed_history(-2, 9701, "2026-11-26 10:00:00", _usage(7, 0, 7))

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(
                session, "group_by=agent&from=2026-11-26&to=2026-11-26&agent_id=-2"
            )
        assert status == 200, body
        assert body["total"]["total_tokens"] == 7, body
        assert body["filters"]["agent_id"] == -2, body

    async def test_invalid_params_return_400_with_error_code(self):
        """参数层错误必须 400 + 明确 error_code，不能 500（前端据此区分「写错了」与「后端挂了」）。"""
        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=room")
            assert status == 400 and body["error_code"] == "invalid_group_by", body

            status, body = await self._get(session, "from=2026-13-01")
            assert status == 400 and body["error_code"] == "invalid_date_range", body

            status, body = await self._get(session, "from=2026-12-05&to=2026-12-01")
            assert status == 400 and body["error_code"] == "invalid_date_range", body

            status, body = await self._get(session, "agent_id=abc")
            assert status == 400 and body["error_code"] == "invalid_agent_id", body

    async def test_endpoint_is_read_only(self):
        """只读：调用前后 agent_histories 行数与内容哈希不变（不许顺手清洗脏数据）。"""
        agent_id = self._agent_rows()[0][0]
        self._seed_history(agent_id, 9601, "2026-11-27 10:00:00", "broken{")

        def snapshot() -> tuple[int, str]:
            with sqlite3.connect(self._get_test_db_path()) as conn:
                return (
                    conn.execute("SELECT COUNT(*) FROM agent_histories").fetchone()[0],
                    conn.execute("SELECT group_concat(COALESCE(usage, '<null>'), '|') FROM agent_histories").fetchone()[0],
                )

        before = snapshot()
        before_activities = self._activity_count()
        async with aiohttp.ClientSession() as session:
            status, _body = await self._get(session, "group_by=day&from=2026-11-27&to=2026-11-27")
        assert status == 200
        assert snapshot() == before, "统计接口不得修改任何行（只读）"
        # 活动表也要按「前后差」判（后端启动本身会写若干活动行，拿 0 当基线会误报）
        assert self._activity_count() == before_activities, "只读接口不应新增活动行"

    def _activity_count(self) -> int:
        with sqlite3.connect(self._get_test_db_path()) as conn:
            return conn.execute("SELECT COUNT(*) FROM agent_activities").fetchone()[0]

    async def test_deleted_agent_row_keeps_its_precise_model(self):
        """已删除 agent 的行，`usage.model` 仍按精确值归属（#483，走真 SQL 路径）。

        反面即 #480：`if meta is None:` 分支把 model 写死空串 ⇒ 这行落「未设置」桶，
        而 `legacy_count=0` 又声明它精确。两个信号打架，总量却照样守恒 —— 只有钉具体桶能抓到。
        """
        gone_agent = 99999  # 故意指向 agents 表里没有的成员（= 已删除）
        self._seed_history(gone_agent, 9805, "2026-11-18 09:00:00", _usage(2, 1, 3, model="gone@svc"))
        self._seed_history(gone_agent, 9806, "2026-11-18 10:00:00", _usage(5, 0, 5))  # 无 model

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=model&from=2026-11-18&to=2026-11-18")
            assert status == 200, body
            status, team_body = await self._get(session, "group_by=team&from=2026-11-18&to=2026-11-18")
            assert status == 200, team_body

        by_key = {item["key"]: item for item in body["items"]}
        assert set(by_key) == {"gone@svc", ""}, by_key
        assert by_key["gone@svc"]["count"] == 1
        assert by_key["gone@svc"]["total_tokens"] == 3
        assert by_key["gone@svc"]["legacy_count"] == 0, by_key["gone@svc"]
        assert by_key["gone@svc"]["label"] == "gone@svc"
        assert by_key[""]["count"] == 1
        assert by_key[""]["total_tokens"] == 5
        assert by_key[""]["legacy_count"] == 1
        assert by_key[""]["label"] == "未设置"
        # 团队维度不受这条修复影响：两行仍归「未知团队」，总数一致
        assert [item["key"] for item in team_body["items"]] == [None], team_body
        assert team_body["items"][0]["label"] == "未知团队（成员已删除）"
        assert team_body["total"]["total_tokens"] == body["total"]["total_tokens"] == 8

    async def test_only_to_anchors_window_at_to(self):
        """只给 `to`：窗口以 `to` 为右端往前推 30 天（#483；旧实现 `to` 早于 today−29 会 400）。

        断言同时覆盖「响应里回显的 from/to」与「真的按这个窗口扫了行」——只验 200 挡不住
        「窗口推导对了、但扫描用了别的区间」这种错。
        """
        agent_id = self._agent_rows()[0][0]
        self._seed_history(agent_id, 9801, "2026-01-07 00:00:00.000000", _usage(1, 0, 1))   # 窗口首日 00:00
        self._seed_history(agent_id, 9802, "2026-02-05 23:59:59.999999", _usage(2, 0, 2))   # 窗口末日亚秒
        self._seed_history(agent_id, 9803, "2026-01-06 23:59:59.999999", _usage(4, 0, 4))   # 窗口外（前一天）

        async with aiohttp.ClientSession() as session:
            status, body = await self._get(session, "group_by=day&to=2026-02-05")
        assert status == 200, body
        assert (body["from"], body["to"]) == ("2026-01-07", "2026-02-05"), body
        assert body["total"]["total_tokens"] == 1 + 2, body
        assert [item["key"] for item in body["items"]] == ["2026-01-07", "2026-02-05"]
