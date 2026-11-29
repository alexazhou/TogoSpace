"""real tests — 端到端场景测试，由 Go llm_mock_server 的声明式剧本控制 LLM 行为"""
import os
import sys

import pytest
from constants import RoomState, ScheduleState
import service.roomService as roomService
import service.agentService as agentService
import service.funcToolService as funcToolService
import service.schedulerService as scheduler
import service.llmService as llmService
import service.ormService as ormService
import service.persistenceService as persistenceService
import service.presetService as presetService
from tests.base import ServiceTestCase
from util import configUtil, llmApiUtil


_CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config")

if os.name == "posix" and sys.platform == "darwin":
    os.environ.setdefault("OBJC_DISABLE_INITIALIZE_FORK_SAFETY", "YES")



class TestRealSimpleChat(ServiceTestCase):
    """简单对话场景：两个 agent 在房间中完成对话后退出

    Mock LLM 由 Go `llm_mock_server` 子进程驱动（`mock_llm_driver = "go"`），
    响应剧本见 `mock/scripts/simple-chat-two-agents.yaml`。
    """

    requires_backend = False  # 不需要后端子进程，直接用 in-process service
    requires_mock_llm = True
    mock_llm_driver = "go"
    mock_llm_mock_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mock")
    mock_llm_script_id = "simple-chat-two-agents"
    use_custom_config = True

    @classmethod
    async def async_setup_class(cls):
        """初始化服务和配置"""

        # 加载配置
        cfg = configUtil.load(_CONFIG_DIR)
        await llmService.startup()

        # 启动服务
        await ormService.startup(cls._get_test_db_path())
        await persistenceService.startup()
        await roomService.startup()
        await funcToolService.startup()
        await presetService.startup()
        await presetService.import_from_app_config()
        await agentService.startup()
        await agentService.load_all_team_agents()

        # 加载房间（preset_rooms 已由 presetService 写入 DB，此处只需装载运行态）
        await roomService.load_all_rooms()

        # 启动调度器
        await scheduler.startup()
        scheduler._schedule_state = ScheduleState.RUNNING

    @classmethod
    async def async_teardown_class(cls):
        """清理服务"""
        scheduler.shutdown()
        await agentService.shutdown()
        # presetService 在 async_setup_class 中启动（:47），必须成对停机；
        # 否则严格口径下同 worker 后续再 startup 会撞 SERVICE_ALREADY_STARTED。
        await presetService.shutdown()
        funcToolService.shutdown()
        roomService.shutdown()
        await persistenceService.shutdown()
        await ormService.shutdown()
        llmService.shutdown()

    async def test_two_agents_chat_and_exit(self):
        """Alice 和 Bob 各发一条消息后房间自动退出"""
        # 初始化 LLM API 客户端（使用当前事件循环）
        llmApiUtil.init()

        room_key = "general@default"

        # 剧本（谁在第几轮说什么）已由 Go mock 的声明式配置表达：
        #   tests/real/simple_chat/mock/scripts/simple-chat-two-agents.yaml
        # round 由「请求历史里的模型输出数」定位，同一 round 内按 system prompt 里的
        # 角色名（Alice / Bob）分支，因此这里不再逐条 set_mock_response。

        room = roomService.get_room_by_key(room_key)
        await room.activate_scheduling()

        await self.wait_until(
            lambda: room.state == RoomState.IDLE,
            timeout=5.0,
            message="房间未在限时内完成对话并进入 IDLE 状态",
        )

        # 验证消息数量：1 条系统公告 + 2 条 agent 消息
        messages = room.messages
        agent_messages = [m for m in messages if m.sender_id != room.SYSTEM_MEMBER_ID]

        assert len(agent_messages) == 2, f"期望 2 条 agent 消息，实际 {len(agent_messages)} 条"

        # 验证消息内容
        assert agentService.core.get_agent_display_name(agent_messages[0].sender_id) == "alice"
        assert agent_messages[0].content == "你好 Bob！"

        assert agentService.core.get_agent_display_name(agent_messages[1].sender_id) == "bob"
        assert agent_messages[1].content == "你好 Alice！"

        # 验证房间状态为 idle
        assert room.state == RoomState.IDLE
