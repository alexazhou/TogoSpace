"""Token 用量统计接口（#480）。

只读、无副作用：一个 GET，读 `agent_histories.usage` 聚合后返回，不写库、不改配置、
不触发任何热重载。前端 #481 依赖本接口的返回形态，参数与字段变更需先对齐。
"""

import logging
import time

from controller.baseController import BaseHandler
from service import tokenUsageService

logger = logging.getLogger(__name__)


class TokenUsageStatsHandler(BaseHandler):
    """GET /stats/token-usage.json

    参数：
      - `from` / `to`：`YYYY-MM-DD`，本地日期、**含端点**；缺省为最近 30 天（含今天）。
      - `group_by`：`day` | `team` | `agent` | `model`，缺省 `day`。
      - `team_id` / `agent_id`：可选下钻过滤（同时给则取交集）。

    返回（`success=true` 时）：
      `{success, group_by, from, to, filters, total{...}, items[{key,label,...}], skipped{...}, elapsed_ms}`
    """

    async def get(self) -> None:
        group_by = (self.get_query_argument("group_by", "day") or "day").strip().lower()
        if group_by not in tokenUsageService.GROUP_BY_VALUES:
            self.return_with_error(
                "invalid_group_by",
                f"group_by 只支持 {' / '.join(tokenUsageService.GROUP_BY_VALUES)}，收到：{group_by}",
            )
            return

        team_id, agent_id = self._parse_optional_int("team_id"), self._parse_optional_int("agent_id")
        if team_id is False or agent_id is False:  # 解析失败（已写好 400 响应）
            return

        started = time.perf_counter()
        try:
            payload = await tokenUsageService.query_token_usage(
                group_by=group_by,
                date_from=self.get_query_argument("from", None),
                date_to=self.get_query_argument("to", None),
                team_id=team_id,
                agent_id=agent_id,
            )
        except ValueError as exc:
            # 参数层错误（日期格式 / 区间反向）走 400，绝不 500：
            # 这类错误是调用方写法问题，500 会让前端把它当后端故障。
            self.return_with_error("invalid_date_range", str(exc))
            return

        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        if elapsed_ms >= 1000:
            logger.warning(
                "token usage stats slow: %s ms (group_by=%s, %s..%s, rows=%s)",
                elapsed_ms, group_by, payload["from"], payload["to"], payload.get("rows_scanned"),
            )
        self.return_json({
            "success": True,
            **payload,
            "elapsed_ms": elapsed_ms,
        })

    def _parse_optional_int(self, name: str) -> int | None | bool:
        """解析可选整数参数：缺省 → None；非法 → 写好 400 响应并返回 False（调用方据此 return）。"""
        raw = self.get_query_argument(name, None)
        if raw is None or not str(raw).strip():
            return None
        try:
            value = int(str(raw).strip())
        except ValueError:
            self.return_with_error(
                f"invalid_{name}",
                f"{name} 需为整数，收到：{raw}",
            )
            return False
        # 负数**合法**：`SpecialAgent.SYSTEM = -2` / `OPERATOR = -1` 是真实存在的 agent，
        # `agents.team_id` 里也有 `-1`（系统/操作者所在团队）。这里只挡「不是整数」。
        return value
