"""写入侧判据（#480）：`agent_histories.usage` 必须带上本次推理**实际使用**的模型标识。

背景（Operator 2026-12-06 00:54 批的口径变更）：模型维度的统计要精确，就不能只靠
`agents.model` 回落——agent 换过模型的话，旧数据会被算到新模型头上。因此写入侧在 `usage`
里补 `model` 字段（JSON 内嵌，不需要迁移）：历史行仍为空 ⇒ 统计侧回落并单独计数。

本文件钉住两件事：
1. **成功落库的 usage 带 model**，且值等于解析后的 `model@provider`（`model_display`），
   不是 agent 配置里的原始串（`mock-model@svc` 与 `agents.model` 恰好同值时也不算数，
   所以用例里让 agent 配置写系统槽位 `primary@system`，解析后才是真模型名）；
2. **失败路径的 usage 也带 model**：一次被截断/报错的推理同样消耗 prompt token，
   这一行如果不记模型，「按模型」统计就会把它算进回落口径，白丢精度。

为什么用「patch 掉 infer_stream + 断言 finalize 收到的参数」而不是跑真 LLM：本判据只关心
「写入侧填了什么」，不关心模型回什么。真库读路径另有 `tests/api/test_stats_controller/`。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import service.ormService as ormService
from constants import AgentActivityType, DriverType
from model.dbModel.gtAgent import GtAgent
from model.dbModel.gtAgentHistory import GtAgentHistory
from service import llmService
from service.agentService.agentTurnRunner import AgentTurnRunner
from service.agentService.driver import AgentDriverConfig
from tests.base import ServiceTestCase
from tests.tokenSnapshotStub import snapshots
from util.llmApiUtil import OpenAIMessage, OpenaiApiRole

_CONFIG_PATCH = "util.configUtil.get_app_config"
_INFER_STREAM_PATCH = "service.agentService.agentTurnRunner.llmService.infer_stream"
_TOKEN_SNAPSHOT_PATCH = "service.agentService.agentTurnRunner.AgentTurnRunner._token_snapshot"

#: agent 配置里写**系统槽位**，解析后才是真模型名 —— 这样「记的是解析后的值」才可观测。
_AGENT_MODEL_SLOT = "primary@system"
_EXPECTED_RESOLVED_MODEL = "mock-model@svc"


def _mock_config():
    from util.configUtil.configTypes import (
        LlmContextConfig, LlmModelConfig, LlmProviderConfig, SettingConfig,
    )

    app_config = MagicMock()
    app_config.setting = SettingConfig(
        version="v2", language="zh-CN", workspace_root="/tmp/test_workspace",
        default_models={"primary": _EXPECTED_RESOLVED_MODEL},
        llm_providers=[LlmProviderConfig(
            name="svc", enable=True, type="openai", api_key="test-key",
            urls={"openai": "http://127.0.0.1:9999/v1/chat/completions"},
            models=[LlmModelConfig(
                name="mock-model", protocol="openai",
                context_config=LlmContextConfig(
                    compact_trigger_ratio=0.85, reserve_output_tokens=4096, context_window_tokens=32000,
                ),
            )],
        )],
    )
    return app_config


def _response_with_usage():
    message = OpenAIMessage(role=OpenaiApiRole.ASSISTANT, content="done")
    response = MagicMock()
    choice = MagicMock()
    choice.message = message
    choice.finish_reason = "stop"
    response.choices = [choice]
    usage = MagicMock()
    usage.prompt_tokens = 100
    usage.completion_tokens = 20
    usage.total_tokens = 120
    response.usage = usage
    return response


def _make_runner_and_history():
    gt_agent = GtAgent(id=1, team_id=1, name="UsageBot", role_template_id=1, model=_AGENT_MODEL_SLOT)
    runner = AgentTurnRunner(
        gt_agent=gt_agent, system_prompt="sys",
        driver_config=AgentDriverConfig(driver_type=DriverType.NATIVE),
    )
    history = MagicMock()
    history.is_infer_ready = MagicMock(return_value=True)
    history.build_infer_messages = MagicMock(return_value=[
        OpenAIMessage(role=OpenaiApiRole.USER, content="hello"),
    ])
    item = MagicMock(spec=GtAgentHistory)
    item.id = 1
    history.append_history_init_item = AsyncMock(return_value=item)
    history.finalize_history_item = AsyncMock()
    history.append_history_message = AsyncMock(return_value=item)
    runner._history = history
    runner._current_room = MagicMock()
    runner._current_room.room_id = 1
    return runner, history


def _usage_from_finalize(history: MagicMock) -> object:
    """取最后一次 `finalize_history_item(usage=...)` 的 usage。"""
    assert history.finalize_history_item.await_count >= 1, "从未落库 usage"
    return history.finalize_history_item.await_args.kwargs["usage"]


class TestUsageModelWritten(ServiceTestCase):
    @classmethod
    async def async_setup_class(cls):
        await ormService.startup(cls._get_test_db_path())

    @classmethod
    async def async_teardown_class(cls):
        await ormService.shutdown()

    async def test_success_path_records_resolved_model(self):
        runner, history = _make_runner_and_history()
        output_item = MagicMock(spec=GtAgentHistory)
        output_item.id = 1

        with (
            patch(_CONFIG_PATCH, return_value=_mock_config()),
            patch(_INFER_STREAM_PATCH, AsyncMock(return_value=llmService.InferResult.success(_response_with_usage()))),
            patch(_TOKEN_SNAPSHOT_PATCH, side_effect=snapshots(1000)),
        ):
            await runner._infer_to_item(output_item, tools=[])

        usage = _usage_from_finalize(history)
        assert usage is not None, "成功路径必须落 usage"
        assert usage.model == _EXPECTED_RESOLVED_MODEL, (
            f"usage.model 必须是解析后的模型标识（{_EXPECTED_RESOLVED_MODEL}），实际 {usage.model!r}；"
            f"若等于 {_AGENT_MODEL_SLOT!r} 说明记的是配置槽位而不是实际模型"
        )
        assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (100, 20, 120)

    async def test_failure_path_also_records_model(self):
        """推理失败（这里是 infer_stream 抛错）也要落 model —— 这一行同样消耗了 prompt token。"""
        runner, history = _make_runner_and_history()
        output_item = MagicMock(spec=GtAgentHistory)
        output_item.id = 1

        with (
            patch(_CONFIG_PATCH, return_value=_mock_config()),
            patch(_INFER_STREAM_PATCH, AsyncMock(side_effect=RuntimeError("upstream 500"))),
            patch(_TOKEN_SNAPSHOT_PATCH, side_effect=snapshots(1000)),
        ):
            with pytest.raises(RuntimeError):
                await runner._infer_to_item(output_item, tools=[])

        usage = _usage_from_finalize(history)
        assert usage is not None
        assert usage.model == _EXPECTED_RESOLVED_MODEL, (
            f"失败路径同样要记模型，实际 {usage.model!r}"
        )

    async def test_usage_json_roundtrip_keeps_model_for_stats(self):
        """`to_json()` 只输出非 None 字段：有 model 时出现在 payload 里，序列化可往返。"""
        from model.dbModel.historyUsage import HistoryUsage

        payload = HistoryUsage(prompt_tokens=1, total_tokens=1, model=_EXPECTED_RESOLVED_MODEL).to_json()
        assert payload["model"] == _EXPECTED_RESOLVED_MODEL
        # 历史行（model=None）不得凭空多个空 model 键 —— 否则统计侧会把它当成「有精确归属」
        legacy_payload = HistoryUsage(prompt_tokens=1, total_tokens=1).to_json()
        assert "model" not in legacy_payload
