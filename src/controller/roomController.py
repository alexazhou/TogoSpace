# 标准库
import asyncio
import time
from collections import Counter
from typing import List

# 第三方包
from pydantic import BaseModel, Field

# 内部包
from controller.baseController import BaseHandler
from dal.db import (
    gtTeamManager, gtRoomManager, gtRoomMessageManager, gtAgentManager, gtScheduleJobManager,
)
from model.dbModel.gtRoom import GtRoom
from service import roomService, teamService, agentService, resourceService
from service.roomService import ChatRoom
from constants import SpecialAgent, RoomState, RoomType, OPERATOR_READ_INDEX_KEY
from util import assertUtil


# Room Config Request Models
class CreateRoomRequest(BaseModel):
    name: str
    type: RoomType = RoomType.GROUP
    initial_topic: str | None = None
    max_rounds: int | None = None
    agent_ids: List[int] = Field(default_factory=list)


class UpdateRoomRequest(BaseModel):
    name: str | None = None
    type: str | None = None
    initial_topic: str | None = None
    max_rounds: int | None = None


class UpdateAgentsRequest(BaseModel):
    agent_ids: List[int] = Field(default_factory=list)


class PinRoomRequest(BaseModel):
    """置顶 / 取消置顶（#465）。`pinned=True` 置顶，`False` 取消。"""

    pinned: bool


class MoveRoomPinRequest(BaseModel):
    """调整置顶段内顺序（#472）：`to_index` 是**置顶段内**的 0-based 目标位置。"""

    to_index: int


class SendMessageRequest(BaseModel):
    content: str | None = None
    insert_immediately: bool = False
    #: 图片附件引用（#526）：提交**已上传**的团队资源 ID，服务端校验后落成消息的
    #: `attachments`。与 `content` 至少其一非空即可发送（纯图片消息允许空正文）。
    resource_ids: List[int] = Field(default_factory=list)


class RoomLastMessagesRequest(BaseModel):
    room_ids: List[int] = Field(default_factory=list)


class RoomReadRequest(BaseModel):
    """标记房间已读（#516）。

    `read_seq` = 前端已经看到的最大消息 seq；缺省（None）表示「按服务端当前最新消息推进」，
    用于「刚进入房间、本地还没有消息列表」的场景。服务端一律转成「下一条待读的 seq」存储，
    且**只增不减**。
    """

    read_seq: int | None = None


class RoomApiResponse(BaseModel):
    model_config = {"extra": "ignore"}

    gt_room: dict
    state: str
    need_scheduling: bool
    current_turn_agent_id: int | None = None
    agents: List[int] = Field(default_factory=list)
    agent_read_index: dict[str, int] = Field(default_factory=dict)
    # #516：Operator 的读游标（下一条待读的 seq）与据此算出的未读数。
    # None / 0 表示「尚无游标」（房间从未被 Operator 打开过），此时不算未读 ——
    # 与改动前「刷新后未读归零」的表现一致，不会把全部历史一次性点亮。
    operator_read_index: int | None = None
    operator_unread: int = 0

    @classmethod
    def from_gt_room(cls, gt_room: GtRoom, runtime_room: ChatRoom | None = None) -> "RoomApiResponse":
        """构建 Room API 响应。
        若传入 runtime_room，则优先使用其运行时状态；
        否则以 IDLE 状态作为默认值（如 team 已禁用）。
        """
        if runtime_room is not None:
            return cls.model_validate(runtime_room.to_dict())
        return cls(
            gt_room=gt_room.to_json(),
            state=RoomState.IDLE.name,
            need_scheduling=False,
            current_turn_agent_id=None,
            agents=list(gt_room.agent_ids or []),
            # 无运行时房间时回退到持久化值：前端刷新页面后仍能正确判定「哪些消息已读」，
            # 否则所有人都会看到未读态，直到 Agent 再次广播。
            agent_read_index=dict(gt_room.agent_read_index or {}),
        )


async def _assert_agent_ids_in_team(team_id: int, agent_ids: List[int]) -> None:
    if len(agent_ids) == 0:
        return

    system_ids = [
        agent_id for agent_id in agent_ids
        if SpecialAgent.value_of(agent_id) == SpecialAgent.SYSTEM
    ]
    assertUtil.assertEqual(
        len(system_ids),
        0,
        error_message=f"system agent is not allowed in room agents: {system_ids}",
        error_code="system_agent_not_allowed",
    )

    duplicate_ids = sorted([agent_id for agent_id, count in Counter(agent_ids).items() if count > 1])
    assertUtil.assertEqual(
        len(duplicate_ids),
        0,
        error_message=f"agent_ids duplicated: {duplicate_ids}",
        error_code="duplicate_agent_ids",
    )

    normal_agent_ids = [agent_id for agent_id in agent_ids if SpecialAgent.value_of(agent_id) is None]
    gt_agents = await gtAgentManager.get_agents_by_ids(normal_agent_ids)
    id_to_agent = {agent.id: agent for agent in gt_agents}

    missing_ids = [
        agent_id for agent_id in normal_agent_ids
        if agent_id not in id_to_agent
    ]
    assertUtil.assertEqual(
        len(missing_ids),
        0,
        error_message=f"agents not found: {missing_ids}",
        error_code="agent_not_found",
    )

    out_of_team_ids = [agent_id for agent_id in normal_agent_ids if id_to_agent[agent_id].team_id != team_id]
    assertUtil.assertEqual(
        len(out_of_team_ids),
        0,
        error_message=f"agents not in team '{team_id}': {out_of_team_ids}",
        error_code="agent_not_in_team",
    )


async def _get_team_room_or_404(team_id: int, room_id: int) -> GtRoom:
    room = await GtRoom.aio_get_or_none(
        (GtRoom.id == room_id) & (GtRoom.team_id == team_id)
    )
    assertUtil.assertNotNull(room, error_message=f"Room ID '{room_id}' not found", error_code="room_not_found")
    return room


# ── wait_idle（#491）：测试专用同步点的参数与探测 ────────────────────
_WAIT_IDLE_DEFAULT_TIMEOUT_MS = 15_000
_WAIT_IDLE_MAX_TIMEOUT_MS = 30_000
_WAIT_IDLE_POLL_INTERVAL_S = 0.05


def _parse_wait_idle_timeout_ms(raw: str | None) -> int:
    """解析并夹紧 `timeout_ms`：缺省取默认值，负值归 0，超过上限夹到上限。"""
    if not raw:
        return _WAIT_IDLE_DEFAULT_TIMEOUT_MS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        assertUtil.assertTrue(False, name="timeout_ms", error_message=f"timeout_ms '{raw}' 不是整数",
                              error_code="invalid_timeout_ms")
        return _WAIT_IDLE_DEFAULT_TIMEOUT_MS
    return max(0, min(value, _WAIT_IDLE_MAX_TIMEOUT_MS))


def _parse_wait_idle_min_messages(raw: str | None) -> int:
    """解析 `min_messages`：缺省 0，负数按 0 处理。"""
    if not raw:
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        assertUtil.assertTrue(False, name="min_messages", error_message=f"min_messages '{raw}' 不是整数",
                              error_code="invalid_min_messages")
        return 0
    return max(0, value)


def _read_runtime_room_state(runtime_room: ChatRoom) -> tuple[str, int | None]:
    """读取一次房间运行时快照（纯内存、无 await）：状态与当前发言人。

    **刻意不读消息条数**：内存里的 `runtime_room.messages` 是滑窗
    （`messageStore.WINDOW_SIZE = 100`，「更早的只在 DB」），与「房间真实消息总数」
    不是同一个量。`wait_idle` 的 `message_count` / `min_messages` 一律走 DB `COUNT(*)`
    （#499），两个分支（房间未装载 / 已装载）用同一个量具。
    """
    return runtime_room.state.name, runtime_room.current_turn_agent_id


async def _probe_room_idle(room_id: int, min_messages: int) -> dict:
    """探测一次「房间是否已停止调度」。

    **未初始化 ⇒ 先当「没等到」继续等，不当空闲**。识别条件三条任一成立即未初始化：
    运行时房间不存在、`state == INIT`、`message_count == 0`。
    第三条是关键：房间激活完成时必然会写入那条系统开场消息，所以「IDLE 且 0 条消息」
    只出现在激活流程中间（`enter_idle_from_init()` 之后、首条消息落库之前）。
    把它判成空闲的话，调用方会在「首轮 agent 回复马上开始」的瞬间拿到 idle，
    正是 #446 那条 flaky 的同一赛跑。

    **`message_count` 的语义 = 房间真实消息总数**（DB `COUNT(*)`，
    `gtRoomMessageManager.count_room_messages`），不是内存窗口条数；`min_messages`
    比的是同一个量。曾经的实现读内存窗口（恒 ≤100），于是
    「房间明明已有 150 条、`min_messages=150`」会静默恒超时（#499）。

    同一时刻取值：`state` / `current_turn_agent_id` 来自同一个运行时对象的内存快照，
    唯一的 await 是查库（条数 + job），因此查库后再复核一次内存快照——两次不一致说明
    期间状态又变了，本轮一律判「未就绪」。
    条数没有做「查前后各一次」：它是单调递增的计数器，且 idle 另要求状态稳定 +
    没有未完成 job；若正好在查数之后落了新消息，房间会被唤醒（状态变化 / 产生 job），
    下一轮探测即抓到，不会假 idle。
    """
    runtime_room = roomService.get_room(room_id)
    if runtime_room is None:
        message_count = await gtRoomMessageManager.count_room_messages(room_id)
        has_unfinished_job = await gtScheduleJobManager.has_unfinished_room_job(room_id)
        return {
            "idle": False,
            "initialized": False,
            "state": RoomState.INIT.name,
            "current_turn_agent_id": None,
            "message_count": message_count,
            "has_unfinished_job": has_unfinished_job,
        }

    state, current_turn = _read_runtime_room_state(runtime_room)
    message_count = await gtRoomMessageManager.count_room_messages(room_id)
    has_unfinished_job = await gtScheduleJobManager.has_unfinished_room_job(room_id)
    state_after, current_turn_after = _read_runtime_room_state(runtime_room)

    stable = (state, current_turn) == (state_after, current_turn_after)
    initialized = state_after != RoomState.INIT.name and message_count > 0
    idle = (
        initialized
        and stable
        and state_after == RoomState.IDLE.name
        and current_turn_after is None
        and not has_unfinished_job
        and message_count >= min_messages
    )
    return {
        "idle": idle,
        "initialized": initialized,
        "state": state_after,
        "current_turn_agent_id": current_turn_after,
        "message_count": message_count,
        "has_unfinished_job": has_unfinished_job,
    }


# ── Operator 读游标（#516）────────────────────────────────────────────
#
# 存储位置：`rooms.agent_read_index`（JSON）里的 `"-1"` 键，值 = 「下一条待读的 seq」。
# 与 Agent 游标同字段同语义，因此不需要新列/数据迁移，正数键（Agent）与 `-1`（Operator）
# 天然不冲突。
#
# 为什么不做成「逐条已读」：进入房间即视为读到最新，与前端的既有语义一致。

def _resolve_operator_read_index(gt_room: GtRoom, runtime_room: ChatRoom | None) -> int | None:
    """取 Operator 读游标：运行时内存优先，其次持久化值；都没有则 None。"""
    if runtime_room is not None and runtime_room.operator_read_index is not None:
        return runtime_room.operator_read_index
    persisted = (gt_room.agent_read_index or {}).get(OPERATOR_READ_INDEX_KEY)
    if isinstance(persisted, int) and persisted >= 0:
        return persisted
    return None


async def _resolve_operator_unread(
    gt_room: GtRoom, runtime_room: ChatRoom | None,
) -> int:
    """Operator 的未读条数 = 房间内 `seq >= 游标` 的消息数。

    无游标的房间（从未被打开过）一律返回 0：升级后首次刷新不会凭空出现未读，
    之后只要进过一次房间就会有游标。
    """
    read_index = _resolve_operator_read_index(gt_room, runtime_room)
    if read_index is None:
        return 0
    return await gtRoomMessageManager.count_room_messages_since(gt_room.id, read_index)


def _build_room_api_response(gt_room: GtRoom, unread_by_room: dict[int, int]) -> dict:
    """房间列表/详情响应：在既有 RoomApiResponse 上补 Operator 游标与未读数。"""
    runtime_room = roomService.get_room(gt_room.id)
    response = RoomApiResponse.from_gt_room(gt_room, runtime_room)
    response.operator_read_index = _resolve_operator_read_index(gt_room, runtime_room)
    response.operator_unread = unread_by_room.get(gt_room.id, 0)
    return response.model_dump()


async def _collect_operator_unread(rooms: List[GtRoom]) -> dict[int, int]:
    """批量算 Operator 未读：每房间阈值不同，用一条带 OR 条件的 GROUP BY 查询完成。"""
    read_index_by_room: dict[int, int] = {}
    for gt_room in rooms:
        read_index = _resolve_operator_read_index(gt_room, roomService.get_room(gt_room.id))
        if read_index is not None:
            read_index_by_room[gt_room.id] = read_index
    return await gtRoomMessageManager.count_room_messages_since_by_room_ids(read_index_by_room)


def _apply_operator_read_index_to_db(
    gt_room: GtRoom, persisted_index: dict[str, int] | None, next_seq: int,
) -> tuple[dict[str, int], int]:
    """把 Operator 游标合并进持久化字典（只增不减），返回（新字典, 新游标）。"""
    index = dict(persisted_index or {})
    current = index.get(OPERATOR_READ_INDEX_KEY)
    current_value = int(current) if isinstance(current, int) else None
    new_value = next_seq if current_value is None else max(current_value, next_seq)
    index[OPERATOR_READ_INDEX_KEY] = new_value
    return index, new_value


async def _resolve_operator_read_target(room_id: int, read_seq: int | None) -> int:
    """把请求里的「已读到的 seq」换算成「下一条待读的 seq」。

    `read_seq` 缺省 = 前端本地还没有该房间的消息，按服务端当前最新消息推进
    （房间没有消息时就是 0）。
    """
    if read_seq is None:
        last_seq = await gtRoomMessageManager.get_last_message_seq(room_id)
        return 0 if last_seq is None else last_seq + 1
    return max(0, int(read_seq) + 1)


async def _persist_operator_read_index(gt_room: GtRoom, next_seq: int) -> int:
    """把 Operator 读游标推进到 `next_seq` 并落库，返回落库后的游标值（只增不减）。"""
    room_id = gt_room.id
    runtime_room = roomService.get_room(room_id)
    # 内存态已与 DB 对齐、且不在 INIT 冻结态时，以内存为权威整体落库：
    # 只改「Operator 这一个键」需要读-改-写 DB，会和 Agent 读推进的 `persist_state`
    # 抢同一列；内存整体写回没有这个问题（内存里的 Agent 游标本就是最新的）。
    if (
        runtime_room is not None
        and runtime_room.runtime_state_ready
        and runtime_room.state != RoomState.INIT
    ):
        if runtime_room.mark_operator_read(next_seq):
            await runtime_room.persist_state()
        runtime_room.gt_room.agent_read_index = runtime_room.export_agent_read_index_str()
        return runtime_room.operator_read_index or 0

    if runtime_room is not None:
        runtime_room.mark_operator_read(next_seq)

    persisted_index, speaker_index = await gtRoomManager.get_room_state(room_id)
    merged, new_value = _apply_operator_read_index_to_db(gt_room, persisted_index, next_seq)
    await gtRoomManager.update_room_state(room_id, merged, speaker_index)
    gt_room.agent_read_index = merged
    return new_value


class RoomReadHandler(BaseHandler):
    """POST /rooms/{room_id}/read.json — 持久化 Operator 的读游标（#516）。

    调用时机由前端决定：进入房间、以及「房间正在前台时收到新消息」。前端带上它看到的
    最大 seq（`read_seq`），服务端只推进不后退 —— 这样「切房间后才到达的请求」既不会把
    旧未读点亮，也不会吞掉切走之后新消息的未读。
    """

    async def post(self, room_id_str: str) -> None:
        room_id = int(room_id_str)
        request = self.parse_request(RoomReadRequest)
        gt_room = await GtRoom.aio_get_or_none(GtRoom.id == room_id)
        assertUtil.assertNotNull(
            gt_room,
            error_message=f"room_id '{room_id}' not found",
            error_code="room_not_found",
        )
        assert gt_room is not None

        next_seq = await _resolve_operator_read_target(room_id, request.read_seq)
        operator_read_index = await _persist_operator_read_index(gt_room, next_seq)

        runtime_room = roomService.get_room(room_id)
        if runtime_room is not None:
            # 让其它端（手机 / 另一浏览器）实时看到未读清零，而不是等下一次全量刷新。
            runtime_room.publish_read_status()

        operator_unread = await gtRoomMessageManager.count_room_messages_since(
            room_id, operator_read_index,
        )
        self.return_json({
            "room_id": room_id,
            "operator_read_index": operator_read_index,
            "operator_unread": operator_unread,
        })


class RoomListHandler(BaseHandler):
    async def get(self) -> None:
        team_id_raw = self.get_query_argument("team_id", None)

        gt_rooms: List[GtRoom] = []
        if team_id_raw:
            team_id = int(team_id_raw)
            assertUtil.assertNotNull(
                await gtTeamManager.get_team_by_id(team_id),
                error_message=f"Team ID '{team_id_raw}' not found",
                error_code="team_not_found",
            )
            gt_rooms = list(await gtRoomManager.get_rooms_by_team(team_id))
        else:
            all_teams = await gtTeamManager.get_all_teams()
            for team in all_teams:
                gt_rooms.extend(await gtRoomManager.get_rooms_by_team(team.id))

        unread_by_room = await _collect_operator_unread(gt_rooms)
        data = [_build_room_api_response(gt_room, unread_by_room) for gt_room in gt_rooms]
        self.return_json({"rooms": data})


class RoomLastMessagesHandler(BaseHandler):
    """POST /rooms/last_messages.json - 按 room_ids 批量获取每个房间最后一条消息"""

    async def post(self) -> None:
        request = self.parse_request(RoomLastMessagesRequest)
        room_ids = [room_id for room_id in request.room_ids if room_id > 0]
        if not room_ids:
            self.return_json({"messages": []})
            return

        last_messages = await gtRoomMessageManager.get_last_messages_by_room_ids(room_ids)
        self.return_json({"messages": last_messages})


class RoomMessagesHandler(BaseHandler):
    """GET /rooms/{id}/messages/list.json; POST /rooms/{id}/messages/send.json"""

    async def get(self, room_id_str: str) -> None:
        room_id = int(room_id_str)
        limit_raw = self.get_query_argument("limit", None)
        before_id_raw = self.get_query_argument("before_id", None)
        gt_room = await GtRoom.aio_get_or_none(GtRoom.id == room_id)
        assertUtil.assertNotNull(gt_room, error_message=f"room_id '{room_id}' not found", error_code="room_not_found")
        gt_team = await gtTeamManager.get_team_by_id(gt_room.team_id)
        team_name = gt_team.name if gt_team else ""

        limit = None
        if limit_raw is not None:
            limit = max(1, min(int(limit_raw), 100))

        before_id = int(before_id_raw) if before_id_raw is not None else None

        gt_messages, has_more = await roomService.get_room_messages_from_db(
            room_id,
            before_id=before_id,
            limit=limit,
        )
        self.return_json({
            "room_id": gt_room.id,
            "room_name": gt_room.name,
            "team_name": team_name,
            "messages": gt_messages,
            "pagination": {
                "has_more": has_more,
                "before_id": before_id,
                "limit": limit,
            },
        })

    async def post(self, room_id_str: str) -> None:
        # 通过数据库 ID 获取内存中的 ChatRoom
        request = self.parse_request(SendMessageRequest)
        room_id = int(room_id_str)
        gt_room = await GtRoom.aio_get_or_none(GtRoom.id == room_id)
        assertUtil.assertNotNull(gt_room, error_message=f"room_id '{room_id}' not found", error_code="room_not_found")
        gt_team = await gtTeamManager.get_team_by_id(gt_room.team_id)
        assertUtil.assertTrue(gt_team is not None and gt_team.enabled, error_message="team is not active", error_code="team_not_active")
        room = roomService.get_room(room_id)
        assertUtil.assertNotNull(room, error_message=f"room_id '{room_id}' not found", error_code="room_not_found")
        assertUtil.assertTrue(
            room.state != RoomState.INIT,
            error_message="room is in init state, not activated by runtime services",
            error_code="room_not_ready",
        )
        content = request.content or ""
        resource_ids = list(request.resource_ids or [])
        assertUtil.assertTrue(
            bool(content.strip()) or bool(resource_ids),
            error_message="content 与 resource_ids 不能同时为空",
            error_code="invalid_request",
        )

        if request.insert_immediately:
            assertUtil.assertTrue(
                room.room_type == RoomType.PRIVATE,
                error_message="insert_immediately is only supported in PRIVATE rooms",
                error_code="room_immediate_insert_not_supported",
            )
            ai_agents = [
                a for a in agentService.get_room_agents(room_id)
                if a.gt_agent.id != room.OPERATOR_MEMBER_ID
            ]
            assertUtil.assertTrue(
                len(ai_agents) > 0 and ai_agents[0].host_managed_turn_loop,
                error_message="insert_immediately is not supported for this agent's driver",
                error_code="immediate_insert_driver_not_supported",
            )

        # 附件校验必须在落库之前：消息一旦写入就带上了附件，回滚成本远高于先校验。
        attachments = await resourceService.build_chat_attachments(gt_room.team_id, resource_ids)
        await room.add_message(room.OPERATOR_MEMBER_ID, content,
                              insert_immediately=request.insert_immediately,
                              attachments=attachments)
        self.return_success()


class EscalateMessageToImmediateHandler(BaseHandler):
    """POST /rooms/{room_id}/messages/{msg_id}/escalate_to_immediate.json"""

    async def post(self, room_id_str: str, msg_id_str: str) -> None:
        room_id = int(room_id_str)
        db_id = int(msg_id_str)
        room = roomService.get_room(room_id)
        assertUtil.assertNotNull(room, error_message=f"room_id '{room_id}' not found", error_code="room_not_found")
        assertUtil.assertTrue(
            room.room_type == RoomType.PRIVATE,
            error_message="escalate_to_immediate is only supported in PRIVATE rooms",
            error_code="room_immediate_insert_not_supported",
        )
        await room.escalate_message_to_immediate(db_id)
        self.return_success()


# Team Room Management Handlers
class TeamRoomsHandler(BaseHandler):
    """GET /teams/{team_id}/rooms/list.json - 获取 Team 下的所有 Room"""

    async def get(self, team_id_str: str) -> None:
        team_id = int(team_id_str)
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id}' not found",
            error_code="team_not_found",
        )

        rooms = await gtRoomManager.get_rooms_by_team(team_id)
        self.return_json({"rooms": rooms})


class TeamRoomCreateHandler(BaseHandler):
    """POST /teams/{team_id}/rooms/create.json - 在 Team 下创建 Room"""

    async def post(self, team_id_str: str) -> None:
        request = self.parse_request(CreateRoomRequest)
        team_id = int(team_id_str)

        # 校验成员：system Agent / 存在性 / 跨团队 / 重复。
        await _assert_agent_ids_in_team(team_id, list(request.agent_ids))

        await roomService.create_room(
            team_id=team_id,
            name=request.name,
            agent_ids=list(request.agent_ids),
            initial_topic=request.initial_topic or "",
            max_rounds=request.max_rounds,
        )

        self.return_json({"status": "created", "room_name": request.name})


class TeamRoomDetailHandler(BaseHandler):
    """GET /teams/{team_id}/rooms/{room_id}.json - 获取指定 Room 详情"""

    async def get(self, team_id_str: str, room_id_str: str) -> None:
        team_id = int(team_id_str)
        room_id = int(room_id_str)
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id}' not found",
            error_code="team_not_found",
        )
        room = await _get_team_room_or_404(team_id, room_id)

        data = {
            "id": room.id,
            "name": room.name,
            "i18n": room.i18n or {},
            "type": room.type.name,
            "initial_topic": room.initial_topic,
            "max_rounds": room.max_rounds,
            "agent_ids": room.agent_ids or [],
        }
        self.return_json(data)


class TeamRoomWaitIdleHandler(BaseHandler):
    """GET /teams/{team_id}/rooms/{room_id}/wait_idle.json — 阻塞到房间停止调度。

    **测试专用同步点，不是产品能力**（响应固定带 `test_only: true`）。
    存在理由：agent 回复是后台异步产生的，「消息列表」在任意时刻都可能是中间态；
    测试要断言列表内容/条数之前，需要一个「房间已经彻底停下来」的确定时刻。
    客户端用固定 sleep（负载一变就失效）或自己轮询（会漏掉中间态）都不稳。

    **语义边界（重要）**：idle 表示「**房间消息维度**已停下」——没有在飞的消息回合、
    没有待消费的房间调度任务。它**不覆盖** agent 正在执行的协作任务（`TODO_TASK`
    回合在 `agentTurnRunner.run_task_turn` 里 `room = None`，不参与房间状态机），
    所以 agent 在跑任务时本接口仍可能返回 idle。需要「整个 agent 都不忙」的调用方
    不能用本接口，得另找信号。

    就绪判据（必须同时成立，且在同一轮探测内取值）：
    1. 已初始化：运行时房间存在、`state != INIT`、且**已有消息**（首条系统开场消息落库）
    2. `state == IDLE`
    3. `current_turn_agent_id is None`
    4. 房间没有 PENDING / RUNNING 的 `schedule_jobs`（房间类任务取不出 `room_id` 时
       按「无法证明空闲」处理，宁可超时也不假 idle）
    外加 `message_count >= min_messages`。

    **`message_count` = 房间真实消息总数**（DB `COUNT(*)`），不是内存窗口条数；两个分支
    （运行时房间已装载 / 未装载）用同一个量具，#499 之前是「未装载走 DB、已装载走内存
    窗口（恒 ≤100）」，同一字段两个来源。`min_messages` 比的就是这个真实总数。

    Query:
        timeout_ms：最长等待毫秒数，默认 15000，服务端夹到 [0, 30000] 并回显生效值
        min_messages：**房间里至少有多少条消息**才算就绪，默认 0

    返回 200：`status` 为 `idle` 或 `timeout` —— 超时**也用 200**，
    用字段区分而不是 4xx，否则客户端会把「等待超时」当错误重试。
    """

    async def get(self, team_id_str: str, room_id_str: str) -> None:
        team_id = int(team_id_str)
        room_id = int(room_id_str)
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id}' not found",
            error_code="team_not_found",
        )
        await _get_team_room_or_404(team_id, room_id)

        timeout_ms = _parse_wait_idle_timeout_ms(self.get_query_argument("timeout_ms", None))
        min_messages = _parse_wait_idle_min_messages(self.get_query_argument("min_messages", None))

        started_at = time.monotonic()
        deadline = started_at + timeout_ms / 1000.0

        snapshot = await _probe_room_idle(room_id, min_messages)
        while not snapshot["idle"]:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            # 必须 await：route.py 是 tornado 单 IOLoop，time.sleep 会把整个后端阻塞到超时
            await asyncio.sleep(min(_WAIT_IDLE_POLL_INTERVAL_S, remaining))
            snapshot = await _probe_room_idle(room_id, min_messages)

        self.return_json({
            "status": "idle" if snapshot["idle"] else "timeout",
            "state": snapshot["state"],
            "initialized": snapshot["initialized"],
            "current_turn_agent_id": snapshot["current_turn_agent_id"],
            "message_count": snapshot["message_count"],
            "has_unfinished_job": snapshot["has_unfinished_job"],
            "timeout_ms": timeout_ms,
            "waited_ms": int((time.monotonic() - started_at) * 1000),
            "test_only": True,
        })


class TeamRoomModifyHandler(BaseHandler):
    """POST /teams/{team_id}/rooms/{room_id}/modify.json - 更新 Room"""

    async def post(self, team_id_str: str, room_id_str: str) -> None:
        request = self.parse_request(UpdateRoomRequest)

        team_id = int(team_id_str)
        room_id = int(room_id_str)
        team = await gtTeamManager.get_team_by_id(team_id)
        assertUtil.assertNotNull(team, error_message=f"Team ID '{team_id}' not found", error_code="team_not_found")
        team_name = team.name

        room = await _get_team_room_or_404(team_id, room_id)

        if request.name is not None:
            assertUtil.assertTrue(
                "DEPT" not in (room.tags or []),
                error_message="Dept rooms cannot be renamed",
                error_code="dept_room_rename_not_allowed",
            )
            room_name = request.name.strip()
            assertUtil.assertTrue(
                bool(room_name),
                error_message="Room name must not be empty",
                error_code="room_name_empty",
            )
            existing = await gtRoomManager.get_room_by_team_and_name(team_id, room_name)
            assertUtil.assertTrue(
                existing is None or existing.id == room.id,
                error_message=f"Room '{room_name}' already exists",
                error_code="room_exists",
            )
            room.name = room_name
        if request.type is not None:
            room.type = RoomType(request.type)
        if request.initial_topic is not None:
            room.initial_topic = request.initial_topic
        if request.max_rounds is not None:
            room.max_rounds = request.max_rounds

        await gtRoomManager.save_room(room)
        await teamService.hot_reload_team(team_name)

        self.return_json({"status": "updated", "room_name": room.name})


class TeamRoomPinHandler(BaseHandler):
    """POST /teams/{team_id}/rooms/{room_id}/pin.json - 置顶 / 取消置顶（#465）。

    **为什么单独一个接口，而不是塞进 `modify.json`**：`TeamRoomModifyHandler` 末尾无条件调
    `teamService.hot_reload_team()`。置顶是纯展示属性（不影响成员、轮次、调度），
    走那条路径会为一个布尔状态触发整团队热重载。这里只写 `pin_order` 一列。

    **为什么这是「只有 Operator 能置顶」的落点**：本接口只挂在 HTTP 路由上（Operator 通道，
    与其余管理接口同一套 token 鉴权）；Agent 侧的工具面（console `room update` / funcTool）
    **没有、也不会有**任何 pin 参数 —— 能力边界由「服务函数只被本 handler 调用」保证。
    """

    async def post(self, team_id_str: str, room_id_str: str) -> None:
        request = self.parse_request(PinRoomRequest)

        team_id = int(team_id_str)
        room_id = int(room_id_str)
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id_str}' not found",
            error_code="team_not_found",
        )
        room = await _get_team_room_or_404(team_id, room_id)

        saved = await roomService.set_room_pinned(room, request.pinned)

        self.return_json({
            "status": "pinned" if request.pinned else "unpinned",
            # 回显持久化后的真实值：前端据此更新本地 store，不必重拉整表。
            # #472 起只有 `pin_order` 一列（NULL = 未置顶，非 NULL = 置顶段内位置）。
            "room_id": saved.id,
            "pin_order": saved.pin_order,
        })


class TeamRoomMovePinHandler(BaseHandler):
    """POST /teams/{team_id}/rooms/{room_id}/pin/move.json - 调整置顶段内顺序（#472）。

    body: `{"to_index": <int>}`，0-based，指向**置顶段内**的目标位置；越界钳到首/尾。

    为什么也单独一个接口：与 `pin.json` 同因——`TeamRoomModifyHandler` 末尾无条件调
    `teamService.hot_reload_team()`，而调整顺序纯属展示属性，不该触发整团队热重载。

    接口用 `to_index` 而不是「上移/下移」：目标位置语义与将来的拖拽（drag 到第 n 位）一致，
    前端箭头只是 `to_index = 当前位置 ± 1` 的特例，不必为两种交互各留一个接口。
    """

    async def post(self, team_id_str: str, room_id_str: str) -> None:
        request = self.parse_request(MoveRoomPinRequest)

        team_id = int(team_id_str)
        room_id = int(room_id_str)
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id_str}' not found",
            error_code="team_not_found",
        )
        room = await _get_team_room_or_404(team_id, room_id)

        saved = await roomService.move_room_pin(room, request.to_index)

        self.return_json({
            "status": "moved",
            "room_id": saved.id,
            "pin_order": saved.pin_order,
        })


class TeamRoomDeleteHandler(BaseHandler):
    """POST /teams/{team_id}/rooms/{room_id}/delete.json - 删除 Room"""

    async def post(self, team_id_str: str, room_id_str: str) -> None:
        team_id = int(team_id_str)
        room_id = int(room_id_str)
        team = await gtTeamManager.get_team_by_id(team_id)
        assertUtil.assertNotNull(team, error_message=f"Team ID '{team_id}' not found", error_code="team_not_found")
        team_name = team.name

        room = await _get_team_room_or_404(team_id, room_id)
        room_name = room.name

        await gtRoomManager.delete_room(room_id)
        await teamService.hot_reload_team(team_name)

        self.return_json({"status": "deleted", "room_name": room_name})


class TeamRoomAgentsHandler(BaseHandler):
    """GET /teams/{team_id}/rooms/{room_id}/agents/list.json - 获取 Room Agent ID 列表"""

    async def get(self, team_id_str: str, room_id_str: str) -> None:
        team_id = int(team_id_str)
        room_id = int(room_id_str)
        assertUtil.assertNotNull(
            await gtTeamManager.get_team_by_id(team_id),
            error_message=f"Team ID '{team_id}' not found",
            error_code="team_not_found",
        )
        room = await _get_team_room_or_404(team_id, room_id)

        self.return_json({"agent_ids": room.agent_ids or []})


class TeamRoomAgentsModifyHandler(BaseHandler):
    """POST /teams/{team_id}/rooms/{room_id}/agents/modify.json - 更新 Room Agent ID 列表"""

    async def post(self, team_id_str: str, room_id_str: str) -> None:
        request = self.parse_request(UpdateAgentsRequest)

        team_id = int(team_id_str)
        room_id = int(room_id_str)
        team = await gtTeamManager.get_team_by_id(team_id)
        assertUtil.assertNotNull(team, error_message=f"Team ID '{team_id}' not found", error_code="team_not_found")
        team_name = team.name

        room = await _get_team_room_or_404(team_id, room_id)

        await _assert_agent_ids_in_team(team_id, request.agent_ids)
        await roomService.update_room_agents(room.id, request.agent_ids)
        await teamService.hot_reload_team(team_name)

        self.return_json({"status": "updated", "room_name": room.name})
