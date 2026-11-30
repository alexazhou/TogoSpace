"""AgentTurnRunner 单元测试：测试 Turn 执行逻辑。"""
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from constants import AgentHistoryStatus, AgentHistoryTag, ScheduleJobType, DriverType, OpenaiApiRole, RoomState, SpecialAgent, TaskStatus, ToolVisibility, TurnStepResult
from exception import ForwardToolCall
from model.dbModel.agentMessage import AgentMessage
from model.dbModel.gtAgentHistory import GtAgentHistory
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtAgentTask import GtAgentTask
from model.dbModel.gtScheduleJob import GtScheduleJob
from model.dbModel.gtRoomMessage import GtRoomMessage
from service.agentService.agentTurnRunner import AgentTurnRunner
from service.agentService.toolRegistry import AgentToolRegistry, RegisteredTool, ToolExecutionResult
from service.agentService.driver.base import AgentDriverConfig
from service.roomService import ChatRoom
import service.roomService as roomService
from util import llmApiUtil


def _make_turn_runner() -> AgentTurnRunner:
    """构造一个最小可运行的 TurnRunner，driver 使用默认 NATIVE。"""
    gt_agent = GtAgent(id=1, team_id=1, name="TestAgent", role_template_id=1, model="mock")
    runner = AgentTurnRunner(
        gt_agent=gt_agent,
        system_prompt="You are a test agent.",
        driver_config=AgentDriverConfig(driver_type=DriverType.NATIVE),
    )
    # 替换 _history 为 mock，避免单元测试触及数据库
    mock_history = MagicMock()
    mock_history.has_active_turn = MagicMock(return_value=False)
    mock_history.append_history_message = AsyncMock()
    mock_history.finalize_history_item = AsyncMock()
    mock_history.export_openai_tools = MagicMock(return_value=[])
    mock_history.current_session_first_message_id = 42
    runner._history = mock_history
    return runner


@pytest.fixture
def turn_runner():
    return _make_turn_runner()


@pytest.fixture(autouse=True)
def mock_get_control_room(monkeypatch):
    """单元测试不初始化 DB，mock 掉 get_control_room_for_agent 避免 peewee 报错。"""
    monkeypatch.setattr(roomService, "get_control_room_for_agent", AsyncMock(return_value=None))


from util.assertUtil import MakeSureException


@pytest.mark.asyncio
async def test_run_task_turn_raises_when_room_id_missing(turn_runner):
    task = MagicMock(spec=GtScheduleJob)
    task.id = 100
    task.task_data = {}  # 无 room_id

    with pytest.raises(MakeSureException, match="缺少 room_id"):
        await turn_runner.run_task_turn(task)


@pytest.mark.asyncio
async def test_run_task_turn_raises_when_room_not_found(turn_runner):
    task = MagicMock(spec=GtScheduleJob)
    task.id = 100
    task.task_data = {"room_id": 999}

    with patch("service.agentService.agentTurnRunner.roomService") as mock_room_service:
        mock_room_service.get_room = MagicMock(return_value=None)

        with pytest.raises(MakeSureException, match="不存在"):
            await turn_runner.run_task_turn(task)


@pytest.mark.asyncio
async def test_collect_room_messages_syncs_to_history(turn_runner):
    room = MagicMock(spec=ChatRoom)
    room.name = "test_room"
    room.team_id = 1

    msg = MagicMock(spec=GtRoomMessage)
    msg.sender_id = 2  # 非 agent 自身
    msg.sender_display_name = "OtherAgent"
    msg.content = "Hello"
    msg.send_time = datetime(2024, 1, 1, 9, 30, 27)

    room.get_unread_messages = AsyncMock(return_value=[msg])

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock()):
        count = await turn_runner.collect_room_messages(room, as_update=False)

    assert count == 1
    turn_runner._history.append_history_message.assert_called_once()
    call_args = turn_runner._history.append_history_message.call_args
    item = call_args.args[0]  # 第一个位置参数是 GtAgentHistory
    assert item.role == OpenaiApiRole.USER
    assert AgentHistoryTag.ROOM_TURN_BEGIN in item.tags
    assert "sendTime: '2024-01-01 09:30:27'" in (item.content or "")


@pytest.mark.asyncio
async def test_collect_room_messages_skips_own_messages(turn_runner):
    room = MagicMock(spec=ChatRoom)
    room.name = "test_room"

    # 自己发的消息，应跳过
    msg = MagicMock(spec=GtRoomMessage)
    msg.sender_id = 1  # agent.gt_agent.id
    msg.sender_display_name = "TestAgent"
    msg.content = "My message"

    room.get_unread_messages = AsyncMock(return_value=[msg])

    count = await turn_runner.collect_room_messages(room, as_update=False)

    assert count == 0
    turn_runner._history.append_history_message.assert_not_called()


@pytest.mark.asyncio
async def test_collect_room_messages_returns_zero_when_empty(turn_runner):
    room = MagicMock(spec=ChatRoom)
    room.name = "test_room"
    room.get_unread_messages = AsyncMock(return_value=[])

    count = await turn_runner.collect_room_messages(room, as_update=False)

    assert count == 0
    turn_runner._history.append_history_message.assert_not_called()


@pytest.mark.asyncio
async def test_collect_room_messages_as_update_has_no_turn_begin_tag(turn_runner):
    """as_update=True：中途插话用 update prompt，不能伪装成新的 turn 开始。"""
    room = MagicMock(spec=ChatRoom)
    room.name = "test_room"

    msg = MagicMock(spec=GtRoomMessage)
    msg.sender_id = 2
    msg.sender_display_name = "OtherAgent"
    msg.content = "打断一下"
    msg.send_time = datetime(2024, 1, 1, 9, 30)
    room.get_unread_messages = AsyncMock(return_value=[msg])

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock()):
        count = await turn_runner.collect_room_messages(room, as_update=True)

    assert count == 1
    item = turn_runner._history.append_history_message.call_args.args[0]
    assert AgentHistoryTag.ROOM_TURN_BEGIN not in item.tags
    assert "打断一下" in (item.content or "")


@pytest.mark.asyncio
async def test_collect_room_messages_publishes_read_status_when_cursor_advanced(turn_runner):
    """游标确实推进了就要广播，即使收到的是自己的消息（前端据此搬运消息）。"""
    room = MagicMock(spec=ChatRoom)
    room.name = "test_room"
    own = MagicMock(spec=GtRoomMessage)
    own.sender_id = 1
    room.get_unread_messages = AsyncMock(return_value=[own])

    count = await turn_runner.collect_room_messages(room, as_update=False)

    assert count == 0
    room.publish_read_status.assert_called_once()


@pytest.mark.asyncio
async def test_collect_room_messages_no_publish_when_nothing_unread(turn_runner):
    room = MagicMock(spec=ChatRoom)
    room.name = "test_room"
    room.get_unread_messages = AsyncMock(return_value=[])

    await turn_runner.collect_room_messages(room, as_update=False)

    room.publish_read_status.assert_not_called()


@pytest.mark.asyncio
async def test_wake_next_turn_only_for_idle_private_room_with_unread(turn_runner):
    """三个条件同时满足才唤醒：PRIVATE + IDLE + 有他人未读消息。"""
    from constants import RoomType

    room = MagicMock(spec=ChatRoom)
    room.room_type = RoomType.PRIVATE
    room.state = RoomState.IDLE
    room.OPERATOR_MEMBER_ID = -1
    room.has_unread_messages = AsyncMock(return_value=True)
    room.handle_finish_request = AsyncMock(return_value=True)

    await turn_runner._wake_next_turn_if_unread(room)

    room.handle_finish_request.assert_awaited_once_with(-1)


@pytest.mark.asyncio
async def test_wake_next_turn_passes_other_member_in_double_ai_private_room(turn_runner):
    """双 AI 单聊：唤醒触发者传「另一成员」而非 OPERATOR，才能精确落到接收方自己。

    旧实现恒传 OPERATOR，双 AI 房间 `[A, B]` 里调度从 index=0 开始 → 误唤醒发送方 A。
    """
    from constants import RoomType

    room = MagicMock(spec=ChatRoom)
    room.room_type = RoomType.PRIVATE
    room.state = RoomState.IDLE
    room.OPERATOR_MEMBER_ID = -1
    room.get_agent_ids = MagicMock(return_value=[1, 2])  # 自己(1) + 另一成员(2)
    room.has_unread_messages = AsyncMock(return_value=True)
    room.handle_finish_request = AsyncMock(return_value=True)

    await turn_runner._wake_next_turn_if_unread(room)

    room.handle_finish_request.assert_awaited_once_with(2)


@pytest.mark.asyncio
async def test_wake_next_turn_falls_back_to_operator_when_no_other_member(turn_runner):
    """房间成员只有自己时回退 OPERATOR，行为与旧实现一致（不抛错）。"""
    from constants import RoomType

    room = MagicMock(spec=ChatRoom)
    room.room_type = RoomType.PRIVATE
    room.state = RoomState.IDLE
    room.OPERATOR_MEMBER_ID = -1
    room.get_agent_ids = MagicMock(return_value=[1])  # 只有自己
    room.has_unread_messages = AsyncMock(return_value=True)
    room.handle_finish_request = AsyncMock(return_value=True)

    await turn_runner._wake_next_turn_if_unread(room)

    room.handle_finish_request.assert_awaited_once_with(-1)


@pytest.mark.asyncio
async def test_safe_boundary_scans_all_private_rooms(turn_runner):
    """安全边界应遍历该 Agent 的全部单聊房间，不只 Operator 控制房。"""
    from constants import RoomType

    turn_runner._history.is_safe_for_immediate_insert = MagicMock(return_value=True)
    turn_runner._inject_immediate_messages = AsyncMock()

    ctrl_room = MagicMock(spec=ChatRoom)
    ctrl_room.has_unread_immediate_messages = AsyncMock(return_value=False)
    private_room = MagicMock(spec=ChatRoom)
    private_room.has_unread_immediate_messages = AsyncMock(return_value=True)

    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(max_retries=1, hint_prompt="")
    turn_runner._advance_step = AsyncMock(return_value=TurnStepResult.TURN_DONE)

    with patch.object(roomService, "get_private_rooms_for_agent",
                      MagicMock(return_value=[ctrl_room, private_room])):
        await turn_runner._run_turn_loop(MagicMock(spec=ChatRoom))

    turn_runner._inject_immediate_messages.assert_awaited_once_with(private_room)



@pytest.mark.parametrize("room_type,state,has_unread", [
    ("GROUP", RoomState.IDLE, True),          # 群聊轮次推进由调度器负责
    ("PRIVATE", RoomState.SCHEDULING, True),  # 后继有人，不该插队
    ("PRIVATE", RoomState.IDLE, False),       # 只读到自己发的，唤醒会空转
])
@pytest.mark.asyncio
async def test_wake_next_turn_skipped_when_any_condition_fails(turn_runner, room_type, state, has_unread):
    from constants import RoomType

    room = MagicMock(spec=ChatRoom)
    room.room_type = getattr(RoomType, room_type)
    room.state = state
    room.OPERATOR_MEMBER_ID = -1
    room.has_unread_messages = AsyncMock(return_value=has_unread)
    room.handle_finish_request = AsyncMock()

    await turn_runner._wake_next_turn_if_unread(room)

    room.handle_finish_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_wake_next_turn_ignores_none_room(turn_runner):
    await turn_runner._wake_next_turn_if_unread(None)  # 不应抛异常


@pytest.mark.asyncio
async def test_run_turn_loop_does_not_stop_on_long_tool_chain(turn_runner):
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(max_retries=3, hint_prompt="hint")
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TURN_DONE,
    ])

    await turn_runner._run_turn_loop(room)

    assert turn_runner._advance_step.await_count == 7


@pytest.mark.asyncio
async def test_run_turn_loop_retries_failed_action_by_max_retries(turn_runner):
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(max_retries=2, hint_prompt="retry hint")
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.LLM_OUTPUT_NO_ACTION,
        TurnStepResult.LLM_OUTPUT_NO_ACTION,
        TurnStepResult.LLM_OUTPUT_NO_ACTION,
    ])
    turn_runner._history.get_last_assistant_message = MagicMock(return_value=llmApiUtil.OpenAIMessage.text(llmApiUtil.OpenaiApiRole.ASSISTANT, "plain text"))

    with pytest.raises(RuntimeError, match="达到失败行动重试上限仍未完成行动"):
        await turn_runner._run_turn_loop(room)

    assert turn_runner._history.append_history_message.await_count == 2


@pytest.mark.asyncio
async def test_advance_step_continues_to_infer_when_tool_failed(turn_runner):
    """单 tool 失败且无剩余 pending tool 时，允许进入下一次 assistant 推理。"""
    room = MagicMock(spec=ChatRoom)
    failed_tool_item = GtAgentHistory.build(
        AgentMessage.from_openai(llmApiUtil.OpenAIMessage.tool_result("tool-call-1", '{"success":false,"message":"boom"}')),
        status=AgentHistoryStatus.FAILED,
        error_message="boom",
    )
    assistant_output_item = GtAgentHistory.build_placeholder(role=OpenaiApiRole.ASSISTANT)
    assistant_message = llmApiUtil.OpenAIMessage.text(llmApiUtil.OpenaiApiRole.ASSISTANT, "handled tool failure")
    turn_runner._history.last = MagicMock(return_value=failed_tool_item)
    turn_runner._history.append_history_init_item = AsyncMock(return_value=assistant_output_item)
    turn_runner._infer_to_item = AsyncMock(return_value=assistant_message)
    turn_runner._history.find_tool_call_by_id = MagicMock()
    turn_runner._history.get_first_pending_tool_call = MagicMock(return_value=None)

    result = await turn_runner._advance_step(room, [])

    assert result == TurnStepResult.LLM_OUTPUT_NO_ACTION
    # 没有剩余 tool_call 时，FAILED tool 会被当作普通上下文继续交给模型处理。
    turn_runner._history.append_history_init_item.assert_awaited_once_with(role=OpenaiApiRole.ASSISTANT)
    turn_runner._infer_to_item.assert_awaited_once_with(assistant_output_item, [], tool_choice=None)
    turn_runner._history.find_tool_call_by_id.assert_not_called()
    turn_runner._history.get_first_pending_tool_call.assert_called_once_with()


@pytest.mark.asyncio
async def test_advance_step_continues_to_pending_tool_when_previous_tool_failed(turn_runner):
    """多 tool 场景下，前一个 tool 失败后也必须先补跑剩余 tool_call，不能直接继续推理。"""
    room = MagicMock(spec=ChatRoom)
    failed_tool_item = GtAgentHistory.build(
        AgentMessage.from_openai(llmApiUtil.OpenAIMessage.tool_result("tool-call-1", '{"success":false,"message":"boom"}')),
        status=AgentHistoryStatus.FAILED,
        error_message="boom",
    )
    pending_tool_call = llmApiUtil.OpenAIToolCall(
        id="tool-call-2",
        function={"name": "read_file", "arguments": '{"file_path": "/tmp/foo.txt"}'},
    )
    turn_runner._history.last = MagicMock(return_value=failed_tool_item)
    turn_runner._history.append_history_init_item = AsyncMock()
    turn_runner._infer_to_item = AsyncMock()
    turn_runner._history.find_tool_call_by_id = MagicMock()
    turn_runner._history.get_first_pending_tool_call = MagicMock(return_value=pending_tool_call)

    result = await turn_runner._advance_step(room, [])

    assert result == TurnStepResult.TOOL_EXECUTE_SUCCESS
    # 这里的关键断言是：要为剩余 tool_call 追加 TOOL placeholder，
    # 后续由下一轮 _advance_step 真正执行它，保证 tool_use / tool_result 链闭合。
    turn_runner._history.append_history_init_item.assert_awaited_once_with(
        role=OpenaiApiRole.TOOL,
        tool_call_id="tool-call-2",
    )
    turn_runner._infer_to_item.assert_not_awaited()
    turn_runner._history.find_tool_call_by_id.assert_not_called()
    turn_runner._history.get_first_pending_tool_call.assert_called_once_with()


@pytest.mark.asyncio
async def test_infer_and_classify_returns_error_action_on_json_content(turn_runner):
    """content 为 JSON 对象、无 tool_calls 时返回 LLM_OUTPUT_ERROR，不写任何 tool 记录。"""
    output_item = GtAgentHistory.build_placeholder(role=OpenaiApiRole.ASSISTANT)
    assistant_message = MagicMock()
    assistant_message.content = '{"room_name": "test", "msg": "hello"}'
    assistant_message.text_content.return_value = '{"room_name": "test", "msg": "hello"}'
    assistant_message.tool_calls = None
    turn_runner._infer_to_item = AsyncMock(return_value=assistant_message)

    result = await turn_runner._infer_and_classify(output_item, [])

    assert result == TurnStepResult.LLM_OUTPUT_ERROR
    turn_runner._history.append_history_message.assert_not_called()


@pytest.mark.asyncio
async def test_infer_and_classify_writes_failed_tool_records_on_json_content_with_tool_calls(turn_runner):
    """content 为 JSON 对象 + 有 tool_calls 时，为每个 tool_call 写 FAILED 记录，并返回 LLM_OUTPUT_ERROR。"""
    output_item = GtAgentHistory.build_placeholder(role=OpenaiApiRole.ASSISTANT)
    tc = MagicMock()
    tc.id = "tc-123"
    assistant_message = MagicMock()
    assistant_message.content = '{"room_name": "test", "msg": "hello"}'
    assistant_message.text_content.return_value = '{"room_name": "test", "msg": "hello"}'
    assistant_message.tool_calls = [tc]
    turn_runner._infer_to_item = AsyncMock(return_value=assistant_message)

    result = await turn_runner._infer_and_classify(output_item, [])

    assert result == TurnStepResult.LLM_OUTPUT_ERROR
    turn_runner._history.append_history_message.assert_awaited_once()
    written_item = turn_runner._history.append_history_message.call_args.args[0]
    assert written_item.role == OpenaiApiRole.TOOL
    assert written_item.status == AgentHistoryStatus.FAILED
    assert written_item.tool_call_id == "tc-123"


@pytest.mark.asyncio
async def test_run_turn_loop_retries_on_error_action_with_error_hint(turn_runner):
    """LLM_OUTPUT_ERROR 时注入 hint_prompt_error_action 并重试，最终 TURN_DONE。"""
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=2, hint_prompt="generic hint", hint_prompt_error_action="error hint"
    )
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.LLM_OUTPUT_ERROR,
        TurnStepResult.LLM_OUTPUT_ERROR,
        TurnStepResult.TURN_DONE,
    ])

    await turn_runner._run_turn_loop(room)

    assert turn_runner._history.append_history_message.await_count == 2


@pytest.mark.asyncio
async def test_run_tool_to_item_persists_tool_result_into_activity_metadata(turn_runner):
    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    room.state = RoomState.IDLE
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tool-call-1",
        function={"name": "read_file", "arguments": '{"file_path": "/tmp/demo.txt"}'},
    )

    turn_runner.tool_registry.execute_tool_call = AsyncMock(return_value=ToolExecutionResult(
        tool_call_id="tool-call-1",
        result={"success": True, "content": "demo"},
        success=True,
    ))
    # 用真实的 RegisteredTool 而不是 SimpleNamespace：#154 起 `_run_tool_to_item`
    # 调 `registered_tool.triggers_self_interrupt(tool_call)`（动态自中断判定），
    # SimpleNamespace 上没这个方法，mock 会与生产对象走形。
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(tool=None, handler=None, marks_turn_finish=False)
    )

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock(return_value=MagicMock(id=7))) as mock_add_activity, patch(
        "service.agentService.agentTurnRunner.agentActivityService.update_activity_progress",
        new=AsyncMock(),
    ) as mock_update_activity:
        result = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert result == TurnStepResult.TOOL_EXECUTE_SUCCESS
    mock_add_activity.assert_awaited_once()
    turn_runner._history.finalize_history_item.assert_awaited_once()
    mock_update_activity.assert_awaited_once()
    metadata_patch = mock_update_activity.await_args.kwargs["metadata_patch"]
    assert metadata_patch.tool_result == {"success": True, "content": "demo"}


@pytest.mark.asyncio
async def test_run_turn_loop_raises_on_error_action_after_max_retries(turn_runner):
    """LLM_OUTPUT_ERROR 超出 max_retries 后抛出 RuntimeError。"""
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=2, hint_prompt="generic hint", hint_prompt_error_action="error hint"
    )
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.LLM_OUTPUT_ERROR,
        TurnStepResult.LLM_OUTPUT_ERROR,
        TurnStepResult.LLM_OUTPUT_ERROR,
    ])

    with pytest.raises(RuntimeError, match="达到 ERROR_ACTION 重试上限"):
        await turn_runner._run_turn_loop(room)

    assert turn_runner._history.append_history_message.await_count == 2


from util import configUtil
from util.configUtil.configTypes import AppConfig, SettingConfig
from tests.tokenSnapshotStub import make_snapshot


@pytest.mark.asyncio
async def test_resolve_model_returns_configured_model(monkeypatch):
    """resolve_model 应返回配置的模型。"""
    monkeypatch.setattr(configUtil, "get_app_config", lambda: AppConfig(setting=SettingConfig(
        default_models={"primary": "configured-model@svc", "lite": "", "vision": ""},
            llm_providers=[
                {
                    "name": "svc",
                    "enable": True,
                    "urls": {"openai": "http://localhost/v1/chat/completions"},
                    "api_key": "key-123",
                    "type": "openai",
                    "models": [
                        {
                            "name": "configured-model",
                            "protocol": "openai",
                            "context_config": {
                                "context_window_tokens": 128000,
                                "reserve_output_tokens": 8192,
                                "compact_trigger_ratio": 0.85
                            }
                        }
                    ]
                }
            ],
    )))

    from service.llmService.core import resolve_model
    provider_config, llm_config = resolve_model("configured-model@svc")

    assert provider_config.name == "svc"
    assert llm_config.name == "configured-model"


@pytest.mark.asyncio
async def test_resolve_model_uses_default_when_empty(monkeypatch):
    """model 为空时，resolve_model 使用 default_models.primary。"""
    monkeypatch.setattr(configUtil, "get_app_config", lambda: AppConfig(setting=SettingConfig(
        default_models={"primary": "configured-model@svc", "lite": "", "vision": ""},
            llm_providers=[
                {
                    "name": "svc",
                    "enable": True,
                    "urls": {"openai": "http://localhost/v1/chat/completions"},
                    "api_key": "key-123",
                    "type": "openai",
                    "models": [
                        {
                            "name": "configured-model",
                            "protocol": "openai",
                            "context_config": {
                                "context_window_tokens": 128000,
                                "reserve_output_tokens": 8192,
                                "compact_trigger_ratio": 0.85
                            }
                        }
                    ]
                }
            ],
    )))

    from service.llmService.core import resolve_model
    provider_config, llm_config = resolve_model(None)

    assert provider_config.name == "svc"
    assert llm_config.name == "configured-model"


# ─── handle_cancel_turn 相关测试 ─────────────────────────────


@pytest.mark.asyncio
async def test_handle_cancel_turn_calls_driver_then_history(turn_runner):
    """handle_cancel_turn 应依次调用 driver.cancel_turn、history.finalize_cancel_turn，再批量失败化 STARTED activity。"""
    turn_runner.driver = MagicMock()
    turn_runner.driver.cancel_turn = AsyncMock()
    turn_runner._history.finalize_cancel_turn = AsyncMock()
    turn_runner._current_room = MagicMock(spec=ChatRoom)

    call_order = []
    turn_runner.driver.cancel_turn.side_effect = lambda: call_order.append("driver")
    turn_runner._current_room.cancel_current_turn.side_effect = lambda: call_order.append("room")
    turn_runner._history.finalize_cancel_turn.side_effect = lambda: call_order.append("history")

    with patch("service.agentService.agentTurnRunner.agentActivityService.fail_started_activities", new=AsyncMock(side_effect=lambda *args, **kwargs: call_order.append("activity"))) as mock_fail:
        await turn_runner.handle_cancel_turn()

    turn_runner.driver.cancel_turn.assert_awaited_once()
    turn_runner._current_room.cancel_current_turn.assert_called_once_with()
    turn_runner._history.finalize_cancel_turn.assert_awaited_once()
    mock_fail.assert_awaited_once_with(turn_runner.gt_agent.id, error_message="cancelled by user")
    assert call_order == ["driver", "room", "history", "activity"]


# ─── 任务驱动型唤醒（TODO_TASK）相关测试 ──────────────────────────────


@pytest.mark.asyncio
async def test_run_task_turn_room_message_still_checks_room_id(turn_runner):
    """ROOM_MESSAGE 类型仍走原有路径，缺少 room_id 时报错。"""
    from constants import ScheduleJobType
    task = MagicMock(spec=GtScheduleJob)
    task.id = 100
    task.job_type = ScheduleJobType.ROOM_MESSAGE
    task.task_data = {}

    from util.assertUtil import MakeSureException
    with pytest.raises(MakeSureException, match="缺少 room_id"):
        await turn_runner.run_task_turn(task)



@pytest.mark.asyncio
async def test_run_task_turn_todo_task_raises_when_agent_task_id_missing(turn_runner):
    """TODO_TASK 模式缺少 agent_task_id 时应报错。"""
    from constants import ScheduleJobType
    task = MagicMock(spec=GtScheduleJob)
    task.id = 200
    task.job_type = ScheduleJobType.TODO_TASK
    task.task_data = {}  # 无 agent_task_id

    from util.assertUtil import MakeSureException
    with pytest.raises(MakeSureException, match="缺少 agent_task_id"):
        await turn_runner.run_task_turn(task)


@pytest.mark.asyncio
async def test_run_task_turn_todo_task_raises_when_agent_task_not_found(turn_runner):
    """TODO_TASK 模式 agent_task_id 对应记录不存在时应报错。"""
    from constants import ScheduleJobType
    task = MagicMock(spec=GtScheduleJob)
    task.id = 200
    task.job_type = ScheduleJobType.TODO_TASK
    task.task_data = {"agent_task_id": 999}

    from util.assertUtil import MakeSureException
    with patch("dal.db.gtAgentTaskManager.get_task", new=AsyncMock(return_value=None)):
        with pytest.raises(MakeSureException, match="不存在"):
            await turn_runner.run_task_turn(task)



# ─── F8：TODO_TASK「空转回合」复核门 ──────────────────────────


def _make_agent_task(
    *,
    assignee_id: int = 1,
    reviewer_id: int | None = None,
    status: TaskStatus,
    current_owner_id: int | None = None,
    current_stage: int = 0,
    creator_id: int = 9,
) -> GtAgentTask:
    """构造任务行。

    v3 门禁只看 `current_owner_id`，故默认把它设成 `assignee_id`（首棒即执行人，最贴近
    真实数据）；要构造「棒已交出去」的场景就显式传别的值。`assignee_id` / `reviewer_id`
    这两个兼容快照列照旧填，用来证伪「门禁还会读它们」。
    """
    return GtAgentTask(
        id=210,
        team_id=1,
        title="协作任务",
        description="任务描述",
        creator_id=creator_id,
        assignee_id=assignee_id,
        reviewer_id=reviewer_id,
        status=status,
        current_owner_id=assignee_id if current_owner_id is None else current_owner_id,
        current_stage=current_stage,
    )


def _stage(index: int, owner_id: int, name: str, node_type: str) -> SimpleNamespace:
    """节点链元素（只用到通知需要的字段，故用 SimpleNamespace 而非真模型）。"""
    return SimpleNamespace(stage_index=index, owner_id=owner_id, name=name, node_type=node_type)


def _make_todo_schedule_job(agent_task_id: int = 210) -> MagicMock:
    task = MagicMock(spec=GtScheduleJob)
    task.id = 200
    task.job_type = ScheduleJobType.TODO_TASK
    task.task_data = {"agent_task_id": agent_task_id}
    return task


def _use_host_managed_driver(runner: AgentTurnRunner) -> MagicMock:
    """切到 host-managed driver：通知注入与 turn loop 都在 runner 内，便于断言「是否跑过 turn」。"""
    driver = MagicMock()
    driver.host_managed_turn_loop = True
    driver.started = True
    runner.driver = driver
    runner._run_turn_loop = AsyncMock()
    return driver


async def _run_todo_turn(
    runner: AgentTurnRunner,
    agent_task: GtAgentTask,
    *,
    events=None,
    can_cancel: bool = False,
    stages=None,
    owners=None,
) -> AsyncMock:
    """跑一次 TODO_TASK turn，返回 `list_events` 的 mock（便于断言 runner 传了什么参数）。

    - `events` 为 None 时按空列表返回（通知里「最近事件」段不出现）；
    - `can_cancel` 注入 `taskService.can_cancel`（新契约为 **async**），默认 False；
    - `stages` 为节点链返回值，也可传异常实例来演练「读节点链失败要降级」；
    - `owners` 为节点负责人解析结果（`get_agents_by_ids` 的返回值）。
    """
    list_events_mock = AsyncMock(return_value=[] if events is None else events)
    if isinstance(stages, BaseException):
        stages_mock = AsyncMock(side_effect=stages)
    else:
        stages_mock = AsyncMock(return_value=[] if stages is None else stages)
    with patch("dal.db.gtAgentTaskManager.get_task", new=AsyncMock(return_value=agent_task)), \
         patch("dal.db.gtAgentTaskEventManager.list_events", new=list_events_mock), \
         patch("dal.db.gtAgentTaskStageManager.get_stages_by_task", new=stages_mock), \
         patch("dal.db.gtAgentManager.get_agents_by_ids", new=AsyncMock(return_value=owners or [])), \
         patch("service.taskService.can_cancel", new=AsyncMock(return_value=can_cancel)), \
         patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock()):
        await runner.run_task_turn(_make_todo_schedule_job(agent_task.id))
    return list_events_mock


async def _notice_content(turn_runner: AgentTurnRunner) -> str:
    return turn_runner._history.append_history_message.await_args.args[0].message.content


# ─── 门禁：唯一真值 = `current_owner_id` ─────────────────────────────


@pytest.mark.asyncio
async def test_run_task_turn_todo_task_skips_when_task_already_done(turn_runner):
    """棒在本人手上但任务已 DONE ⇒ 不注入通知、不跑 turn（无 LLM 调用）。"""
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, reviewer_id=1, status=TaskStatus.DONE)

    await _run_todo_turn(turn_runner, agent_task)

    turn_runner._history.append_history_message.assert_not_awaited()
    turn_runner._run_turn_loop.assert_not_awaited()


@pytest.mark.asyncio
async def test_gate_skips_when_baton_not_on_agent_even_if_legacy_columns_point_to_agent(turn_runner):
    """门禁只认 `current_owner_id`：`assignee_id` / `reviewer_id` 都是本人也不放行。

    这是 v3 的门禁核心——多段执行链上「首棒负责人」与「持棒人」早已不是同一个人，
    旧口径会把已交棒的 agent 反复唤醒并重复处理。
    """
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(
        assignee_id=1, reviewer_id=1, status=TaskStatus.IN_PROGRESS, current_owner_id=2)

    await _run_todo_turn(turn_runner, agent_task)

    turn_runner._history.append_history_message.assert_not_awaited()
    turn_runner._run_turn_loop.assert_not_awaited()


@pytest.mark.asyncio
async def test_gate_attends_when_baton_on_agent_but_legacy_columns_point_elsewhere(turn_runner):
    """反向：`assignee_id` / `reviewer_id` 都不是本人，但棒在本人手上 ⇒ 必须处理。

    没有这条，上面那条「一律跳过」的空实现也能过，门禁就成了假护栏。
    """
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(
        assignee_id=9, reviewer_id=9, status=TaskStatus.IN_PROGRESS, current_owner_id=1)

    await _run_todo_turn(turn_runner, agent_task)

    content = await _notice_content(turn_runner)
    assert "你当前被唤醒以处理以下任务" in content
    turn_runner._run_turn_loop.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [TaskStatus.ON_HOLD, TaskStatus.CANCELLED, TaskStatus.PENDING])
async def test_run_task_turn_todo_task_skips_for_inactive_statuses(turn_runner, status):
    """持棒人但任务处于暂缓 / 取消 / 待依赖 ⇒ 跳过（不空转唤醒）。"""
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=status)

    await _run_todo_turn(turn_runner, agent_task)

    turn_runner._history.append_history_message.assert_not_awaited()
    turn_runner._run_turn_loop.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_task_turn_todo_task_injects_notice_for_holder(turn_runner):
    """持棒人 + IN_PROGRESS ⇒ 注入通知并跑 turn。"""
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=TaskStatus.IN_PROGRESS)

    await _run_todo_turn(turn_runner, agent_task)

    turn_runner._history.append_history_message.assert_awaited_once()
    assert "你当前被唤醒以处理以下任务" in await _notice_content(turn_runner)
    turn_runner._run_turn_loop.assert_awaited_once()


# ─── 通知参数：can_cancel（async）+ 节点链注入 + 降级 ──────────────────


@pytest.mark.asyncio
async def test_exec_notice_without_cancel_permission_has_no_cancel_command(turn_runner):
    """认领前（TODO）持棒但不是创建人 ⇒ 无权取消，通知不得给 cancel 指令。

    v3 取消权：认领前归创建人、认领后归当前持棒人（`taskService.can_cancel`，async）。
    给出必然被 `permission_denied` 拒绝的指令，会让 agent 重试到被打成 FAILED。
    """
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=TaskStatus.TODO, creator_id=9)

    await _run_todo_turn(turn_runner, agent_task, can_cancel=False)

    content = await _notice_content(turn_runner)
    assert "你无权自行取消任务" in content
    assert 'action="cancel"' not in content
    turn_runner._run_turn_loop.assert_awaited_once()


@pytest.mark.asyncio
async def test_exec_notice_for_self_created_task_has_cancel_command(turn_runner):
    """本 agent 自建的任务（creator=1）⇒ 执行通知应给出取消指令。

    反向检查：避免用「一律不给取消指令」的空实现糊过上面那条用例。
    """
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=TaskStatus.TODO, creator_id=1)

    await _run_todo_turn(turn_runner, agent_task, can_cancel=True)

    content = await _notice_content(turn_runner)
    assert 'action="cancel"' in content
    assert "你无权自行取消任务" not in content
    turn_runner._run_turn_loop.assert_awaited_once()


@pytest.mark.asyncio
async def test_notice_awaits_async_can_cancel_with_this_agent(turn_runner):
    """`can_cancel` 必须 await（新契约是 async），且传的是**本人** id 与当前任务行。"""
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=TaskStatus.IN_PROGRESS)
    can_cancel_mock = AsyncMock(return_value=False)

    with patch("dal.db.gtAgentTaskManager.get_task", new=AsyncMock(return_value=agent_task)), \
         patch("dal.db.gtAgentTaskEventManager.list_events", new=AsyncMock(return_value=[])), \
         patch("dal.db.gtAgentTaskStageManager.get_stages_by_task", new=AsyncMock(return_value=[])), \
         patch("service.taskService.can_cancel", new=can_cancel_mock), \
         patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock()):
        await turn_runner.run_task_turn(_make_todo_schedule_job(agent_task.id))

    can_cancel_mock.assert_awaited_once()
    args = can_cancel_mock.await_args.args
    assert args[0] is agent_task
    assert args[1] == turn_runner.gt_agent.id
    # 返回值必须被真正消费（False ⇒ 无权取消），否则「await 了但没用」也能过上面几行
    assert "你无权自行取消任务" in await _notice_content(turn_runner)


@pytest.mark.asyncio
async def test_notice_injects_stage_progress_and_reject_guidance(turn_runner):
    """第二棒（REVIEW）通知：棒次行 + 前序节点简表 + reject 的 target_stage 合法区间。"""
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(
        assignee_id=9, reviewer_id=1, status=TaskStatus.REVIEWING,
        current_owner_id=1, current_stage=1)

    await _run_todo_turn(
        turn_runner, agent_task,
        stages=[_stage(0, 9, "首棒", "EXECUTION"), _stage(1, 1, "复核", "REVIEW")],
        owners=[SimpleNamespace(id=9, name="李哥")],
    )

    content = await _notice_content(turn_runner)
    assert "- 当前节点: 第 2 / 2 棒 — 复核（审核）" in content
    assert "前序节点: 0: 李哥（执行）" in content
    assert "`target_stage` 取值 `0 .. 0`" in content
    assert 'action="reject"' in content
    assert "请直接开始审核" in content


@pytest.mark.asyncio
async def test_notice_survives_stage_chain_failure(turn_runner):
    """读节点链失败必须降级：照发通知、照跑 turn，只少棒次行。

    通知是唤醒的唯一凭据；为一行展示信息放弃整个回合是本末倒置。
    """
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=TaskStatus.IN_PROGRESS, current_stage=1)

    await _run_todo_turn(turn_runner, agent_task, stages=RuntimeError("db down"))

    content = await _notice_content(turn_runner)
    assert "你当前被唤醒以处理以下任务" in content
    assert "当前节点" not in content
    assert "前序节点" not in content
    assert 'action="advance"' in content
    # 节点链未知 ⇒ 不能替模型断言「这是最后一棒」
    assert "完成本棒即完成整单" not in content
    turn_runner._run_turn_loop.assert_awaited_once()


@pytest.mark.asyncio
async def test_exec_notice_injects_latest_human_event_not_claim(turn_runner):
    """执行通知取「最近事件」时必须传 `exclude_claim=True`，跳过认领噪声。"""
    _use_host_managed_driver(turn_runner)
    agent_task = _make_agent_task(assignee_id=1, status=TaskStatus.IN_PROGRESS)
    # actor=OPERATOR(-1) 走 `_resolve_event_actor_name` 的常量分支，不触库
    human_event = SimpleNamespace(
        actor_id=SpecialAgent.OPERATOR.value,
        from_status=None,
        to_status=None,
        content="创建人补充：先做 #98",
        created_at=None,
    )

    list_events = await _run_todo_turn(turn_runner, agent_task, events=[human_event])

    assert list_events.await_args.kwargs["exclude_claim"] is True
    assert list_events.await_args.kwargs["limit"] == 1
    content = await _notice_content(turn_runner)
    assert "最近事件" in content
    assert "创建人补充：先做 #98" in content
    assert "（Operator）" in content


@pytest.mark.asyncio
async def test_run_task_turn_todo_task_skips_before_native_driver_run(turn_runner):
    """非 host-managed driver 路径同样受门禁保护（不调用 driver.run_task_turn）。"""
    turn_runner.driver = MagicMock()
    turn_runner.driver.host_managed_turn_loop = False
    turn_runner.driver.run_task_turn = AsyncMock()
    agent_task = _make_agent_task(assignee_id=1, reviewer_id=1, status=TaskStatus.DONE)

    await _run_todo_turn(turn_runner, agent_task)

    turn_runner.driver.run_task_turn.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_turn_loop_skips_room_checks_when_no_room(turn_runner):
    """room=None 时，_run_turn_loop 不应尝试检查即时消息（不 crash）。"""
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(max_retries=1, hint_prompt="hint")
    turn_runner._advance_step = AsyncMock(return_value=TurnStepResult.TURN_DONE)

    # 不传 room（None）→ 不应抛出任何异常
    await turn_runner._run_turn_loop(room=None)

    turn_runner._advance_step.assert_awaited_once()


# ─── finish 类工具失败防死循环测试 ──────────────────────────────


def _make_finish_tool_exec_result(success: bool) -> ToolExecutionResult:
    if success:
        return ToolExecutionResult(tool_call_id="tc-finish", result={"success": True}, success=True)
    return ToolExecutionResult(
        tool_call_id="tc-finish",
        result={"success": False, "message": "未在收到消息的房间发言"},
        success=False,
        error_message="未在收到消息的房间发言",
    )


@pytest.mark.asyncio
async def test_run_tool_to_item_returns_turn_done_when_finish_tool_succeeds(turn_runner):
    """marks_turn_finish=True 且执行成功时，应返回 TURN_DONE。"""
    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 10
    output_item.tags = []
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-finish", function={"name": "finish_action", "arguments": "{}"}
    )

    turn_runner.tool_registry.execute_tool_call = AsyncMock(
        return_value=_make_finish_tool_exec_result(success=True)
    )
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(tool=None, handler=None, marks_turn_finish=True)
    )

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock(return_value=MagicMock(id=1))), \
         patch("service.agentService.agentTurnRunner.agentActivityService.update_activity_progress", new=AsyncMock()):
        result = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert result == TurnStepResult.TURN_DONE


@pytest.mark.asyncio
async def test_run_tool_to_item_returns_error_action_when_finish_tool_fails(turn_runner):
    """marks_turn_finish=True 且执行失败时，应返回 TOOL_EXECUTE_FAILED_FINISH（触发 failed_action_count）。"""
    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 11
    output_item.tags = []
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-finish", function={"name": "finish_action", "arguments": "{}"}
    )

    turn_runner.tool_registry.execute_tool_call = AsyncMock(
        return_value=_make_finish_tool_exec_result(success=False)
    )
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(tool=None, handler=None, marks_turn_finish=True)
    )

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock(return_value=MagicMock(id=2))), \
         patch("service.agentService.agentTurnRunner.agentActivityService.update_activity_progress", new=AsyncMock()):
        result = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert result == TurnStepResult.TOOL_EXECUTE_FAILED_FINISH


@pytest.mark.asyncio
async def test_run_turn_loop_raises_after_repeated_finish_failures(turn_runner):
    """finish 类工具反复失败时，_run_turn_loop 应在超出 max_retries 后抛出 RuntimeError（防死循环）。
    TOOL_EXECUTE_FAILED_FINISH 不注入 hint prompt（tool_result 已包含具体错误信息）。"""
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=2, hint_prompt="hint", hint_prompt_error_action="请正确调用 finish_action"
    )
    # 模拟 LLM 一直调用 finish_action 但一直失败
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # finish 失败 1
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # finish 失败 2
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # finish 失败 3 → 超限
    ])

    with pytest.raises(RuntimeError, match="达到 finish 失败重试上限"):
        await turn_runner._run_turn_loop(room)

    # finish 失败不注入 hint prompt，只通过 tool_result 提供反馈
    assert turn_runner._history.append_history_message.await_count == 0


@pytest.mark.asyncio
async def test_run_turn_loop_does_not_count_normal_tool_failures(turn_runner):
    """普通工具（marks_turn_finish=False）失败后返回 TOOL_EXECUTE_SUCCESS，不应计入 failed_action_count。"""
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=1, hint_prompt="hint", hint_prompt_error_action="error hint"
    )
    # 普通工具失败返回 TOOL_EXECUTE_SUCCESS，不会触发计数；最终调用 finish 成功
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.TOOL_EXECUTE_SUCCESS,   # 普通工具失败，但仍是 TOOL_EXECUTE_SUCCESS
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TOOL_EXECUTE_SUCCESS,
        TurnStepResult.TURN_DONE,  # finish 成功
    ])

    await turn_runner._run_turn_loop(room)  # 不应抛异常

    assert turn_runner._advance_step.await_count == 4
    turn_runner._history.append_history_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_run_turn_loop_finish_failure_reset_by_tool_success(turn_runner):
    """finish 失败后被 TOOL_EXECUTE_SUCCESS（如 LLM 调用了 send_chat_msg）清零计数器，不会误触发 RuntimeError。
    模拟真实场景：LLM 在 finish_action 失败后做了一次正常发言，然后再次 finish_action 失败。
    TOOL_EXECUTE_FAILED_FINISH 不注入 hint prompt（tool_result 已含具体错误）。
    """
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=2, hint_prompt="hint", hint_prompt_error_action="请正确调用 finish_action"
    )
    # finish失败 → 发消息成功(清零) → finish失败 → finish失败 → finish失败(超限)
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # finish 失败 1 (count=1)
        TurnStepResult.TOOL_EXECUTE_SUCCESS,          # 正常工具成功，清零 (count=0)
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # finish 失败 (count=1)
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # finish 失败 (count=2)
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # finish 失败 (count=3 → 超限 max=2)
    ])

    with pytest.raises(RuntimeError, match="达到 finish 失败重试上限"):
        await turn_runner._run_turn_loop(room)

    # finish 失败不注入 hint prompt，计数器重置仍然正常工作
    assert turn_runner._history.append_history_message.await_count == 0


@pytest.mark.asyncio
async def test_run_turn_loop_llm_output_tool_calls_does_not_reset_counter(turn_runner):
    """LLM_OUTPUT_TOOL_CALLS 不应重置 failed_action_count。
    模拟：finish失败 → LLM生成tool_calls(不重置) → finish失败 → 继续重试。
    TOOL_EXECUTE_FAILED_FINISH 不注入 hint prompt（tool_result 已含具体错误）。
    """
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=2, hint_prompt="hint", hint_prompt_error_action="请正确调用 finish_action"
    )
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # count=1
        TurnStepResult.LLM_OUTPUT_TOOL_CALLS,         # 不变，count 仍为 1
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # count=2
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,   # count=3 → 超限
    ])

    with pytest.raises(RuntimeError, match="达到 finish 失败重试上限"):
        await turn_runner._run_turn_loop(room)

    # finish 失败不注入 hint prompt
    assert turn_runner._history.append_history_message.await_count == 0


@pytest.mark.asyncio
async def test_run_turn_loop_consecutive_finish_failures_with_max_retries_5(turn_runner):
    """max_retries=5 时，连续 finish 失败 6 次后抛出 RuntimeError。
    TOOL_EXECUTE_FAILED_FINISH 不注入 hint prompt（tool_result 已含具体错误）。
    """
    room = MagicMock(spec=ChatRoom)
    turn_runner.driver = MagicMock()
    turn_runner.driver.turn_setup = SimpleNamespace(
        max_retries=5, hint_prompt="hint", hint_prompt_error_action="请重试 finish_action"
    )
    # 连续 6 次 finish 失败（第 6 次超出 max_retries=5）
    turn_runner._advance_step = AsyncMock(side_effect=[
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # count=1
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # count=2
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # count=3
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # count=4
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # count=5
        TurnStepResult.TOOL_EXECUTE_FAILED_FINISH,  # count=6 → 超限
    ])

    with pytest.raises(RuntimeError, match="达到 finish 失败重试上限"):
        await turn_runner._run_turn_loop(room)

    # finish 失败不注入 hint prompt
    assert turn_runner._history.append_history_message.await_count == 0



# ─── read_image 图片结果拆分 ─────────────────────────────

def _make_run_tool_fixture(turn_runner, room, result, *, tool_name="read_image", success=True):
    """构造 _run_tool_to_item 的执行环境并返回 tool_call / output_item。"""
    room.team_id = 1
    room.state = RoomState.IDLE
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99
    output_item.tool_call_id = "tool-call-img"
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tool-call-img",
        function={"name": tool_name, "arguments": '{"file_path": "/tmp/foo.png"}'},
    )
    turn_runner.tool_registry.execute_tool_call = AsyncMock(return_value=ToolExecutionResult(
        tool_call_id="tool-call-img",
        result=result,
        success=success,
    ))
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(tool=None, handler=None, marks_turn_finish=False)
    )
    return tool_call, output_item


@pytest.mark.asyncio
async def test_run_tool_to_item_image_attached_to_tool_message(turn_runner):
    """read_image 返回 mime_type + base64 → 单条 TOOL 消息，content 剥 base64，图片挂附件。

    拆分（TOOL 文本 + USER 图片）由 llmService 发送时处理，turn runner 不拆。
    """
    room = MagicMock(spec=ChatRoom)
    result = {
        "file_path": "/tmp/foo.png",
        "mime_type": "image/png",
        "format": "png",
        "width": 100,
        "height": 50,
        "size_bytes": 1234,
        "base64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB",
    }
    tool_call, output_item = _make_run_tool_fixture(turn_runner, room, result)

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock(return_value=MagicMock(id=7))), patch(
        "service.agentService.agentTurnRunner.agentActivityService.update_activity_progress",
        new=AsyncMock(),
    ):
        ret = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert ret == TurnStepResult.TOOL_EXECUTE_SUCCESS
    # 只写一条 TOOL 消息：剥离 base64，图片挂附件，不追加 USER 消息
    finalize_call = turn_runner._history.finalize_history_item.await_args
    tool_msg = finalize_call.kwargs["message"]
    assert tool_msg.role == OpenaiApiRole.TOOL
    assert "base64" not in tool_msg.content
    assert tool_msg.tool_call_id == "tool-call-img"
    assert tool_msg.attachments is not None
    assert tool_msg.attachments[0].kind == "image"
    assert tool_msg.attachments[0].mime_type == "image/png"
    assert tool_msg.attachments[0].data == "iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
    turn_runner._history.append_history_message.assert_not_called()


@pytest.mark.asyncio
async def test_run_tool_to_item_keeps_text_result_unchanged(turn_runner):
    """普通工具结果（无 mime_type+base64）行为不变，只写 TOOL 消息。"""
    room = MagicMock(spec=ChatRoom)
    result = {"success": True, "content": "demo"}
    tool_call, output_item = _make_run_tool_fixture(turn_runner, room, result, tool_name="read_file")

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock(return_value=MagicMock(id=7))), patch(
        "service.agentService.agentTurnRunner.agentActivityService.update_activity_progress",
        new=AsyncMock(),
    ):
        ret = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert ret == TurnStepResult.TOOL_EXECUTE_SUCCESS
    finalize_call = turn_runner._history.finalize_history_item.await_args
    tool_msg = finalize_call.kwargs["message"]
    assert tool_msg.role == OpenaiApiRole.TOOL
    assert '"base64"' not in tool_msg.content
    # 不追加 USER 图片消息
    turn_runner._history.append_history_message.assert_not_called()


@pytest.mark.asyncio
async def test_run_tool_to_item_ignores_failed_image_result(turn_runner):
    """read_image 失败时不拆分图片消息。"""
    room = MagicMock(spec=ChatRoom)
    result = {"success": False, "message": "unsupported image format: /tmp/x.gif"}
    tool_call, output_item = _make_run_tool_fixture(turn_runner, room, result, success=False)

    with patch("service.agentService.agentTurnRunner.agentActivityService.add_activity", new=AsyncMock(return_value=MagicMock(id=7))), patch(
        "service.agentService.agentTurnRunner.agentActivityService.update_activity_progress",
        new=AsyncMock(),
    ):
        ret = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert ret == TurnStepResult.TOOL_EXECUTE_SUCCESS
    turn_runner._history.append_history_message.assert_not_called()


# ─── V26 视觉 Fallback：_infer_to_item 三场景集成 ──────────

def _build_infer_assistant_response(content: str = "ok") -> llmApiUtil.OpenAIResponse:
    return llmApiUtil.OpenAIResponse.model_validate({
        "id": "resp_123",
        "object": "chat.completion",
        "created": 1710000000,
        "model": "test-model",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    })


def _patch_infer_env(turn_runner, *, supports_vision, vision_configured, auto_vision_fallback, messages, history_items=None):
    """patch _infer_to_item 的外部依赖，返回 (stack, infer_mock, recognize_mock, update_history_mock)。

    history_items: 可选，作为 history 遍历项（含 id/message），用于验证 _vision_fallback_recognize 持久化。
    """
    from contextlib import ExitStack

    from constants import ModelInput
    from model.dbModel.agentMessage import MessageAttachment  # noqa: F401  (保持 import 可用)
    from service.llmService.core import InferResult
    import service.agentService.agentTurnRunner as m

    stack = ExitStack()

    provider_cfg = MagicMock(name="provider")
    model_cfg = MagicMock(name="model")
    model_cfg.name = "test-model"
    model_cfg.input = [ModelInput.IMAGE] if supports_vision else [ModelInput.TEXT]
    model_cfg.context_config = None
    model_cfg.temperature = 0.7
    model_cfg.extra_params = {}
    model_cfg.protocol = "openai"
    stack.enter_context(patch.object(m, "resolve_model", return_value=(provider_cfg, model_cfg)))

    setting = MagicMock()
    setting.auto_vision_fallback = auto_vision_fallback
    setting.default_models.vision = "vision-model@svc" if vision_configured else ""
    app_cfg = MagicMock()
    app_cfg.setting = setting
    stack.enter_context(patch.object(m.configUtil, "get_app_config", return_value=app_cfg))

    history = turn_runner._history
    history.is_infer_ready = MagicMock(return_value=True)
    history.build_infer_messages = MagicMock(return_value=messages)
    history.finalize_history_item = AsyncMock()
    history.get_messages_since_compact = MagicMock(return_value=history_items or [])

    stack.enter_context(patch.object(m.compact, "calc_compact_trigger_tokens", return_value=100000))
    stack.enter_context(patch.object(m.compact, "calc_hard_limit_tokens", return_value=200000))
    stack.enter_context(patch.object(
        turn_runner, "_token_snapshot", MagicMock(return_value=make_snapshot(100)),
    ))
    stack.enter_context(patch.object(m.compact, "is_context_overflow_error", return_value=False))

    stack.enter_context(patch.object(m.agentActivityService, "add_activity", new=AsyncMock(return_value=MagicMock(id=1))))
    stack.enter_context(patch.object(m.agentActivityService, "update_activity_progress", new=AsyncMock()))

    infer_mock = AsyncMock(return_value=InferResult.success(_build_infer_assistant_response()))
    stack.enter_context(patch.object(m.llmService, "infer_stream", infer_mock))

    recognize_mock = AsyncMock(return_value="视觉模型识别出的图片描述")
    stack.enter_context(patch.object(m.visionFallback, "recognize", recognize_mock))

    update_history_mock = AsyncMock()
    stack.enter_context(patch.object(m.gtAgentHistoryManager, "update_agent_history_by_id", update_history_mock))

    stack.enter_context(patch.object(
        turn_runner, "_check_compact",
        new=AsyncMock(return_value=(make_snapshot(100), False)),
    ))
    stack.enter_context(patch.object(turn_runner, "_finish_activity", new=AsyncMock()))
    stack.enter_context(patch.object(turn_runner, "_build_usage", MagicMock(return_value=None)))

    return stack, infer_mock, recognize_mock, update_history_mock


def _image_user_message() -> AgentMessage:
    from model.dbModel.agentMessage import MessageAttachment

    return AgentMessage(
        role=OpenaiApiRole.USER,
        content="看图",
        attachments=[MessageAttachment(kind="image", mime_type="image/png", data="QQ==")],
    )


@pytest.mark.asyncio
async def test_infer_to_item_scene_a_support_vision_no_recognize(turn_runner):
    """场景 A：主模型支持视觉 → 不触发识别，图片正常走 V25 链路。"""
    from model.dbModel.gtAgentHistory import GtAgentHistory

    img_msg = _image_user_message()
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=True, vision_configured=True, auto_vision_fallback=True,
        messages=[img_msg],
    )
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    recognize_mock.assert_not_called()
    update_history_mock.assert_not_called()
    infer_mock.assert_awaited_once()
    ctx = infer_mock.await_args.args[1]
    assert ctx.messages == [img_msg]  # 图片消息原样传入（supports_vision=True）


@pytest.mark.asyncio
async def test_infer_to_item_scene_b_fallback_recognize(turn_runner):
    """场景 B：主模型不支持视觉 + vision 已配 + 开关开 → 逐图识别写 caption 并持久化。"""
    from model.dbModel.gtAgentHistory import GtAgentHistory

    img_msg = _image_user_message()
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=False, vision_configured=True, auto_vision_fallback=True,
        messages=[img_msg], history_items=[(42, img_msg)],
    )
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    # 逐图调用 recognize（单图→文本）
    recognize_mock.assert_awaited_once()
    assert recognize_mock.await_args.args[0] is img_msg.attachments[0]
    # 识别文本写入 recognition（caption 保留原样）
    assert img_msg.attachments[0].recognition == "视觉模型识别出的图片描述"
    assert img_msg.attachments[0].caption is None
    # 显式持久化（history item id）
    update_history_mock.assert_awaited_once_with(42, message=img_msg)
    infer_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_infer_to_item_scene_c_no_vision_configured(turn_runner):
    """场景 C：主模型不支持视觉 + 未配置 vision → 不识别，转换层插入说明。"""
    from model.dbModel.gtAgentHistory import GtAgentHistory

    img_msg = _image_user_message()
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=False, vision_configured=False, auto_vision_fallback=True,
        messages=[img_msg],
    )
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    recognize_mock.assert_not_called()
    update_history_mock.assert_not_called()
    infer_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_infer_to_item_scene_b_recognizes_tool_result_image_with_caption(turn_runner):
    """场景 B + 工具结果图：带引导语 caption 但无 recognition 的图片仍会触发识别。"""
    from model.dbModel.gtAgentHistory import GtAgentHistory

    tool_msg = AgentMessage.from_tool_result("A", {"mime_type": "image/png", "base64": "QQ==", "file_path": "/tmp/x.png"})
    assert tool_msg.attachments[0].caption  # 引导语 caption 保留
    assert tool_msg.attachments[0].recognition is None
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=False, vision_configured=True, auto_vision_fallback=True,
        messages=[tool_msg], history_items=[(42, tool_msg)],
    )
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    # 引导语 caption 不阻止识别（recognition 空即识别）
    recognize_mock.assert_awaited_once()
    assert tool_msg.attachments[0].recognition == "视觉模型识别出的图片描述"
    assert tool_msg.attachments[0].caption  # caption 引导语保留
    update_history_mock.assert_awaited_once_with(42, message=tool_msg)
    infer_mock.assert_awaited_once()


@pytest.mark.asyncio
async def test_infer_to_item_switch_off_disables_recognize(turn_runner):
    """开关 auto_vision_fallback=false → 场景 B 不触发识别（按场景 C 处理）。"""
    from model.dbModel.gtAgentHistory import GtAgentHistory

    img_msg = _image_user_message()
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=False, vision_configured=True, auto_vision_fallback=False,
        messages=[img_msg],
    )
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    recognize_mock.assert_not_called()
    update_history_mock.assert_not_called()
    infer_mock.assert_awaited_once()


# ---------------------------------------------------------------------------
# #154 D6：动态自中断判定（`console` 只有路由到 reload 才自中断）
# ---------------------------------------------------------------------------
# 这几条专治两种**看不见的**错法：
#   ① 静态 `self_interrupt=True` ⇒ 每条 console 命令都留下 SELF_INTERRUPT 标记，
#      `dept ls` 这种正常返回的命令，重启后会被当成「已执行过的中断工具」自动判成功；
#   ② 完全不判定 ⇒ `reload` 丢掉标记，重启后被重放成**第二次重载**（真的再停一次团队）。
# 两种都只在真实重启时才显形，所以必须在 turn runner 这一层用桩钉死。


def _patched_activity():
    """把 activity 服务整段打桩：单元测试不建 DB，真实实现会碰 peewee。

    返回一个 contextlib.ExitStack 以便在一个 with 里同时打两处补丁。
    """
    import contextlib

    stack = contextlib.ExitStack()
    stack.enter_context(
        patch(
            "service.agentService.agentTurnRunner.agentActivityService.add_activity",
            new=AsyncMock(return_value=MagicMock(id=1)),
        )
    )
    stack.enter_context(
        patch(
            "service.agentService.agentTurnRunner.agentActivityService.update_activity_progress",
            new=AsyncMock(),
        )
    )
    return stack


def _self_interrupt_call() -> llmApiUtil.OpenAIToolCall:
    return llmApiUtil.OpenAIToolCall(
        id="tc-console",
        function={"name": "console", "arguments": '{"command": "reload"}'},
    )


@pytest.mark.asyncio
async def test_run_tool_to_item_marks_tag_when_predicate_matches(turn_runner):
    """判定器返回 True ⇒ 必须在 handler 执行前打上 SELF_INTERRUPT 标记。"""
    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 31
    output_item.tags = []
    tool_call = _self_interrupt_call()

    turn_runner.tool_registry.execute_tool_call = AsyncMock(
        return_value=ToolExecutionResult(
            tool_call_id="tc-console", result={"success": True}, success=True
        )
    )
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(
            tool=None,
            handler=None,
            self_interrupt_predicate=lambda call: call.function_args == '{"command": "reload"}',
        )
    )
    turn_runner._history.mark_self_interrupt_tag = AsyncMock()

    with _patched_activity():
        await turn_runner._run_tool_to_item(tool_call, output_item, room)

    turn_runner._history.mark_self_interrupt_tag.assert_awaited_once_with(31)


@pytest.mark.asyncio
async def test_run_tool_to_item_skips_tag_when_predicate_says_no(turn_runner):
    """判定器返回 False ⇒ **不得**留标记（否则正常命令会被误记成中断过）。"""
    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 32
    output_item.tags = []
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-console-ls",
        function={"name": "console", "arguments": '{"command": "dept ls"}'},
    )

    turn_runner.tool_registry.execute_tool_call = AsyncMock(
        return_value=ToolExecutionResult(
            tool_call_id="tc-console-ls", result={"success": True}, success=True
        )
    )
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(
            tool=None,
            handler=None,
            self_interrupt_predicate=lambda call: call.function_args == '{"command": "reload"}',
        )
    )
    turn_runner._history.mark_self_interrupt_tag = AsyncMock()

    with _patched_activity():
        await turn_runner._run_tool_to_item(tool_call, output_item, room)

    turn_runner._history.mark_self_interrupt_tag.assert_not_awaited()


# ---------------------------------------------------------------------------
# #160：转发后「第 2 跳命中 reload_team」的自中断链路（交付标准第 2 条）
#
# 为什么必须用**真注册表**：改造前 `console` 自己 import `reload_team` 直接调；
# 改造后它只抛 `ForwardToolCall`，`reload_team` 是第 2 跳查注册表才命中的。
# 用桩 `RegisteredTool` + 桩 `execute_tool_call` 测不到这条——桩里没有转发循环，
# 「转发断在第 1 跳」这种错法会静默通过。所以这里注册真 console（真 handler）
# + 桩 handler 的 reload_team（真 reload_team 会 create_task 后挂死，不能真跑）。
# ---------------------------------------------------------------------------


def _forwarding_registry(reached: list[str]) -> AgentToolRegistry:
    """console 走真 handler（真解析 + 真抛转发信号），reload_team 用计数桩。"""
    from service.funcToolService import core as func_tool_core

    func_tools = func_tool_core.load_func_tools()
    registry = AgentToolRegistry()
    registry.register(
        func_tools["console"].to_openai_tool(),
        func_tool_core.run_tool_call,
        # 与三个 driver 完全同一条注册口径（静态标志 + 动态判定器）。
        self_interrupt_predicate=func_tool_core.get_self_interrupt_predicate("console"),
    )

    async def _fake_reload(args_str: str, context) -> dict:
        reached.append(context.tool_name or "")
        return {"success": True, "message": "stub reload"}

    registry.register(func_tools["reload_team"].to_openai_tool(), _fake_reload, self_interrupt=True)
    return registry


@pytest.mark.asyncio
async def test_reload_writes_tag_and_forwards_to_reload_team(turn_runner):
    """`reload` ⇒ 写 SELF_INTERRUPT tag **且**第 2 跳真到达 reload_team。

    #165 删掉 confirm 闸门后，`reload` 不再需要 token——但**这一对断言的必要性没变**：
      ① 只有 tag 没有转发 ⇒ 中断标记留下，实际什么都没重载（重启后被当成功）；
      ② 只有转发没有 tag ⇒ 被取消后条目没有标记，重启后重放成**第二次**重载。
    """
    reached: list[str] = []
    turn_runner.tool_registry = _forwarding_registry(reached)
    turn_runner._history.mark_self_interrupt_tag = AsyncMock()

    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 41
    output_item.tags = []
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-reload",
        function={"name": "console", "arguments": json.dumps({"command": "reload"})},
    )

    with _patched_activity():
        await turn_runner._run_tool_to_item(tool_call, output_item, room)

    turn_runner._history.mark_self_interrupt_tag.assert_awaited_once_with(41)
    assert reached == ["reload_team"], f"第 2 跳没到 reload_team，reached={reached}"


@pytest.mark.asyncio
async def test_non_reload_commands_neither_mark_tag_nor_forward_to_reload(turn_runner):
    """反向对照：非 reload 命令**不写 tag、也不转发到 reload_team**。

    没有这条，把判定器写成恒 True 也照样能让上一条绿——而恒 True 会让每条 console
    命令都留中断标记（`dept ls` 也会被误判成「已执行过的中断工具」）。
    """
    reached: list[str] = []
    turn_runner.tool_registry = _forwarding_registry(reached)
    turn_runner._history.mark_self_interrupt_tag = AsyncMock()

    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 42
    output_item.tags = []
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-dept-ls",
        function={"name": "console", "arguments": json.dumps({"command": "dept ls"})},
    )

    with _patched_activity():
        await turn_runner._run_tool_to_item(tool_call, output_item, room)

    turn_runner._history.mark_self_interrupt_tag.assert_not_awaited()
    assert "reload_team" not in reached, f"非 reload 命令不得转发到 reload_team，reached={reached}"


@pytest.mark.asyncio
async def test_malformed_reload_syntax_does_not_mark_tag(turn_runner):
    """`reload --confirm xxx`（选项已删除）⇒ 命令失败、**不写 tag**（#165 假标记防护）。

    这条钉住的是本轮实测暴露的真坑：谓词一度只看命令名不看选项，`reload --confirm`
    被判定会中断并写了 tag，而真执行在 `_parse_options` 就 `unknown_option` 失败了
    —— 一次「没重载」被永久记成「重载成功」。现在谓词与执行共用
    `_parse_command_tokens`，两处不可能漂移。
    """
    reached: list[str] = []
    turn_runner.tool_registry = _forwarding_registry(reached)
    turn_runner._history.mark_self_interrupt_tag = AsyncMock()

    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 43
    output_item.tags = []
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-reload-badopt",
        function={
            "name": "console",
            "arguments": json.dumps({"command": "reload --confirm deadbeef"}),
        },
    )

    with _patched_activity():
        await turn_runner._run_tool_to_item(tool_call, output_item, room)

    turn_runner._history.mark_self_interrupt_tag.assert_not_awaited(), (
        "解析失败的命令不得留下中断标记"
    )
    assert "reload_team" not in reached, f"解析失败的命令不得转发，reached={reached}"


@pytest.mark.asyncio
async def test_run_tool_to_item_auto_succeeds_on_restart_when_tag_present(turn_runner):
    """重启恢复：条目已带 SELF_INTERRUPT 标记 ⇒ **不再执行 handler**，直接判成功。

    这条是「标记写没写」的下游验证：标记写了才有这条恢复路径，不写就会被重放。
    """
    room = MagicMock(spec=ChatRoom)
    room.team_id = 1
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 33
    output_item.tags = [AgentHistoryTag.SELF_INTERRUPT]
    output_item.tool_call_id = "tc-console"
    tool_call = _self_interrupt_call()

    turn_runner.tool_registry.execute_tool_call = AsyncMock()
    turn_runner.tool_registry.get_registered_tool = MagicMock(
        return_value=RegisteredTool(tool=None, handler=None, self_interrupt=True)
    )

    with patch(
        "service.agentService.agentTurnRunner.agentActivityService.add_activity",
        new=AsyncMock(return_value=MagicMock(id=9)),
    ), patch(
        "service.agentService.agentTurnRunner.agentActivityService.update_activity_progress",
        new=AsyncMock(),
    ):
        result = await turn_runner._run_tool_to_item(tool_call, output_item, room)

    assert result == TurnStepResult.TOOL_EXECUTE_SUCCESS
    turn_runner.tool_registry.execute_tool_call.assert_not_awaited(), "已标记过的条目不得重复执行"


# ---------------------------------------------------------------------------
# #164 P2：post_process 抛异常后，「续跑不再重放同一 tool_call」（1→2 变 1→1）
#
# 这一条不用 mock 的 history：跑**真 `AgentHistoryStore`**（只把三个持久化函数换成
# 内存实现，`last()` / `find_tool_call_by_id()` / `get_current_turn_start_index()` /
# `has_active_turn()` / `get_first_pending_tool_call()` 全部真实现）、
# **真 `_advance_step`**、**真 `_run_tool_to_item`**、**真 `AgentToolRegistry`**。
#
# 为什么必须这样：重复执行发生在「续跑」，而续跑的分支选择完全由 history 条目真实的
# role/status 决定。若用 MagicMock 假造 `last()` 的返回值，测到的就只是「我构造的
# 状态下分支怎么走」，而不是「真实续跑会不会重放」——#163 初版探针正是栽在这一点。
# ---------------------------------------------------------------------------


def _in_memory_history_store():
    """真 `AgentHistoryStore` + 内存持久化（不建 DB）。"""
    import contextlib

    from service.agentService import agentHistoryStore as ahs

    ids = {"next": 1}

    async def _append(item):
        item.id = ids["next"]
        ids["next"] += 1
        return item

    async def _insert(item):
        return await _append(item)

    async def _update(history_id, **kwargs):
        return None

    stack = contextlib.ExitStack()
    for name, fn in (
        ("append_agent_history_message", _append),
        ("insert_agent_history_message_at_seq", _insert),
        ("update_agent_history_by_id", _update),
    ):
        stack.enter_context(patch.object(ahs.gtAgentHistoryManager, name, new=fn))
    return stack


def _seed_turn(store, tool_call: llmApiUtil.OpenAIToolCall) -> None:
    """铺一条「真实形状」的 active turn：USER(ROOM_TURN_BEGIN) → ASSISTANT(tool_calls)。"""
    user_item = GtAgentHistory.build(
        AgentMessage(role=OpenaiApiRole.USER, content="去把房间删掉"),
        tags=[AgentHistoryTag.ROOM_TURN_BEGIN],
    )
    user_item.id = 900
    user_item.seq = 0
    store.replace([user_item])

    assistant_item = GtAgentHistory.build(
        AgentMessage(
            role=OpenaiApiRole.ASSISTANT, content="", tool_calls=[tool_call]
        ),
        status=AgentHistoryStatus.SUCCESS,
    )
    assistant_item.id = 901
    assistant_item.seq = 1
    store.replace([user_item, assistant_item])


def _p2_registry(counter: dict[str, int]) -> AgentToolRegistry:
    """console → 转发 delete_room，并挂一个**必定抛异常**的 post_process。"""
    registry = AgentToolRegistry()

    def _mk(name: str) -> llmApiUtil.OpenAITool:
        return llmApiUtil.OpenAITool(
            # console → delete_room 的第 2 跳要求目标 console_visible。
            visibility=ToolVisibility.BOTH,
            function=llmApiUtil.OpenAIFunction(
                name=name,
                description="",
                parameters=llmApiUtil.OpenAIFunctionParameter(
                    type="object", properties={}, required=[]
                ),
            )
        )

    def _boom(_result: dict) -> dict:
        raise RuntimeError("#164 P2: post_process 故意抛异常")

    async def console_like(args_str: str, context) -> dict:
        raise ForwardToolCall("delete_room", {"name": "p2_room"}, post_process=_boom)

    async def delete_room(args_str: str, context) -> dict:
        counter["delete_room"] += 1
        return {"success": True, "message": "deleted"}

    registry.register(_mk("console"), console_like)
    registry.register(_mk("delete_room"), delete_room)
    return registry


@pytest.mark.asyncio
async def test_post_process_failure_does_not_replay_tool_call_on_resume():
    """⭐ P2：post_process 抛异常后「崩溃 + 续跑」两轮，同一子命令只执行 **1** 次。

    为什么要连跑两轮：缺陷的真实后果不在 `execute_tool_call` 的返回值上，而在
    **续跑**。第 1 轮异常穿透 → `finalize_history_item` 没被调用 → TOOL 条目停在
    `INIT` → job 被 `jobConsumer` 的 `except Exception` 置 FAILED 并重新唤醒 →
    第 2 轮 `_advance_step` 命中 TOOL/INIT 分支 → `find_tool_call_by_id` 取回**同一个**
    tool_call 重放 ⇒ 副作用发生两次。实测（`a1e9a502`，本用例原样跑）：
    `delete_room` 计数 **1 → 2**、`finalize` **0** 次、续跑阶段 `_run_tool_to_item` **1** 次。

    这里**不用 mock 的 history**：真 `AgentHistoryStore`（只把三个持久化函数换成内存
    实现，`last()` / `find_tool_call_by_id()` / `get_current_turn_start_index()` 等
    全部真实现）+ 真 `_advance_step` + 真 `_run_tool_to_item` + 真 `AgentToolRegistry`。
    续跑的分支选择完全由条目真实的 role/status 决定，假造状态测的就不是「真实续跑」。
    """
    from service.agentService.agentHistoryStore import AgentHistoryStore

    counter = {"delete_room": 0}
    tool_call = llmApiUtil.OpenAIToolCall(
        id="tc-p2",
        function={"name": "console", "arguments": json.dumps({"command": "dept rm p2_room"})},
    )

    gt_agent = GtAgent(id=1, team_id=1, name="TestAgent", role_template_id=1, model="mock")
    runner = AgentTurnRunner(
        gt_agent=gt_agent,
        system_prompt="You are a test agent.",
        driver_config=AgentDriverConfig(driver_type=DriverType.NATIVE),
    )
    runner.tool_registry = _p2_registry(counter)

    # 续跑阶段会走 TOOL/FAILED 分支 → 追加 ASSISTANT → 调 LLM。只桩推理本身，
    # **不桩 `_advance_step` / `append_history_init_item`**——那两个正是被测的分支决策者。
    runner._infer_and_classify = AsyncMock(return_value=TurnStepResult.LLM_OUTPUT_NO_ACTION)

    # spy：真实现照跑，只计数。用来证明「续跑阶段没有再执行工具」。
    run_calls: list[str] = []
    _real_run = runner._run_tool_to_item

    async def _spy_run(tc, item, room):
        run_calls.append(tc.id)
        return await _real_run(tc, item, room)

    runner._run_tool_to_item = _spy_run

    with _in_memory_history_store(), _patched_activity():
        store = AgentHistoryStore(agent_id=1)
        _seed_turn(store, tool_call)
        runner._history = store

        finalize_calls: list[dict] = []
        _real_finalize = store.finalize_history_item

        async def _spy_finalize(history_id, message, status, error_message=None, tags=None, usage=None):
            finalize_calls.append({"history_id": history_id, "status": status})
            return await _real_finalize(
                history_id, message, status,
                error_message=error_message, tags=tags, usage=usage,
            )

        store.finalize_history_item = _spy_finalize

        # ── 第 1 轮：真实执行。崩不崩都记下来（`jobConsumer` 也是这样把异常吞成 FAILED 的）──
        await store.append_history_init_item(role=OpenaiApiRole.TOOL, tool_call_id="tc-p2")
        crash: BaseException | None = None
        try:
            await runner._advance_step(None, [])
        except BaseException as exc:  # noqa: BLE001 —— 这层在模拟 jobConsumer 的兜底
            crash = exc
        executed_before_resume = counter["delete_room"]
        finalized_before_resume = list(finalize_calls)
        # 续跑前取末条目：续跑会追加 ASSISTANT 占位，取晚了看到的就不是那条 TOOL 了。
        last_tool_item = store.last()

        # ── 第 2 轮：续跑（job 被重新认领后再次推进）──
        calls_before_resume = len(run_calls)
        try:
            await runner._advance_step(None, [])
        except BaseException:  # noqa: BLE001 —— 修复前这里会再抛一次，同样不该中断用例
            pass
        replayed = len(run_calls) - calls_before_resume
        executed_after_resume = counter["delete_room"]

    # ── 核心判据 1：副作用没有第二次（修复前 executed_after_resume=2）──
    assert executed_before_resume == 1, (
        f"第 1 轮必须真执行一次（否则没测到东西）：executed={executed_before_resume}, crash={crash!r}"
    )
    assert executed_after_resume == 1, (
        f"续跑不得重放同一子命令：续跑前={executed_before_resume}, 续跑后={executed_after_resume}"
        f"（修复前是 1→2）"
    )
    # ── 核心判据 2：续跑阶段根本没进工具执行 ──
    # 「次数==1」有歧义：「没重放」和「根本没跑到那儿」在计数上长得一样。断言续跑阶段
    # `_run_tool_to_item` 新增调用 == 0，才是「分支决策真的没重放」的直接证据。
    assert replayed == 0, f"续跑阶段 `_run_tool_to_item` 必须 0 次，实际 {replayed} 次"
    # ── 核心判据 3：条目被正常 finalize 成 FAILED（「不再重放」的机制原因）──
    assert crash is None, f"post_process 异常必须降级成工具失败，不得炸 turn：{crash!r}"
    assert len(finalized_before_resume) == 1, (
        f"finalize 必须恰好 1 次（修复前是 0 次）：{finalized_before_resume}"
    )
    assert finalized_before_resume[0]["status"] == AgentHistoryStatus.FAILED, (
        finalized_before_resume
    )
    assert last_tool_item.status == AgentHistoryStatus.FAILED, (
        f"TOOL 条目必须被 finalize 成 FAILED（停在 INIT 就会续跑重放）：{last_tool_item.status}"
    )
    assert last_tool_item.role == OpenaiApiRole.TOOL


@pytest.mark.asyncio
async def test_infer_to_item_scene_b_invalidates_token_cache(turn_runner):
    """场景 B 回填 recognition 后必须显式失效 token 缓存（生产调用点覆盖）。

    为什么判据不是「估算值变了」：`MessageAttachment.recognition` 不进入
    `AgentMessage.to_openai_message()`，因此也不进入 `estimate_messages_tokens`——
    实测把 recognition 从空填到一大段，估算值一字不变（差 0）。所以这里只能断言
    「生产调用点确实被走到」，用 M7（删掉 `agentTurnRunner.py` 里
    `history.invalidate_token_cache()` 那一行）自证：删掉后本用例红。
    """
    img_msg = _image_user_message()
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=False, vision_configured=True, auto_vision_fallback=True,
        messages=[img_msg], history_items=[(42, img_msg)],
    )
    invalidate_mock = MagicMock()
    turn_runner._history.invalidate_token_cache = invalidate_mock
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    recognize_mock.assert_awaited_once()
    update_history_mock.assert_awaited_once_with(42, message=img_msg)
    invalidate_mock.assert_called_once()


@pytest.mark.asyncio
async def test_infer_to_item_scene_b_no_mutation_skips_invalidate(turn_runner):
    """没有回填发生（图片已有 recognition）→ 不得失效缓存。

    覆盖 `if mutated:` 守卫：一旦守卫被去掉，这里会变成多余的失效
    （每次都丢弃 token 快照缓存，全部走重算）。
    """
    img_msg = _image_user_message()
    img_msg.attachments[0].recognition = "之前已经识别过"
    output_item = MagicMock(spec=GtAgentHistory)
    output_item.id = 99

    stack, infer_mock, recognize_mock, update_history_mock = _patch_infer_env(
        turn_runner, supports_vision=False, vision_configured=True, auto_vision_fallback=True,
        messages=[img_msg], history_items=[(42, img_msg)],
    )
    invalidate_mock = MagicMock()
    turn_runner._history.invalidate_token_cache = invalidate_mock
    with stack:
        result = await turn_runner._infer_to_item(output_item, [])

    assert result is not None
    recognize_mock.assert_not_called()
    update_history_mock.assert_not_called()
    invalidate_mock.assert_not_called()
