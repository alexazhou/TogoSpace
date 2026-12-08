"""Agent 头像编号（#517）：写入路径的校验与「改 / 清 / 不动」三种语义。

这一组用例钉的是**产品硬线**：加头像字段不允许让存量 Agent 洗牌。所以除了「能写进去」，
更重要的是「没传这个字段时不许动它」和「清除 = NULL ≠ 0」。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from constants import AVATAR_INDEX_MAX, AVATAR_INDEX_MIN
from controller import agentController
from controller.agentController import (
    AgentModifyPropertiesRequest,
    _assert_valid_avatar_index,
)
from util.assertUtil import MakeSureException


# --------------------------------------------------------------------------- #
# 1. 范围校验
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("value", [None, AVATAR_INDEX_MIN, 57, AVATAR_INDEX_MAX])
def test_assert_valid_avatar_index_accepts_none_and_in_range(value):
    """`None`（= 清除设置）与闭区间内的整数都合法。"""
    _assert_valid_avatar_index(value)


@pytest.mark.parametrize(
    "value",
    [0, -1, AVATAR_INDEX_MAX + 1, 999, 1.5, 57.0, "57", ""],
)
def test_assert_valid_avatar_index_rejects_out_of_range_and_non_int(value):
    """越界、非整数、字符串一律拒绝：绝不允许把 404 图写进库。"""
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_index(value)  # type: ignore[arg-type]
    assert excinfo.value.error_code == "invalid_avatar_index"


@pytest.mark.parametrize("value", [True, False])
def test_assert_valid_avatar_index_rejects_bool(value):
    """`True` 是 `int` 的子类，不单独拦就会被当成 1 号头像写库。"""
    with pytest.raises(MakeSureException) as excinfo:
        _assert_valid_avatar_index(value)  # type: ignore[arg-type]
    assert excinfo.value.error_code == "invalid_avatar_index"


def test_avatar_bounds_cover_shipped_assets():
    """素材是 001–116.png；常量与目录里的张数必须对得上。"""
    from pathlib import Path

    avatars_dir = Path(__file__).resolve().parents[3] / "frontend" / "public" / "avatars"
    files = sorted(avatars_dir.glob("*.png"))
    assert AVATAR_INDEX_MIN == 1
    assert len(files) == AVATAR_INDEX_MAX, f"素材张数 {len(files)} != AVATAR_INDEX_MAX {AVATAR_INDEX_MAX}"


# --------------------------------------------------------------------------- #
# 2. 请求模型的「缺席 / 传 null」区分
# --------------------------------------------------------------------------- #

def test_request_distinguishes_absent_from_explicit_null():
    """后端靠 `model_fields_set` 区分「不改」与「清空」，这是既有的三字段同款语义。"""
    absent = AgentModifyPropertiesRequest()
    assert "avatar_index" not in absent.model_fields_set

    cleared = AgentModifyPropertiesRequest(avatar_index=None)
    assert "avatar_index" in cleared.model_fields_set

    changed = AgentModifyPropertiesRequest(avatar_index=57)
    assert "avatar_index" in changed.model_fields_set


# --------------------------------------------------------------------------- #
# 3. handler：写入 / 清除 / 不动
# --------------------------------------------------------------------------- #

def _make_handler(payload: dict) -> tuple[object, list]:
    handler = object.__new__(agentController.AgentModifyPropertiesHandler)
    handler.request = SimpleNamespace(body=__import__("json").dumps(payload))
    captured: list = []
    handler.return_json = captured.append
    return handler, captured


async def _run_post(monkeypatch, payload: dict, *, existing_avatar: int | None):
    agent = SimpleNamespace(
        id=5,
        name="Alice",
        model="",
        allow_tools=None,
        allow_skills=None,
        avatar_index=existing_avatar,
    )
    monkeypatch.setattr(
        agentController.gtAgentManager,
        "get_agent_by_id",
        AsyncMock(return_value=agent),
    )
    saved: list = []
    monkeypatch.setattr(
        agentController.gtAgentManager,
        "save_agent",
        AsyncMock(side_effect=lambda a: saved.append(a)),
    )
    monkeypatch.setattr(agentController.agentService, "hot_reload_agent", AsyncMock())
    monkeypatch.setattr(
        agentController.agentService,
        "get_agent_detail_info",
        AsyncMock(return_value={"ok": True}),
    )

    handler, captured = _make_handler(payload)
    await handler.post("5")
    return agent, saved, captured


async def test_handler_writes_avatar_index(monkeypatch):
    agent, saved, captured = await _run_post(monkeypatch, {"avatar_index": 57}, existing_avatar=None)
    assert agent.avatar_index == 57
    assert len(saved) == 1
    assert captured == [{"ok": True}]


async def test_handler_clears_avatar_index_with_null(monkeypatch):
    """显式 null 必须落成 NULL（回到哈希），不是 0。"""
    agent, saved, _ = await _run_post(monkeypatch, {"avatar_index": None}, existing_avatar=57)
    assert agent.avatar_index is None
    assert len(saved) == 1


async def test_handler_keeps_existing_avatar_when_field_absent(monkeypatch):
    """只改模型的请求不许顺手把头像抹掉 —— 这是「存量不洗牌」的关键一条。"""
    agent, saved, _ = await _run_post(monkeypatch, {"model": "gpt-x"}, existing_avatar=57)
    assert agent.avatar_index == 57
    assert agent.model == "gpt-x"
    assert len(saved) == 1


async def test_handler_rejects_invalid_avatar_index_without_saving(monkeypatch):
    with pytest.raises(MakeSureException) as excinfo:
        await _run_post(monkeypatch, {"avatar_index": 999}, existing_avatar=57)
    assert excinfo.value.error_code == "invalid_avatar_index"
