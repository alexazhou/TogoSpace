from __future__ import annotations

import logging
import re
from datetime import datetime

import service.deptService as deptService
import service.skillService as skillService
from constants import EVENT_CONTENT_MAX_CHARS, EVENT_TRUNCATED_SUFFIX, TaskStatus
from dal.db import gtAgentManager
from model.dbModel.gtRoomMessage import GtRoomMessage
from service.agentService.promptRenderer import render_prompt
from service.agentService.prompts import TURN_CONTEXT_SUFFIX
from util import configUtil

logger = logging.getLogger(__name__)


def _format_attachment_line(attachment: dict) -> str:
    """单条附件提示行（契约 step2 §2.3-2，格式逐字固定，前端/文档/test 都按它断言）。"""
    return (
        f'[附件: resource_id={attachment.get("resource_id")}, '
        f'filename="{attachment.get("filename")}", '
        f'mime_type="{attachment.get("mime_type")}"]'
    )


def render_message_content(content: str, attachments: list[dict] | None) -> str:
    """把附件提示拼进**渲染输出**，不碰 `msg.content`（#526，契约硬要求）。

    为什么在渲染层拼而不是在消息里存一份拼好的文本：`content` 是用户原始输入，
    一旦把附件提示写进去，前端展示、搜索结果、消息去重全都会被这行提示污染；
    而 Agent 需要的只是「这条消息带着哪些资源」，那是渲染期的事。

    纯图片消息（`content` 为空）渲染后只有附件行 —— 发送者与时间在 YAML 的
    `sender` / `sendTime` 字段里，不会因为正文为空而丢上下文。
    """
    lines = [_format_attachment_line(item) for item in (attachments or [])]
    if not lines:
        return content
    body = content or ""
    return "\n".join([body, *lines]) if body else "\n".join(lines)


def build_turn_begin_prompt(room_name: str, messages: list[tuple]) -> str:
    """构建 turn begin prompt，使用 YAML 格式。

    Args:
        room_name: 房间名称
        messages: 消息列表，每项为 `(sender, content, send_time)`；带附件时可为
            `(sender, content, send_time, attachments)`（`attachments` 为
            `[{resource_id, filename, mime_type}]`，由渲染层拼成 `[附件: ...]` 行）。
    """
    msg_data = []
    for item in messages:
        sender, content, send_time, *rest = item
        attachments = rest[0] if rest else None
        msg_data.append({
            "sender": sender,
            "sendTime": _format_time(send_time),
            "content": render_message_content(content, attachments),
        })
    return render_prompt(
        "turn_begin.j2",
        room_name=room_name,
        messages=msg_data,
        turn_context_suffix=TURN_CONTEXT_SUFFIX,
    )


def build_turn_begin_prompt_from_messages(
    room_name: str,
    messages: list[GtRoomMessage],
    exclude_agent_id: int,
) -> str:
    """从消息列表构建 turn begin prompt，自动过滤自己的消息。"""
    filtered_messages: list[tuple] = []
    for msg in messages:
        if msg.sender_id == exclude_agent_id:
            continue
        filtered_messages.append((msg.sender_display_name, msg.content, msg.send_time, msg.attachments))
    return build_turn_begin_prompt(room_name, filtered_messages)


def build_turn_update_prompt(
    room_name: str,
    messages: list[GtRoomMessage],
    exclude_agent_id: int,
) -> str:
    """构建 turn update prompt（运行中补充消息），不含 ROOM_TURN_BEGIN 语义，自动过滤自己的消息。

    Args:
        room_name: 房间名称
        messages: 消息列表
        exclude_agent_id: 需要过滤掉的 agent_id（通常为当前 Agent 自己）
    """
    filtered = [
        {
            "sender": msg.sender_display_name,
            "sendTime": _format_time(msg.send_time),
            "content": render_message_content(msg.content, msg.attachments),
        }
        for msg in messages
        if msg.sender_id != exclude_agent_id
    ]
    return render_prompt("turn_update.j2", room_name=room_name, messages=filtered)


def build_compact_instruction(max_tokens: int) -> str:
    return render_prompt("compact.j2", max_tokens=max_tokens)


def build_compact_resume_prompt(summary: str) -> str:
    return render_prompt("compact_resume.j2", summary=summary.strip())


def format_task_event_content(content: str, max_chars: int = EVENT_CONTENT_MAX_CHARS) -> str:
    """把事件内容压成单行并按共享上限截断（超出部分丢弃并加省略标记）。"""
    text = re.sub(r"\s+", " ", content or "").strip()
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + EVENT_TRUNCATED_SUFFIX


def _status_text(status: TaskStatus | str | None) -> str | None:
    """状态枚举 / 字符串 → 展示用字符串（None 原样返回）。"""
    if status is None:
        return None
    return status.value if isinstance(status, TaskStatus) else str(status)


def _format_time(value: datetime | None) -> str:
    """时间（应用本地时区）格式化为 YYYY-MM-DD HH:MM:SS。"""
    if value is None:
        return ""
    if value.tzinfo is not None:
        value = value.astimezone()
    return value.strftime("%Y-%m-%d %H:%M:%S")


def build_task_event_line(
    *,
    actor_name: str,
    from_status: TaskStatus | str | None,
    to_status: TaskStatus | str | None,
    content: str,
    created_at: datetime | None = None,
) -> str:
    """把一条任务事件渲染成注入通知的单行文本。

    - 流转事件：``- 2026-10-26 02:41:35 REVIEWING→IN_PROGRESS（李哥）：打回原因``
    - 评论事件：``- 2026-10-26 02:41:12 评论（李哥）：备注内容``
    - 创建事件：``- 2026-10-26 02:44:03 创建为 TODO（系统）``

    内容先压成单行（换行 / 连续空白折叠为一个空格），再按 ``EVENT_CONTENT_MAX_CHARS``
    截断；内容为空时不追加冒号与正文。
    """
    from_text = _status_text(from_status)
    to_text = _status_text(to_status)
    if to_text is None:
        action = "评论"
    elif from_text is None:
        action = f"创建为 {to_text}"
    else:
        action = f"{from_text}→{to_text}"

    return render_prompt(
        "task_event_line.j2",
        time_text=_format_time(created_at),
        action=action,
        actor_name=actor_name,
        body=format_task_event_content(content),
    )


def build_task_turn_prompt(
    task_id: int,
    title: str,
    description: str,
    status_value: str,
    *,
    current_stage: int = 0,
    total_stages: int = 0,
    stage_label: str = "",
    node_type: str | None = None,
    prev_stages: list[dict] | None = None,
    can_cancel: bool = False,
    latest_event: str | list[str] | None = None,
) -> str:
    """构建协作任务（TODO_TASK）turn 的用户提示文本（单棒接力口径，单一模板）。

    执行棒与审核棒共用 `task_turn.j2`：正向完成一律 `action="advance"`，
    「交棒 / 结单」只体现在文案上（`is_last_stage`）；是否出现打回指引只看
    `current_stage > 0`（首棒无前序节点可打回）。不再有 `has_reviewer` 分支——
    多段执行链的 `reviewer_id` 本来就是 `None`，按它分支会误导首棒直接结单。

    Args:
        task_id: 协作任务 ID。注入通知是为了让 Agent 直接调用 `update_task` /
            `get_task_detail`，不必先 `list_tasks` 反查自己的任务。
        current_stage: 当前棒次（0 起）。由调用方从 `agent_task.current_stage` 取。
        total_stages: 节点链总长。**0 = 未知**（节点链没读到）：此时不判断「是否最后一棒」，
            文案改成中性说法——`advance` 本身就知道该交棒还是结单，通知不该替它猜。
        stage_label: 当前节点的展示名（节点 `name`，空则整行不渲染）。
        node_type: `"EXECUTION"` / `"REVIEW"`，只用于「执行 / 审核」与收尾措辞。
        prev_stages: 前序节点简表 `[{"index", "owner_name", "node_label"}]`，空则不渲染。
        can_cancel: 收件人是否有权取消。判据在 `taskService.can_cancel`（认领后仅当前
            持棒人、认领前仅创建人），调用方 await 后传入——不给必然被拒的指令。
        latest_event: 最近事件文本（单条或列表）。传 None 或空时整段不出现「最近事件」。
    """
    if isinstance(latest_event, str):
        events = [latest_event.strip()] if latest_event.strip() else []
    elif isinstance(latest_event, list):
        events = [e.strip() for e in latest_event if e and e.strip()]
    else:
        events = []

    stage_index = max(0, int(current_stage or 0))
    stage_total = int(total_stages or 0)
    # `total_stages == 0` 表示节点链未知：判断不了「是否最后一棒」，交给模板走中性文案。
    is_last_stage = None if stage_total <= 0 else stage_index >= stage_total - 1

    return render_prompt(
        "task_turn.j2",
        task_id=task_id,
        title=title,
        description=description,
        status_value=status_value,
        current_stage=stage_index,
        total_stages=stage_total,
        stage_label=stage_label,
        node_type=node_type,
        node_label="审核" if node_type == "REVIEW" else "执行",
        prev_stages=prev_stages or [],
        is_last_stage=is_last_stage,
        can_cancel=can_cancel,
        events=events,
        max_chars=EVENT_CONTENT_MAX_CHARS,
    )


async def _build_dept_context(team_id: int, agent_name: str, agent_id: int | None = None) -> list[dict] | str:
    """获取 Agent 所在部门结构。未 mock 时返回结构化字典列表，由模板用 to_yaml 序列化。"""
    if agent_id is None:
        gt_agent = await gtAgentManager.get_agent(team_id, agent_name)
        assert gt_agent is not None, f"agent not found: team_id={team_id}, agent_name={agent_name}"
        agent_id = gt_agent.id

    agent_depts = await deptService.get_agent_depts(team_id, agent_id)
    if not agent_depts:
        return []

    gt_agents = await gtAgentManager.get_team_all_agents(team_id)
    agent_names = {m.id: m.name for m in gt_agents}

    entries = []
    for dept, path in agent_depts:
        is_manager = dept.manager_id == agent_id
        entry: dict = {
            "部门": path,
            "你在部门中的角色": "主管" if is_manager else "成员",
        }
        if dept.responsibility:
            entry["部门职责"] = dept.responsibility
        if not is_manager and dept.manager_id in agent_names:
            entry["本部门主管"] = f"{agent_names[dept.manager_id]}（ID：{dept.manager_id}）"
        others = [agent_names[mid] for mid in dept.agent_ids if mid in agent_names and mid != agent_id]
        if others:
            entry["部门中其他成员"] = others
        entries.append(entry)
    return entries


async def build_agent_system_prompt(
    team_id: int,
    agent_id: int,
    agent_name: str,
    agent_display_name: str,
    template_name: str,
    template_display_name: str,
    template_soul: str,
    workdir: str,
    shared_workdir: str | None = None,
    is_root_leader: bool = False,
    allow_skills: list[str] | None = None,
    base_prompt_tmpl: str | None = None,
    identity_prompt_tmpl: str | None = None,
    system_prompt_tmpl: str | None = None,
) -> str:
    """构建 Agent 系统级提示词（System Prompt）。

    纯数据装配层：拉取部门组织数据与已授权技能，统一委托给 system_prompt.j2 模板渲染。
    """
    dept_entries: list[dict] = []
    dept_context: str = ""
    if team_id > 0:
        try:
            res = await _build_dept_context(team_id, agent_name, agent_id=agent_id)
        except TypeError:
            res = await _build_dept_context(team_id, agent_name)

        if isinstance(res, list):
            dept_entries = res
        elif isinstance(res, str):
            dept_context = res

    skills_to_show = []
    if allow_skills is None:
        skills_to_show = skillService.get_all_skills()
    elif allow_skills:
        skills_to_show = [skillService.get_skill(name) for name in allow_skills]
        skills_to_show = [s for s in skills_to_show if s is not None]

    # 兼容测试传入的自定义模板（未传入时完全由模板原生渲染）
    custom_identity = ""
    if identity_prompt_tmpl:
        custom_identity = identity_prompt_tmpl.format(
            agent_id=agent_id,
            agent_name=agent_display_name,
            template_name=template_display_name,
            dept_context=dept_context,
            template_soul=template_soul,
        ).strip()

    custom_base_prompt = ""
    if base_prompt_tmpl and base_prompt_tmpl.strip():
        custom_base_prompt = base_prompt_tmpl.strip()

    is_leader = is_root_leader or any(entry.get("你在部门中的角色") == "主管" for entry in dept_entries)

    # 星标记忆快照：只有真正归属某个团队/Agent 时才拉（`team_id > 0 and agent_id > 0`），
    # 否则（如系统级 / 测试构造）保持不注入，模板里 `starred_memories` 为空即整段不渲染。
    starred_memories: list = []
    if team_id > 0 and agent_id > 0:
        try:
            import service.memoryService as memoryService

            starred_memories = await memoryService.get_starred_memories(team_id, agent_id)
        except Exception:
            # 记忆是增强能力：读失败不能拖垮整个 Agent 启动（Agent 起不来比少一段提示词严重得多）。
            logger.warning(
                "拉取星标记忆失败，本次不注入记忆快照: team_id=%d, agent_id=%d",
                team_id, agent_id, exc_info=True,
            )
            starred_memories = []

    return render_prompt(
        "system_prompt.j2",
        base_prompt=custom_base_prompt,
        identity_prompt=custom_identity,
        language=configUtil.get_language(),
        agent_id=agent_id,
        agent_name=agent_display_name,
        template_name=template_display_name,
        dept_entries=dept_entries,
        dept_context=dept_context,
        template_soul=template_soul,
        workdir=workdir,
        shared_workdir=shared_workdir,
        is_leader=is_leader,
        is_root_leader=is_root_leader,
        skills=skills_to_show,
        starred_memories=starred_memories,
    )
