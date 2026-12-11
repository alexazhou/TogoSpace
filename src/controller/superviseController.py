# 第三方包
from pydantic import BaseModel, Field

# 内部包
from controller.baseController import BaseHandler
from dal.db import gtAgentManager, gtTeamManager
from service import roomService, agentService, resourceService
from constants import RoomState
from util import assertUtil


class SuperviseRequest(BaseModel):
    content: str = ""
    insert_immediately: bool = True
    #: 图片附件引用（#526）：与房间发消息同一套校验（数量 / 归属 / 图片类型）。
    resource_ids: list[int] = Field(default_factory=list)


class AgentSuperviseHandler(BaseHandler):
    """POST /agents/{agent_id}/supervise.json

    向指定 Agent 的私聊控制房间发送追加指令，首次使用时自动建房。
    """

    async def post(self, agent_id_str: str) -> None:
        agent_id = int(agent_id_str)
        request = self.parse_request(SuperviseRequest)

        gt_agent = await gtAgentManager.get_agent_by_id(agent_id)
        assertUtil.assertNotNull(gt_agent, error_message=f"agent_id '{agent_id}' not found", error_code="agent_not_found")

        gt_team = await gtTeamManager.get_team_by_id(gt_agent.team_id)
        assertUtil.assertTrue(
            gt_team is not None and gt_team.enabled,
            error_message="team is not active",
            error_code="team_not_active",
        )

        room, created = await roomService.get_or_create_control_room(gt_agent.team_id, agent_id)
        assertUtil.assertTrue(
            room.state != RoomState.INIT,
            error_message="control room is not ready",
            error_code="control_room_not_ready",
        )

        if request.insert_immediately:
            ai_agents = [a for a in agentService.get_room_agents(room.room_id) if a.gt_agent.id == agent_id]
            assertUtil.assertTrue(
                len(ai_agents) > 0 and ai_agents[0].host_managed_turn_loop,
                error_message="insert_immediately is not supported for this agent's driver",
                error_code="immediate_insert_driver_not_supported",
            )

        content = request.content or ""
        resource_ids = list(request.resource_ids or [])
        assertUtil.assertTrue(
            bool(content.strip()) or bool(resource_ids),
            error_message="content 与 resource_ids 不能同时为空",
            error_code="invalid_request",
        )
        # 附件校验必须在落库之前：消息一旦写入就带上了附件，回滚成本远高于先校验。
        attachments = await resourceService.build_chat_attachments(gt_agent.team_id, resource_ids)
        await room.add_message(room.OPERATOR_MEMBER_ID, content,
                              insert_immediately=request.insert_immediately,
                              attachments=attachments)

        self.return_json({"room_id": room.room_id, "created": created})
