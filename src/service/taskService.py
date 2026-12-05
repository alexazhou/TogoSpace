"""协作任务管理服务。

负责任务的创建、状态流转、权限校验和查询逻辑。
"""

from __future__ import annotations

import asyncio
import logging
from typing import NamedTuple, Optional, Sequence, Union

from constants import (
    EVENT_CONTENT_MAX_CHARS,
    EVENT_TRUNCATED_SUFFIX,
    MAX_TASK_STAGES,
    EmployStatus,
    SpecialAgent,
    StageNodeType,
    StageStatus,
    TaskEventAction,
    TaskPriority,
    TaskStatus,
)
from dal.db import (
    gtAgentManager,
    gtAgentTaskManager,
    gtAgentTaskEventManager,
    gtAgentTaskStageManager,
)
from model.dbModel.base import atomic
from model.dbModel.gtAgentTask import GtAgentTask
from model.dbModel.gtAgentTaskStage import GtAgentTaskStage
import toolResult
from exception import TogoException
from service import deptService

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 「是否已认领」——全仓唯一判定（零 Migrate 口径）
# ---------------------------------------------------------------------------

async def _is_claimed(task: GtAgentTask, stages: list) -> bool:
    """**当前这一棒**是否已被认领（`stages[cursor] == ACTIVE`）。**全仓唯一判定入口**。

    ⚠️ **判的是「当前棒是否被认领」；与 `_claimed_from_stages()`（判「任务是否曾开工」，供依赖
    闸门用）是两个不同问题，不要合并。** 在「审核节点 `READY`、未认领」这个窗口里两者答案
    本来就不同（当前棒未认领，但任务早开工了），合并任何一个都会造成权限或闸门错误。

    5 处消费点（`can_cancel`、`_apply_stage_update`、`hold` / `resume` / `cancel` 权限裁定、
    `agentTurnRunner` 注入模板的 `can_cancel`）必须同源调用本函数；任何一处再写
    `task.status not in (PENDING, TODO)` 都会与这里漂移（那正是 Bug ④ 的成因）。

    **只看节点链、不看顶层状态，也不看游标是否越过首棒**（#459 定稿口径，小马哥 03:45）：

    - 当前节点 `ACTIVE` ⇒ 这一棒已认领；`READY` / `WAITING` ⇒ 未认领；
    - **不用 `cursor > 0` 作近似**：那是拿「任务开工过」当「当前棒被认领」用，一旦引入
      `READY` 这个「轮到但未开工」态，近似就失真——交棒未认领期间创建人会失去取消权
      （权限漂到审核人），而任务单要求的是「创建人保权」。

    为什么必须删掉 status 分支：审核节点「轮到但未认领」（`READY`）与「已认领」（`ACTIVE`）
    在 #466 之后虽已有两个顶层状态（`WAIT_REVIEW` / `REVIEWING`）可区分，但状态列是**物化
    缓存**、可能落后于节点表；权限判定必须读真值来源（节点状态），不能反推。

    顶层状态仍是闸门语义（`CANCELLED` / `ON_HOLD`）的唯一载体——那两个推不出来，由调用方
    先用 `task.status` 各自挡掉（`can_cancel` / `_apply_task_action` 都是这么做的）。

    `stages` 为空（节点链缺失，纯防御路径）时按「已认领」返回：不给未验证的放权。

    仍然是 `async`：调用方签名不变，但函数体内已无 IO。
    """
    if not stages:
        return True
    cursor = _effective_cursor(task, stages)
    return _stage_field(stages[cursor], "stage_status") == StageStatus.ACTIVE


async def can_cancel(task: GtAgentTask, caller_id: int) -> bool:
    """caller 是否有权取消该任务（`action="cancel"`）—— 与执行侧同源 `_is_claimed`。

    - **认领之前**（含「创建即搁置且从未开工」）：仅创建人；
    - **认领之后**：仅当前持棒人——由 `_holder_of` 判定：主表 `current_owner_id` 优先，缺失时
      取纠偏后的当前节点 `owner_id`。

    本函数是 **async**：与调用方同签名（`_load_stages` 要读阶段表），#444 之后
    `_is_claimed` 已不再查事件表。
    """
    if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        return False
    stages = await _load_stages(task)
    if not await _is_claimed(task, stages):
        return caller_id == task.creator_id
    return caller_id == _holder_of(task, stages)


# ---------------------------------------------------------------------------
# v3 单棒接力：节点链读取与状态映射
# ---------------------------------------------------------------------------

def _resolve_status_for_stage(node_type: StageNodeType) -> TaskStatus:
    """**已认领**（节点 `ACTIVE`）时：节点类型 → 顶层状态。

    `EXECUTION → IN_PROGRESS`、`REVIEW → REVIEWING`（验收中）。
    未认领的 `REVIEW` 节点（`READY`）**不走这里**，见 `_status_from_stages`（#466）。
    """
    return TaskStatus.REVIEWING if node_type == StageNodeType.REVIEW else TaskStatus.IN_PROGRESS


def _stage_field(stage, key: str, default=None):
    """节点字段兼容读取：ORM 对象与 dict（测试夹具造数）统一成同一套访问方式。"""
    if isinstance(stage, dict):
        return stage.get(key, default)
    return getattr(stage, key, default)


async def _load_stages(task: GtAgentTask) -> list:
    """读取任务节点链（按 `stage_index` 升序）——**节点链是唯一真值，缺失即失败**。

    #459（Operator 03:00 决定）：删掉「按 v2 字段合成节点链」的兜底。理由：那段合成
    本质是「用顶层状态反推节点链」，正是本单要修的病根；留着它就等于在代码里保留第二套
    判定口径，且合成出来的链会**又慢又可能错**地参与权限与状态计算。

    缺链只可能是「`0022` 之后新增、但节点行没写成功的异常行」（SQL 直插主表 / 造数夹具）：
    `0022` 已给全部历史任务插过节点行，现网缺链任务 **0 条**。这种行必须**显式失败**，
    让人看见并修数据，而不是拿到一条编出来的链继续算。

    失败形态是抛 `TogoException(error_code="task_stage_missing")`：工具层有统一兜底
    （`funcToolService/core.run_tool_call` 的 `except Exception`）把它转成带 `error_code`
    的错误回执，Agent/Operator 当场能看到，不会静默。

    返回元素一律是 `GtAgentTaskStage`，下游统一用 `_stage_field()` 访问（保留 dict 兼容，
    测试夹具可直接给 dict 链）。
    """
    stages = await gtAgentTaskStageManager.get_stages_by_task(task.id)
    if stages:
        return list(stages)
    task_id = getattr(task, "id", None)
    logger.error(
        "任务节点链缺失（agent_task_stages 无记录），拒绝按编造的链继续计算：task_id=%s, status=%s",
        task_id, getattr(task, "status", None),
    )
    raise TogoException(
        f"任务 #{task_id} 的节点链缺失（agent_task_stages 无记录），无法判定状态与权限；"
        "请检查该任务是否绕过 create_task 写入了主表",
        error_code="task_stage_missing",
    )


def _stages_payload(stages: list, names: dict[int, str] | None = None) -> list[dict]:
    """节点链 → 面向工具/前端的 dict 列表（含 `owner_name`）。"""
    names = names or {}
    payload: list[dict] = []
    for stage in stages:
        node_type = _stage_field(stage, "node_type")
        stage_status = _stage_field(stage, "stage_status")
        owner_id = _stage_field(stage, "owner_id")
        payload.append({
            "stage_index": _stage_field(stage, "stage_index"),
            "node_type": node_type.value if isinstance(node_type, StageNodeType) else node_type,
            "name": _stage_field(stage, "name", "") or "",
            "owner_id": owner_id,
            "owner_name": names.get(owner_id, f"Agent#{owner_id}") if owner_id is not None else None,
            "stage_status": stage_status.value if isinstance(stage_status, StageStatus) else stage_status,
        })
    return payload


def _effective_cursor(task: GtAgentTask, stages: list) -> int:
    """有效游标：主表 `current_stage` 为主，**并用顶层状态纠偏**。

    为什么要纠偏：`current_stage` 是 v3 新增列，迁移会把存量 `REVIEWING` 行回填成
    1，但「直接用 SQL 插入的测试夹具 / 手工修过的行」可能状态已是 `REVIEWING` /
    `WAIT_REVIEW` 而游标仍是 0。这种行若按游标推进，会在末节点判定上误判「后面还有节点」
    （明明只有 1 个审核节点却说过不去）。
    纠偏只在「状态与当前节点类型明显矛盾」时生效，正常路径一律以游标为准。
    """
    if not stages:
        return 0
    cursor = max(0, min(task.current_stage or 0, len(stages) - 1))
    node_type = _stage_field(stages[cursor], "node_type")
    if task.status in (TaskStatus.WAIT_REVIEW, TaskStatus.REVIEWING) and node_type != StageNodeType.REVIEW:
        review_indexes = [
            index for index, stage in enumerate(stages)
            if _stage_field(stage, "node_type") == StageNodeType.REVIEW
        ]
        if review_indexes:
            cursor = review_indexes[0]
    return cursor


# ---------------------------------------------------------------------------
# 顶层 TaskStatus 的派生与**唯一写入点**（#444）
# ---------------------------------------------------------------------------

def _cursor_from_stages(stages: list) -> int:
    """链位置：**第一个非 `APPROVED`** 节点的下标（全链通过时返回最后一个下标）。

    与 `_effective_cursor` 的分工：本函数只看节点状态、不看主表状态，因此可以安全地
    在「正在计算要写回的状态」时使用——不会与要写的结果互相依赖（避免循环）。
    """
    if not stages:
        return 0
    for index, stage in enumerate(stages):
        if _stage_field(stage, "stage_status") != StageStatus.APPROVED:
            return index
    return len(stages) - 1


def _status_from_stages(stages: list) -> TaskStatus:
    """只看节点链得出「完成 / 链位置」这一段的状态（`cancelled` / `hold` / 依赖由调用方先判）。

    - 全链 `APPROVED` ⇒ `DONE`；
    - 当前节点 `ACTIVE`（已认领）⇒ 按节点类型 `IN_PROGRESS` / `REVIEWING`（验收中）；
    - 当前节点 `READY` 且是 **REVIEW** ⇒ `WAIT_REVIEW`（**待验收**：棒已交到审核人手上、
      但还没认领；#466 拆分后不再与「验收中」共用一个值——那正是「认领验收时时间线显示
      『待验收 → 待验收』」的根因）；`EXECUTION` 的 `READY` 仍为 `TODO`，二者必须对照；
    - 当前节点 `READY`(EXECUTION) / `WAITING`（轮到未开工 / 还没轮到）⇒ `TODO`。
    """
    if not stages:
        return TaskStatus.TODO
    if all(_stage_field(stage, "stage_status") == StageStatus.APPROVED for stage in stages):
        return TaskStatus.DONE
    cursor = _cursor_from_stages(stages)
    stage_status = _stage_field(stages[cursor], "stage_status")
    node_type = _stage_field(stages[cursor], "node_type")
    if stage_status == StageStatus.ACTIVE:
        return _resolve_status_for_stage(node_type)
    if stage_status == StageStatus.READY and node_type == StageNodeType.REVIEW:
        return TaskStatus.WAIT_REVIEW
    return TaskStatus.TODO


def _claimed_from_stages(stages: list) -> bool:
    """**任务是否曾开工**（当前节点 `ACTIVE`，或游标已越过首棒）——只给依赖闸门用。

    ⚠️ 判的是「任务开工过没有」，**不是**「当前这一棒是否被认领」；后者见
    `_is_claimed()`。在「审核节点 `READY`、未认领」这个窗口里**两者答案可以不同**
    （本函数 `True`、`_is_claimed()` `False`），不要合并。

    为什么这里必须保留 `cursor > 0 ⇒ True`：依赖闸门（`_derive_task_status`）的语义是
    「已经有棒传过手的任务，不许被新加的未完成依赖打回 `PENDING`」。交棒本身就证明开工过，
    与「当前棒有没有人认领」无关——若这里也改成只看当前节点，在途任务会被依赖变更打回待办。
    """
    if not stages:
        return False
    cursor = _cursor_from_stages(stages)
    if cursor > 0:
        return True
    return _stage_field(stages[cursor], "stage_status") == StageStatus.ACTIVE


def _derive_task_status(
    task: GtAgentTask,
    stages: list,
    *,
    hold: bool = False,
    cancelled: bool = False,
    unfinished_deps: Sequence[int] = (),
) -> TaskStatus:
    """节点状态 → 顶层 `TaskStatus`（**唯一派生口径**，纯函数、不读库）。

    判定顺序固定为 `cancelled → hold → 依赖 → 链位置 → 完成`，**不可调换**：若把「依赖」
    提到「hold」之前判，会出现「任务正挂起、依赖刚好满足、状态跳成 TODO」，暂停语义被
    依赖进度覆盖（文档 §3 的反例）。

    依赖闸门**只拦未开工的任务**：已经在途（当前节点 `ACTIVE` / 游标已越过首棒）的任务
    补加未完成依赖时状态保持不变（设计文档 §3 判定序：依赖在 `hold` 之后、链位置之前，
    但不得覆盖「已开工」这一既成事实），否则会出现在途任务被依赖变更打回 `PENDING` 的
    回归——判据见 `test_derive_status_dep_gate_does_not_demote_claimed_task`。
    """
    if cancelled:
        return TaskStatus.CANCELLED
    if hold:
        return TaskStatus.ON_HOLD
    if unfinished_deps and not _claimed_from_stages(stages):
        return TaskStatus.PENDING
    return _status_from_stages(stages)


def _stages_after(stages: list, updates: dict[int, StageStatus] | None) -> list[dict]:
    """把 `{index: 新节点状态}` 应用到链上，返回**只读视图**（不碰 ORM 对象）。

    派生状态必须在「动作完成之后」的链上看，否则算的是旧状态。
    """
    if not updates:
        return [
            {"stage_index": index,
             "node_type": _stage_field(stage, "node_type"),
             "stage_status": _stage_field(stage, "stage_status")}
            for index, stage in enumerate(stages)
        ]
    return [
        {"stage_index": index,
         "node_type": _stage_field(stage, "node_type"),
         "stage_status": updates.get(index, _stage_field(stage, "stage_status"))}
        for index, stage in enumerate(stages)
    ]


async def _sync_task_status(
    task: GtAgentTask,
    stages: list,
    *,
    hold: bool = False,
    cancelled: bool = False,
) -> TaskStatus:
    """**唯一的顶层状态写入点**：由节点状态单向计算后写回物化缓存列。

    约定：任何地方要改 `task.status` 都必须经过这里（机检判据
    `tests/unit/service/test_task_status_single_writer.py` 扫源码，禁止第二处赋值）。
    「依赖」在判定顺序里排在「链位置」之前，所以是否满足由本函数自己查，调用方无法漏判。

    `hold` / `cancelled` 是**外部闸门**（时间维 / 终止维），推不出来，只能由动作显式传入：
    本单按口径不拆独立字段，`ON_HOLD` / `CANCELLED` 仍只存在于顶层状态列。
    """
    unfinished: Sequence[int] = ()
    if not (hold or cancelled):
        unfinished = await _unfinished_dependencies(task)
    status = _derive_task_status(
        task, stages, hold=hold, cancelled=cancelled, unfinished_deps=unfinished,
    )
    task.status = status
    return status


def _ready_updates(stages: list, cursor: int) -> dict[int, StageStatus]:
    """把当前节点写成 `READY`（轮到、未认领）。

    调用点都是「这个节点现在轮到、且可以认领」的语境（建单 / 交棒 / 依赖放行 / 未认领恢复），
    因此节点原来是 `WAITING`（还没轮到）还是 `ACTIVE`（`0022` 存量回填的歧义值）都一并
    改写成 `READY`——`ACTIVE` 在存量行上并不能证明「已认领」，而这些路径**能证明未认领**
    （顶层状态是 `PENDING` / `TODO` / 未认领的 `ON_HOLD`）。已 `APPROVED` 的节点不动。
    """
    if not stages or cursor < 0 or cursor >= len(stages):
        return {}
    if _stage_field(stages[cursor], "stage_status") == StageStatus.APPROVED:
        return {}
    return {cursor: StageStatus.READY}


def _claim_plan(stages: list, cursor: int) -> dict:
    """认领动作的写库计划（`claim` 两条入口共用，避免两处各写一遍）。

    「认领」= 当前节点 `READY → ACTIVE` + 游标/持棒人落位；目标状态由派生得出
    （`EXECUTION → IN_PROGRESS`、`REVIEW → REVIEWING`）。
    """
    return {
        "action_type": TaskEventAction.CLAIM,
        "from_stage": cursor,
        "to_stage": cursor,
        "stage_updates": {cursor: StageStatus.ACTIVE},
        "current_stage": cursor,
        "current_owner_id": _stage_field(stages[cursor], "owner_id"),
        "reviewer_id": _compat_reviewer_for(stages, cursor),
        "sync_reviewer": True,
    }


def _holder_of(task: GtAgentTask, stages: list) -> int:
    """当前持棒人：主表 `current_owner_id` 优先，缺失时取（纠偏后的）当前节点 owner。"""
    if task.current_owner_id is not None:
        return task.current_owner_id
    index = _effective_cursor(task, stages)
    return _stage_field(stages[index], "owner_id")


def _is_holder(task: GtAgentTask, stages: list, caller_id: int) -> bool:
    """「谁拿棒谁说话」：caller 是否为当前持棒人（v2 的 assignee/reviewer 判定被它统一）。"""
    return _holder_of(task, stages) == caller_id


def _review_nodes(stages: list) -> list:
    """链上所有 `REVIEW` 节点（按序号升序）。"""
    return [s for s in stages if _stage_field(s, "node_type") == StageNodeType.REVIEW]


def _default_node_type(position: int, first_is_execution: bool) -> StageNodeType:
    """简写节点的默认类型：`create_task` 的第 1 项是首棒（EXECUTION），其余一律 REVIEW。"""
    return StageNodeType.EXECUTION if (first_is_execution and position == 1) else StageNodeType.REVIEW


def _normalize_stage_specs(stages, *, first_is_execution: bool = False) -> tuple[list[dict], dict | None]:
    """把 `stages` 参数归一成 `[{owner_id, node_type, name}]`；不合法时返回错误回执。

    接受两种写法（step1 §5.1）：`{"owner_id": 7, "node_type": "REVIEW", "name": "组长初审"}`
    与简写整数 `7`（等价于 `REVIEW` 节点）。**整数简写默认 REVIEW** 而不是 EXECUTION：
    多级协作的常见目的是「加把关」，默认可删的执行节点等于默认可绕过审核。

    `first_is_execution=True` 只给 `create_task` 用：那里数组第 1 项是首棒，
    整数/缺省 `node_type` 必须解释成 `EXECUTION`（设计 §2.1 形态 A）。
    """
    if stages is None:
        return [], None
    if not isinstance(stages, (list, tuple)):
        return [], {
            "success": False,
            "message": f"stages 必须是数组（当前 {type(stages).__name__}），每项为 owner_id 整数或 {{owner_id, node_type?, name?}}",
            "error_code": "invalid_stages",
        }

    normalized: list[dict] = []
    for position, raw in enumerate(stages, start=1):
        if isinstance(raw, bool):
            return [], {
                "success": False,
                "message": f"stages 第 {position} 项非法：布尔值不是 owner_id",
                "error_code": "invalid_stages",
            }
        if isinstance(raw, int):
            default_type = _default_node_type(position, first_is_execution)
            normalized.append({"owner_id": raw, "node_type": default_type, "name": ""})
            continue
        if isinstance(raw, dict):
            owner_id = raw.get("owner_id")
            if isinstance(owner_id, bool) or not isinstance(owner_id, int):
                return [], {
                    "success": False,
                    "message": f"stages 第 {position} 项缺少合法的 owner_id（收到 {owner_id!r}）",
                    "error_code": "invalid_stages",
                }
            raw_type = raw.get("node_type")
            node_type = _default_node_type(position, first_is_execution) if raw_type is None else StageNodeType.value_of(str(raw_type))
            if node_type is None:
                return [], {
                    "success": False,
                    "message": f"stages 第 {position} 项的 node_type 非法：{raw_type!r}，有效值为 EXECUTION / REVIEW",
                    "error_code": "invalid_stages",
                }
            normalized.append({"owner_id": owner_id, "node_type": node_type, "name": str(raw.get("name") or "")})
            continue
        return [], {
            "success": False,
            "message": f"stages 第 {position} 项类型非法：{type(raw).__name__}，只接受整数或对象",
            "error_code": "invalid_stages",
        }
    return normalized, None


async def _validate_stage_owners(team_id: int, creator_id: int, owner_ids: list[int]) -> dict | None:
    """校验后续节点负责人：本团队有效成员且在职（离职者接管节点 = 制造死锁）。

    创建人自己免查（`get_team_agents_by_ids` 不含调用者缓存时的边界）。
    """
    candidates = [oid for oid in dict.fromkeys(owner_ids) if oid != creator_id]
    if not candidates:
        return None
    agents = await gtAgentManager.get_team_agents_by_ids(team_id, candidates)
    found = {a.id: a for a in agents if a.team_id == team_id}
    for owner_id in candidates:
        agent = found.get(owner_id)
        if agent is None:
            return {
                "success": False,
                "message": f"节点负责人必须是本团队成员：agent_id={owner_id} 不存在或不属于当前团队",
                "error_code": "invalid_stage_owner",
            }
        if agent.employ_status == EmployStatus.OFF_BOARD:
            return {
                "success": False,
                "message": f"节点负责人必须是在职成员：agent_id={owner_id} 已离职",
                "error_code": "invalid_stage_owner",
            }
    return None


def _compat_reviewer_for(stages: list, cursor: int) -> int | None:
    """v2 兼容列 `reviewer_id` 的同步口径（step2 §2.3）。

    「当前处于 `REVIEW` 节点 ⇒ 该节点负责人；否则 ⇒ **最后一个** `REVIEW` 节点负责人；
    无审核节点 ⇒ None」。后两条让 v2 的「最终验收人」语义在多级链里仍然成立。
    """
    if cursor < 0 or cursor >= len(stages):
        cursor = max(0, min(cursor, len(stages) - 1)) if stages else 0
    if stages and _stage_field(stages[cursor], "node_type") == StageNodeType.REVIEW:
        return _stage_field(stages[cursor], "owner_id")
    review_owners = [_stage_field(s, "owner_id") for s in _review_nodes(stages)]
    return review_owners[-1] if review_owners else None


def _validate_chain_invariants(chain: list) -> dict | None:
    """节点链全链不变量（设计 §2.1）：**任何产生/修改链的写库前统一调用**。

    校验两条：
    1. `len(chain) >= 1` 且 `chain[0].node_type == EXECUTION`（首棒永远是执行节点）；
    2. 任意相邻 `REVIEW` 节点不得同人（`chain[k] == REVIEW` 时 `owner != chain[k-1].owner`），
       防止 `remove_stage_index` 删掉中间节点、或 `reassign_stage` 换人后撞成
       「自己审自己」——那会让审批红线形同虚设。

    返回 `None` 表示通过，否则返回失败回执（`invalid_stages`）。
    存量兼容：只拦新写与本操作触及的链结构，不追溯未改动的历史任务。
    """
    if not chain:
        return {
            "success": False,
            "message": "节点链不能为空：stages 至少包含一个执行节点",
            "error_code": "invalid_stages",
        }
    if _stage_field(chain[0], "node_type") != StageNodeType.EXECUTION:
        return {
            "success": False,
            "message": "首节点必须是执行节点（EXECUTION）；要改首棒负责人请用 reassign_stage",
            "error_code": "invalid_stages",
        }
    for index in range(1, len(chain)):
        if (
            _stage_field(chain[index], "node_type") == StageNodeType.REVIEW
            and _stage_field(chain[index], "owner_id") == _stage_field(chain[index - 1], "owner_id")
        ):
            return {
                "success": False,
                "message": (
                    f"节点 {index - 1} 与 {index} 是同一人，且节点 {index} 是审核节点——"
                    "相邻同人自审没有意义，请换人"
                ),
                "error_code": "invalid_stages",
            }
    return None


async def _unfinished_dependencies(task: GtAgentTask) -> list[int]:
    """未完成的依赖任务 id（无依赖或全 DONE 时为空列表）。"""
    if not task.depends_on:
        return []
    dep_tasks = await gtAgentTaskManager.get_tasks_by_ids(list(task.depends_on))
    return [dep.id for dep in dep_tasks if dep.status != TaskStatus.DONE]


# 单任务写操作互斥（step2 §6.1）：按 task_id 的进程内锁，不同任务互不阻塞。
# 锁本身不保证跨进程串行，真正的原子性由「持锁 + 单事务」共同兜底。
_TASK_LOCKS: dict[int, "asyncio.Lock"] = {}


def _task_lock(task_id: int) -> "asyncio.Lock":
    lock = _TASK_LOCKS.get(task_id)
    if lock is None:
        lock = asyncio.Lock()
        _TASK_LOCKS[task_id] = lock
    return lock


# 事件时间线摘要默认条数
EVENT_TIMELINE_LIMIT = 20


def _truncate_event_content(content):
    """按共享口径截断**单条**事件内容（`EVENT_CONTENT_MAX_CHARS` + `EVENT_TRUNCATED_SUFFIX`）。

    所有「面向 Agent 展示事件内容」的路径（`get_task` / `list_task_events`，
    以及由事件派生的 `last_note` / `current_block_reason`）统一走这里；
    唯一例外是 `get_task_event`（按事件 id 取单条，返回完整原文）。
    非字符串 / 缺省内容原样返回，便于兼容 `model_to_dict` 缺 `content` 键的场景。
    """
    if not isinstance(content, str):
        return content
    if len(content) <= EVENT_CONTENT_MAX_CHARS:
        return content
    return content[:EVENT_CONTENT_MAX_CHARS] + EVENT_TRUNCATED_SUFFIX


def last_note(events: list, *, truncate_content: bool = True) -> str:
    """「最近一次说明」= 最后一条 `to_status` 非空且 `content` 非空的流转/快照事件的 content。

    `events` 为按 id 降序（最新在前）的事件列表；评论事件（`to_status=NULL`）不计入。
    含 0016 历史快照。无则返回空串。
    `truncate_content=True`（默认）时按共享口径截断，口径与事件列表一致。
    """
    for event in events:
        if event.to_status is not None and (event.content or '') != '':
            return _truncate_event_content(event.content) if truncate_content else event.content
    return ''


async def current_block_reason(
    task: GtAgentTask, *, truncate_content: bool = True
) -> Optional[str]:
    """「当前搁置原因」（PIN-4）= 仅当任务状态 ∈ ON_HOLD 时，
    取**最近一条 `to_status=ON_HOLD` 且 content 非空**的流转事件的 content；否则为 None。

    **不复用本次查询返回的 `events` 窗口**（B4）：窗口大小是展示口径，工具层
    `get_task_detail` 默认 `event_limit=3`，搁置后再产生 3 条以上事件就会把原因挤出
    窗口 ⇒ 读成 None，与「从未搁置」不可区分。故这里独立查库（见
    `gtAgentTaskEventManager.get_latest_event_with_content_by_to_status`），
    「当前搁置原因」作为状态派生值不受 limit 影响。

    `content` 非空与 `last_note` 同口径：跳过「没写说明的搁置」（裸 `ON_HOLD('')`
    不能把已有原因清空）。`truncate_content=True`（默认）时按共享口径截断。
    """
    if task.status != TaskStatus.ON_HOLD:
        return None
    event = await gtAgentTaskEventManager.get_latest_event_with_content_by_to_status(
        task.id, TaskStatus.ON_HOLD
    )
    if event is None:
        return None
    content = event.content
    return _truncate_event_content(content) if truncate_content else content


def _serialize_event(event, *, truncate_content: bool = True) -> dict:
    """把事件对象转为 JSON 友好的 dict（状态枚举 → 字符串）。

    `truncate_content=True`（默认）时按共享口径截断 `content`
    （面向 Agent 展示的摘要口径）；`get_task_event` 是唯一例外，
    显式传 `truncate_content=False` 以返回完整原文。
    """
    from playhouse.shortcuts import model_to_dict

    data = model_to_dict(event, recurse=False)
    if truncate_content and isinstance(data.get("content"), str):
        data["content"] = _truncate_event_content(data["content"])
    from_status = getattr(event, "from_status", None)
    to_status = getattr(event, "to_status", None)
    data["from_status"] = from_status.value if isinstance(from_status, TaskStatus) else from_status
    data["to_status"] = to_status.value if isinstance(to_status, TaskStatus) else to_status
    # v3：动作类型同样是枚举，统一转字符串；历史事件为 None（不猜）
    action_type = getattr(event, "action_type", None)
    data["action_type"] = action_type.value if isinstance(action_type, TaskEventAction) else action_type
    for stage_key in ("from_stage", "to_stage"):
        if stage_key not in data:
            data[stage_key] = getattr(event, stage_key, None)
    return data


def _publish_event_appended(team_id: int, task: GtAgentTask, event) -> None:
    """任务事件写入后统一推送（**service 层唯一出口**；dal 不碰 messageBus）。

    必须在 `atomic()` 事务块**之外**调用：回滚时任务与事件一起消失，
    不能出现「回滚了还推了一条」。

    `content` 不截断——100 字符是面向 Agent 的摘要口径，UI 时间线需要完整原文。
    """
    from service import messageBus as _mb
    from constants import MessageBusTopic as _MBT

    _mb.publish(
        _MBT.TASK_EVENT_APPENDED,
        team_id=team_id,
        task=task,
        task_event=_serialize_event(event, truncate_content=False),
    )


def _publish_task_changed(task: GtAgentTask, old_status_value: str) -> None:
    """任务主表/节点链变化后广播 `TASK_CHANGED`（Web 列表实时刷新）。

    必须在 `atomic()` 事务块**之外**调用（回滚时不该有推送）。
    """
    from service import messageBus as _mb
    from constants import MessageBusTopic as _MBT

    _mb.publish(_MBT.TASK_CHANGED, task=task, old_status=old_status_value)


async def _resolve_display_names(agent_ids: Sequence[Optional[int]]) -> dict[int, str]:
    """批量解析展示名（一次 `get_agents_by_ids`，带缓存），查不到的 ID 不在返回值里。"""
    ids = [int(i) for i in dict.fromkeys(agent_ids) if i is not None]
    if not ids:
        return {}
    agents = await gtAgentManager.get_agents_by_ids(ids)
    return {agent.id: agent.display_name for agent in agents}


async def _find_dependency_cycle(
    task_id: int,
    candidate_deps: Sequence[int],
) -> Optional[list[int]]:
    """判断「把 `task_id` 的依赖替换为 `candidate_deps`」后是否成环；成环则返回环路径。

    方向：`task → candidate_deps`。因此从 candidate_deps 出发沿各自 `depends_on`
    继续走，若能回到 `task_id` 即为环。其余任务一律用**库中现值**，所以本函数判的是
    「替换之后」的图，而不是当前图（当前图合法不代表替换后合法）。

    只读查询：整个过程在写库前完成，配合调用方的「校验全通过才写」保证原子性。
    """
    if task_id in candidate_deps:
        return [task_id, task_id]

    visited: set[int] = set()
    frontier: list[tuple[int, list[int]]] = [
        (dep_id, [task_id, dep_id]) for dep_id in candidate_deps
    ]
    while frontier:
        current_id, path = frontier.pop(0)
        if current_id in visited:
            continue
        visited.add(current_id)
        rows = await gtAgentTaskManager.get_tasks_by_ids([current_id])
        if not rows:
            continue
        for next_id in (rows[0].depends_on or []):
            if next_id == task_id:
                return path + [task_id]
            if next_id not in visited:
                frontier.append((next_id, path + [next_id]))
    return None


async def _handle_depends_on_change(
    team_id: int,
    task: GtAgentTask,
    *,
    caller_id: int,
    depends_on: Sequence[int],
    note: str,
) -> dict:
    """`update_task` 的「仅依赖变更」路径：三态、权限与状态联动都在这里判。

    `None` 是不改、`[]` 是清空、`[1, 2]` 是整体替换——把 `depends_on=[]` 当成「没提供」，清空依赖就失效。只有任务创建人能改：允许执行人改，他就能自己拆掉「依赖未满足不能开工」这道闸门。校验全部在写库前做完，任一失败原列表一字未动，不留半改。

    错误码统一 `task_depends_on_*`（not_creator / invalid_input / invalid_target / cycle / terminal），自依赖按长度 1 的环处理；`TODO` 任务加上未完成依赖要回退 `PENDING`，`IN_PROGRESS` / `WAIT_REVIEW` / `REVIEWING` 只记事件不改状态。
    """
    old_status = task.status
    reason = (note or '').strip()

    if old_status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        # 正常路径已被 `_update_task_impl` 的终态门拦住；这里是防御性分支（直接调用本函数时）
        return {
            "success": False,
            "message": f"任务已处于终态（{old_status.value}），不可修改依赖",
            "error_code": "task_depends_on_terminal",
        }

    if caller_id != task.creator_id:
        return {
            "success": False,
            "message": (
                f"只有任务创建人才能修改依赖（创建人 agent_id={task.creator_id}）；"
                "执行人/验收人如需调整依赖，请联系创建人"
            ),
            "error_code": "task_depends_on_not_creator",
        }

    # ---- 类型收口（必须在归一循环之前）----
    # 只靠下面的 `int(raw)` 循环收不住三种「形态错但能静默改对/改错」的输入：
    # ① `str`/`bytes` 可迭代 ⇒ `"12"` 被拆成依赖 #1、#2（**静默改错**，最危险）；
    # ② `dict` 可迭代 ⇒ 拿到 keys（`{3: True}` ⇒ 依赖 #3，属「猜对意图」的静默生效）；
    # ③ `bool` 是 `int` 子类 ⇒ `True` 会变成依赖 #1。
    # 口径：只接受 `list`/`tuple`（元素另行数值化），其余一律 `task_depends_on_invalid_input`。
    if not isinstance(depends_on, (list, tuple)):
        return {
            "success": False,
            "message": (
                "depends_on 必须是任务 ID 数组：省略=不改，[]=清空，[1, 2]=整体替换；"
                f"收到的是 {type(depends_on).__name__}"
            ),
            "error_code": "task_depends_on_invalid_input",
        }
    if any(isinstance(raw, bool) for raw in depends_on):
        return {
            "success": False,
            "message": "depends_on 的元素必须是整数任务 ID（布尔值会被误当成 0/1 号任务）",
            "error_code": "task_depends_on_invalid_input",
        }

    # ---- 归一：数值化 + 去重保序（顺序即调用方给的顺序，便于审计）----
    normalized: list[int] = []
    for raw in depends_on:
        try:
            dep_id = int(raw)
        except (TypeError, ValueError):
            return {
                "success": False,
                "message": f"无效的依赖任务 ID：{raw!r}（必须是整数任务 ID）",
                "error_code": "task_depends_on_invalid_input",
            }
        if dep_id not in normalized:
            normalized.append(dep_id)

    # ---- 存在性 + 同团队（get_tasks_by_ids 不按 team 过滤，必须自己校验）----
    if normalized:
        dep_tasks = await gtAgentTaskManager.get_tasks_by_ids(normalized)
        by_id = {t.id: t for t in dep_tasks}
        missing = [d for d in normalized if d not in by_id]
        if missing:
            return {
                "success": False,
                "message": f"依赖任务不存在（可能已删除）：{missing}",
                "error_code": "task_depends_on_invalid_target",
            }
        foreign = [d for d in normalized if by_id[d].team_id != team_id]
        if foreign:
            return {
                "success": False,
                "message": f"依赖任务必须属于同一团队：{foreign}",
                "error_code": "task_depends_on_invalid_target",
            }

    # ---- 环检测（写库前，只读）----
    cycle = await _find_dependency_cycle(task.id, normalized)
    if cycle is not None:
        # 自依赖与直接环/间接环**合并成同一个码**（小马哥 2026-11-17 00:51 命名口径），
        # 具体是哪种由 message 说清：自依赖写 `self`，其余写 `#a -> #b -> #a` 路径。
        if cycle == [task.id, task.id]:
            reason_text = f"self（任务不能依赖自己：#{task.id}）"
        else:
            reason_text = " -> ".join(f"#{x}" for x in cycle)
        return {
            "success": False,
            "message": f"依赖成环，已拒绝：{reason_text}",
            "error_code": "task_depends_on_cycle",
        }

    old_deps = list(task.depends_on or [])
    if old_deps == normalized:
        return {
            "success": True,
            "action": "depends_on_unchanged",
            "old_depends_on": old_deps,
            "new_depends_on": normalized,
            "status": old_status.value,
            "message": "依赖未变化（与当前一致），未写入事件",
        }

    # ---- 状态联动：把「动作完成后的节点链」交给唯一同步点派生状态 ----
    unfinished: list[int] = []
    if normalized:
        dep_tasks = await gtAgentTaskManager.get_tasks_by_ids(normalized)
        unfinished = [t.id for t in dep_tasks if t.status != TaskStatus.DONE]

    old_label = "无" if not old_deps else "、".join(f"#{d}" for d in old_deps)
    new_label = "无" if not normalized else "、".join(f"#{d}" for d in normalized)
    content = f"依赖变更：{old_label} → {new_label}"
    if reason:
        content += f"（原由：{reason}）"
    if unfinished and old_status in (
        TaskStatus.IN_PROGRESS, TaskStatus.WAIT_REVIEW, TaskStatus.REVIEWING,
    ):
        content += f"（当前存在未完成依赖：{unfinished}，状态保持 {old_status.value}）"

    stages = await _load_stages(task)
    cursor = _effective_cursor(task, stages)
    # 只有「依赖闸门管得着的状态」（PENDING / TODO）才联动改状态；在途任务加/改依赖
    # 一律保持原状态（设计 §3 判定序 + 依赖闸门只拦未开工任务），避免把在途任务按节点链
    # 重算成别的状态。
    stage_updates: dict[int, StageStatus] = {}
    if old_status in (TaskStatus.PENDING, TaskStatus.TODO) and not unfinished:
        stage_updates = _ready_updates(stages, cursor)

    save_fields: list = [GtAgentTask.depends_on]
    async with atomic():
        task.depends_on = normalized  # 同步内存态，保证返回体与落库一致
        if old_status in (TaskStatus.PENDING, TaskStatus.TODO):
            new_status = await _sync_task_status(task, _stages_after(stages, stage_updates))
            if new_status != old_status:
                save_fields.append(GtAgentTask.status)
        await gtAgentTaskManager.save_task(task, only=save_fields)
        if stage_updates:
            await gtAgentTaskStageManager.update_stage_statuses(task.id, stage_updates)
        event = await gtAgentTaskEventManager.append_event(
            task.id,
            caller_id,
            from_status=None,
            to_status=None,
            content=content,
        )
    # 推送放在事务块外：回滚时不会出现「推了但没落库」
    _publish_event_appended(team_id, task, event)
    logger.info(
        f"任务依赖变更：task_id={task.id}, {old_deps} → {normalized}, "
        f"status {old_status.value} → {task.status.value}, caller={caller_id}"
    )

    new_status_target = task.status if task.status != old_status else None
    from playhouse.shortcuts import model_to_dict
    message = f"依赖已更新：{old_label} → {new_label}"
    if new_status_target is not None:
        message += f"；状态联动 {old_status.value} → {task.status.value}"
        if new_status_target == TaskStatus.TODO:
            message += "（依赖已全部完成/已清空）"
        else:
            message += f"（存在未完成依赖 {unfinished}，任务回到待依赖状态）"
    elif unfinished:
        message += f"；存在未完成依赖 {unfinished}，状态保持 {old_status.value} 不变"

    return {
        "success": True,
        "action": "depends_on_updated",
        "old_depends_on": old_deps,
        "new_depends_on": normalized,
        "old_status": old_status.value,
        "status": task.status.value,
        "unfinished_depends_on": unfinished,
        "task": model_to_dict(task, recurse=False),
        "message": message,
    }


async def _transition_with_event(
    team_id: int,
    task: GtAgentTask,
    *,
    actor_id: int,
    from_status: TaskStatus,
    stages: list,
    content: str = '',
    action_type: TaskEventAction | None = None,
    from_stage: int | None = None,
    to_stage: int | None = None,
    stage_updates: dict[int, StageStatus] | None = None,
    current_stage: int | None = None,
    current_owner_id: int | None = None,
    reviewer_id: int | None = None,
    sync_reviewer: bool = False,
    hold: bool = False,
    cancelled: bool = False,
) -> GtAgentTask:
    """流转任务的唯一写入口：**同一事务**内更新主表状态（+ v3 游标/节点局部状态）
    + 追加一条流转事件，事务后再推送。

    - 事件由 service 构造（actor / from / to / content 都是业务判断），DAL 只负责保存；
    - 任一写入失败即整体回滚，保证「每次成功流转必且仅有一条流转事件」（E1）；
    - 推送放在事务块外，回滚时不会出现「推了但没落库」。

    **目标状态不再由调用方给**（#444）：本函数把 `stage_updates` 应用到 `stages` 上得到
    「动作完成后的链」，交给 `_sync_task_status` 单向派生——这是全仓唯一的顶层状态写入点。
    调用方只表达**动作意图**（改哪些节点、是不是搁置/取消），不表达结果状态。

    v3 追加参数（都可省略，省略时行为与 v2 逐字一致）：
    - `action_type` / `from_stage` / `to_stage`：事件的动作类型与节点游标；
    - `stage_updates`：`{stage_index: StageStatus}`，同事务内批量改节点局部状态；
    - `current_stage` / `current_owner_id`：同事务内推进主表接力游标；
    - `reviewer_id` + `sync_reviewer`：同事务内同步 v2 兼容列 `reviewer_id`
      （撤销验收人时传 `reviewer_id=None, sync_reviewer=True`）；
    - `hold` / `cancelled`：推不出来的外部闸门，只有 `hold` / `cancel` 动作传 True。
    """
    # 列对象集合（peewee 字段在类型上被当成标量，`save_task(only=...)` 运行时按字段用）
    save_fields: list = [GtAgentTask.status]
    post_stages = _stages_after(stages, stage_updates)
    async with atomic():
        to_status = await _sync_task_status(
            task, post_stages, hold=hold, cancelled=cancelled,
        )  # 唯一写入点：同步内存态，保证返回体与落库一致
        if current_stage is not None:
            task.current_stage = current_stage
            save_fields.append(GtAgentTask.current_stage)
        if current_owner_id is not None:
            task.current_owner_id = current_owner_id
            save_fields.append(GtAgentTask.current_owner_id)
        if sync_reviewer:
            task.reviewer_id = reviewer_id
            save_fields.append(GtAgentTask.reviewer_id)
        await gtAgentTaskManager.save_task(task, only=save_fields)
        if stage_updates:
            await gtAgentTaskStageManager.update_stage_statuses(task.id, stage_updates)
        event = await gtAgentTaskEventManager.append_event(
            task.id,
            actor_id,
            from_status=from_status,
            to_status=to_status,
            content=content,
            action_type=action_type,
            from_stage=from_stage,
            to_stage=to_stage,
        )
    _publish_event_appended(team_id, task, event)
    return task



async def auto_progress_dependents(team_id: int, completed_task_id: int) -> list[int]:
    """依赖满足自动推进：把「所有前置依赖均已 DONE」的 `PENDING` 下游任务置为 `TODO`。

    - 系统操作：对每个候选写一条流转事件（`actor_id = SpecialAgent.SYSTEM`，**代码引用常量、勿硬写 -2**），
      `from_status = PENDING`、`to_status = TODO`，`content` 记说明文本；
    - **不触发任何唤醒 / 通知**（不进调度表、不唤醒 Agent）；仅推送 `TASK_EVENT_APPENDED`
      让前端时间线实时可见；
    - 返回被推进的任务 id 列表（无候选则空）。
    """
    dependents = await gtAgentTaskManager.list_pending_dependents(team_id, completed_task_id)
    progressed: list[int] = []
    for dep in dependents:
        upstream = await gtAgentTaskManager.get_tasks_by_ids(dep.depends_on or [])
        if all(t.status == TaskStatus.DONE for t in upstream):
            stages = await _load_stages(dep)
            cursor = max(0, min(dep.current_stage or 0, len(stages) - 1))
            await _transition_with_event(
                team_id,
                dep,
                actor_id=SpecialAgent.SYSTEM.value,
                from_status=TaskStatus.PENDING,
                stages=stages,
                content="前置依赖已全部完成，系统自动推进为 TODO",
                action_type=TaskEventAction.AUTO_TODO,
                from_stage=cursor,
                to_stage=cursor,
                # 依赖闸门放行 ⇒ 当前节点从「还没轮到」变「轮到、未认领」
                stage_updates=_ready_updates(stages, cursor),
            )
            progressed.append(dep.id)
            logger.info(f"依赖满足自动推进：task_id={dep.id} PENDING → TODO（trigger={completed_task_id}）")
    return progressed


async def _claim(caller_id: int, task_id: int, *, actor_id: int, note: str) -> dict:
    """认领的**唯一实现**（`claim_task` 与 `action="claim"` 两条入口共用）。

    **能否认领只看节点链**（#459，Operator 02:54：「当前节点能否认领，应该仅取决于链条
    状态」）：当前节点 `stage_status == READY`（轮到、未认领）⇒ 可认领；`ACTIVE` ⇒ 明确
    拒绝「已认领」；`WAITING` ⇒ 还没轮到；`APPROVED` ⇒ 这一棒已过。

    三个**链上看不出来**的外部闸门仍用顶层状态显式拒：`DONE` / `CANCELLED`（链上都表现为
    「全 `APPROVED`」，靠状态区分终态与「刚好走完」）与 `ON_HOLD`（时间维闸门，不在链上
    表达）。依赖与持棒人检查保持不变。
    """
    task = await gtAgentTaskManager.get_task(task_id)
    if task is None:
        return {"success": False, "message": f"任务不存在：#{task_id}", "error_code": "task_not_found"}
    if task.status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        return {
            "success": False,
            "message": f"任务当前状态（{task.status.value}）不能认领：任务已终结",
            "error_code": "invalid_task_action",
        }
    if task.status == TaskStatus.ON_HOLD:
        return {
            "success": False,
            "message": "任务处于搁置（ON_HOLD），请先 action=\"resume\" 再认领",
            "error_code": "invalid_task_action",
        }
    stages = await _load_stages(task)
    cursor = _effective_cursor(task, stages)
    node_status = _stage_field(stages[cursor], "stage_status")
    if node_status != StageStatus.READY:
        if node_status == StageStatus.ACTIVE:
            return {
                "success": False,
                "message": "当前节点已被认领（ACTIVE），无需重复认领",
                "error_code": "invalid_task_action",
            }
        return {
            "success": False,
            "message": (
                f"当前节点状态为 {getattr(node_status, 'value', node_status)}，"
                "不能认领：只有轮到且未认领（READY）的节点可以认领"
            ),
            "error_code": "invalid_task_action",
        }
    holder = _holder_of(task, stages)
    if caller_id != holder:
        return {
            "success": False,
            "message": f"只有当前持棒人（agent_id={holder}）才能认领",
            "error_code": "not_current_stage_owner",
        }
    unfinished = await _unfinished_dependencies(task)
    if unfinished:
        return {
            "success": False,
            "message": f"存在未完成的依赖任务，无法开始：{unfinished}",
            "error_code": "dependency_not_met",
        }
    old_status = task.status
    updated = await _transition_with_event(
        task.team_id,
        task,
        actor_id=actor_id,
        from_status=old_status,
        stages=stages,
        content=note,
        **_claim_plan(stages, cursor),
    )
    logger.info(
        f"认领置位：task_id={task_id} {old_status.value} → {updated.status.value}"
        f"（holder={caller_id}，actor={actor_id}）"
    )
    return {"success": True, "action": "claimed", "task": updated}


async def claim_task(caller_id: int, task_id: int) -> dict:
    """调度侧认领入口（**薄壳**）：Agent 开启回合时把当前节点 `READY → ACTIVE`。

    #444 起与 `action="claim"` 共用 `_claim` 的唯一实现，本函数只负责把「不适用」
    翻译成调度侧幂等语义：认领不成立时一律返回 `{"action": "skipped"}`（调度链路
    不因认领失败中断）。写一条系统流转事件（`actor_id = SpecialAgent.SYSTEM`），
    不触发唤醒/通知，仅推送 `TASK_EVENT_APPENDED`。
    """
    result = await _claim(
        caller_id, task_id,
        actor_id=SpecialAgent.SYSTEM.value,
        note="执行人认领，系统自动置位",
    )
    if result.get("success") and result.get("action") == "claimed":
        return {"success": True, "action": "claimed"}
    return {"success": True, "action": "skipped"}


async def create_task(
    team_id: int,
    creator_id: int,
    title: str,
    stages,
    description: str = '',
    priority: str = 'NORMAL',
    parent_id: Optional[int] = None,
    depends_on: Optional[list[int]] = None,
    room_id: Optional[int] = None,
    hold_on_create: bool = False,
    note: str = '',
) -> dict:
    """创建协作任务（形态 A：**一条 `stages` 数组表达全链**，无 `assignee_id`/`reviewer_id`）。

    `stages`（必填）：`[首棒, 后续棒...]`，每项为 `owner_id` 整数或
    `{owner_id, node_type?, name?}`。
    - 第 1 项恒为 `EXECUTION`（整数/缺省类型都解释成执行节点），`owner_id` 必须是创建人
      本人或其直接/间接下属（`assignee_not_allowed`）；
    - 后续项整数/缺省类型 = `REVIEW`，显式传 `EXECUTION` 即多段执行接力；
    - 全链落库前统一过 `_validate_chain_invariants`（首节点 EXECUTION、相邻 REVIEW 不同人）。

    **节点状态四值**（#444）：`WAITING`（还没轮到）/ `READY`（轮到了、等认领）/
    `ACTIVE`（已认领、正在做）/ `APPROVED`（本棒已过）。首节点在「非创建即搁置且依赖已全
    DONE」时直接建成 `READY`（`gate_open`），否则留在 `WAITING`；后续节点一律 `WAITING`。
    `claim` 把 `READY → ACTIVE`，`advance` 把当前节点 `ACTIVE → APPROVED` 并把下一节点
    置 `READY`。

    注意 `READY` **只表达「轮到了、可认领」**，不表达依赖是否满足：依赖闸门是另一层
    （`_derive_task_status` 的 `unfinished_deps`，只拦未开工任务），两者不共用一个值。

    `hold_on_create=True` 创建即 `ON_HOLD`（`note` 即搁置原因），优先于依赖推导；
    否则按 `depends_on` 推导 `PENDING`（有未完成依赖）或 `TODO`。
    """
    priority_enum = TaskPriority.value_of(str(priority).upper())
    if priority_enum is None:
        return toolResult.failure(
            f"无效的优先级：{priority}，有效值为 HIGH / NORMAL / LOW", toolResult.INVALID_TOOL_ARGS
        )

    specs, stage_error = _normalize_stage_specs(stages, first_is_execution=True)
    if stage_error is not None:
        return stage_error
    if not specs:
        return {
            "success": False,
            "message": "stages 不能为空：至少给出首棒执行人（stages=[agent_id]）",
            "error_code": "invalid_stages",
        }
    if len(specs) > MAX_TASK_STAGES:
        return {
            "success": False,
            "message": f"节点数超过上限：最多 {MAX_TASK_STAGES} 个节点（当前 {len(specs)} 个）",
            "error_code": "too_many_stages",
        }

    first_owner = specs[0]["owner_id"]
    if first_owner != creator_id:
        subordinates = await deptService.get_sub_agent_ids(team_id, creator_id)
        if first_owner not in subordinates:
            return {
                "success": False,
                "message": f"无权将首棒分配给 agent_id={first_owner}，只能分配给自己或直接/间接下属",
                "error_code": "assignee_not_allowed",
            }
    owner_error = await _validate_stage_owners(
        team_id, creator_id, [spec["owner_id"] for spec in specs]
    )
    if owner_error is not None:
        return owner_error

    chain: list[dict] = [
        {
            "node_type": spec["node_type"],
            "owner_id": spec["owner_id"],
            "name": spec["name"],
            "stage_status": StageStatus.WAITING,
        }
        for spec in specs
    ]
    chain_error = _validate_chain_invariants(chain)
    if chain_error is not None:
        return chain_error

    compat_reviewer_id = _compat_reviewer_for(chain, 0)

    dep_ids: list[int] = list(depends_on or [])
    dep_unfinished: list[int] = []
    if dep_ids:
        dep_tasks = await gtAgentTaskManager.get_tasks_by_ids(dep_ids)
        found_ids = {t.id for t in dep_tasks}
        missing = [d for d in dep_ids if d not in found_ids]
        if missing:
            return toolResult.failure(f"依赖任务不存在：{missing}", toolResult.NOT_FOUND)
        wrong_team = [t.id for t in dep_tasks if t.team_id != team_id]
        if wrong_team:
            return toolResult.failure(f"依赖任务不属于当前团队：{wrong_team}", toolResult.PERMISSION_DENIED)
        dep_unfinished = [t.id for t in dep_tasks if t.status != TaskStatus.DONE]

    # 首节点只有「真的轮到、且闸门放行」时才写 READY：取消/搁置或依赖未满足时保持
    # WAITING——让 `READY` 只表达一件事（轮到且可以认领），不兼任「依赖已满足」。
    gate_open = not hold_on_create and not dep_unfinished
    if gate_open:
        chain[0]["stage_status"] = StageStatus.READY

    task = GtAgentTask(
        team_id=team_id,
        title=title,
        description=description,
        assignee_id=first_owner,
        creator_id=creator_id,
        reviewer_id=compat_reviewer_id,
        status=TaskStatus.TODO,  # 占位：真实状态由 `_sync_task_status` 在事务内写入
        priority=priority_enum,
        parent_id=parent_id,
        depends_on=dep_ids,
        room_id=room_id,
        current_stage=0,
        current_owner_id=first_owner,
    )
    async with atomic():
        initial_status = await _sync_task_status(task, chain, hold=hold_on_create)
        await gtAgentTaskManager.save_task(task, force_insert=True)
        await gtAgentTaskStageManager.create_stages(task.id, chain)
        event = await gtAgentTaskEventManager.append_event(
            task.id,
            creator_id,
            from_status=None,
            to_status=initial_status,
            content=note,
            action_type=TaskEventAction.CREATED,
            from_stage=None,
            to_stage=0,
        )
    logger.info(
        f"任务创建：task_id={task.id}, title={title!r}, first_owner={first_owner}, "
        f"status={initial_status.value}, stages={len(chain)}"
    )

    from service import messageBus as _mb
    from constants import MessageBusTopic as _MBT
    _mb.publish(_MBT.TASK_CREATED, task=task)
    _publish_event_appended(team_id, task, event)

    stage_hint = f"，节点链共 {len(chain)} 个节点" if len(chain) > 1 else ""
    return {
        "success": True,
        "task_id": task.id,
        "message": f"任务已创建，task_id={task.id}，状态={initial_status.value}{stage_hint}",
    }


#: `update_task` 接受的显式动作（Agent 只传动词，目标状态由引擎算）
TASK_ACTIONS: tuple[str, ...] = ("claim", "advance", "reject", "hold", "resume", "cancel", "comment")


def _action_message(action: str, old_status: TaskStatus, new_status: TaskStatus, plan: dict, holder: int) -> str:
    """动作回执文案（单一出口，避免每个分支各写一套措辞）。"""
    if action == "claim":
        return f"已认领：{old_status.value} → {new_status.value}，当前持棒人 agent_id={holder}"
    if action == "advance":
        if new_status == TaskStatus.DONE:
            return f"任务已完成（末节点交棒）：{old_status.value} → DONE"
        return (
            f"已交棒：节点 {plan['from_stage']} → {plan['to_stage']}，"
            f"当前持棒人 agent_id={holder}，状态={new_status.value}"
        )
    if action == "reject":
        return (
            f"已打回：节点 {plan['from_stage']} → {plan['to_stage']}，"
            f"当前持棒人 agent_id={holder}，状态={new_status.value}"
            "（后续节点已重置为 WAITING，必须逐级重新推进）"
        )
    if action == "hold":
        return f"任务已搁置：{old_status.value} → ON_HOLD"
    if action == "resume":
        return f"任务已恢复：ON_HOLD → {new_status.value}，当前持棒人 agent_id={holder}"
    if action == "cancel":
        return f"任务已取消：{old_status.value} → CANCELLED"
    return f"任务状态已更新：{old_status.value} → {new_status.value}"


async def _apply_task_action(
    team_id: int,
    task: GtAgentTask,
    stages: list,
    *,
    caller_id: int,
    action: str,
    target_stage: Optional[int],
    note: str,
) -> dict:
    """动作驱动状态机（设计 §2.2）：`claim / advance / reject / hold / resume / cancel / comment`。

    Agent 不再传 `new_status`，目标状态由这里**唯一计算**（公理 2：顶层状态是只读投影）。
    每个分支只做三件事：前置状态检查 → 权限（`_is_claimed` 同源）→ 生成计划；
    写库统一走 `_transition_with_event`（单事务 + 一条事件），推送放在事务外。
    """
    from playhouse.shortcuts import model_to_dict

    old_status = task.status
    cursor = _effective_cursor(task, stages)
    last_index = len(stages) - 1
    holder = _holder_of(task, stages)
    claimed = await _is_claimed(task, stages)
    reason = (note or "").strip()
    # 推不出来的两个闸门（时间维 / 终止维）：只有 hold / cancel 会把它们置 True，
    # 目标状态一律由 `_sync_task_status` 在链上派生，本函数不再直接算状态。
    hold_gate = False
    cancel_gate = False

    if action not in TASK_ACTIONS:
        return {
            "success": False,
            "message": f"无效的 action：{action}；有效值为 {' / '.join(TASK_ACTIONS)}",
            "error_code": "invalid_task_action",
        }

    if old_status in (TaskStatus.DONE, TaskStatus.CANCELLED) and action != "comment":
        return {
            "success": False,
            "message": f"任务已处于终态（{old_status.value}），不可再流转（仅可评论）",
            "error_code": "task_already_terminal",
        }

    if action == "comment":
        if not reason:
            return {
                "success": False,
                "message": "追加评论时必须填写 note（评论内容不能为空）",
                "error_code": "empty_note",
            }
        event = await gtAgentTaskEventManager.append_event(
            task.id, caller_id, from_status=None, to_status=None, content=note,
        )
        logger.info(f"任务评论：task_id={task.id}, caller={caller_id}")
        _publish_event_appended(team_id, task, event)
        message = "已追加评论（任务状态未变更）"
        if old_status in (TaskStatus.DONE, TaskStatus.CANCELLED):
            message += (
                f"；提醒：该任务已是终态（{old_status.value}），评论已记录，但不要在这张单上继续投入。"
                "确实还有要处理的事项，请新建任务单（create_task）或汇报主管，由主管判断是否开新单。"
            )
        return {
            "success": True,
            "action": "commented",
            "task": model_to_dict(task, recurse=False),
            "comment": _serialize_event(event),
            "message": message,
        }

    if action == "claim":
        # #444：认领两条入口（调度侧 `claim_task` / 显式 `action="claim"`）共用 `_claim`，
        # 校验、写库、事件都只有一份实现；这里只把结果包成动作回执。
        result = await _claim(caller_id, task.id, actor_id=caller_id, note=note)
        if not result.get("success"):
            return result
        updated = result["task"]
        _publish_task_changed(updated, old_status.value)
        stages_after = await gtAgentTaskStageManager.get_stages_by_task(task.id)
        names = await _resolve_display_names([_stage_field(s, "owner_id") for s in stages_after])
        return {
            "success": True,
            "action": "claimed",
            "task": model_to_dict(updated, recurse=False),
            "stages": _stages_payload(stages_after, names),
            "message": _action_message(
                "claim", old_status, updated.status, {}, _holder_of(updated, stages_after)
            ),
        }

    elif action == "advance":
        if old_status == TaskStatus.ON_HOLD:
            return {
                "success": False,
                "message": "任务处于搁置（ON_HOLD），请先 action=\"resume\" 再交棒",
                "error_code": "task_on_hold",
            }
        if old_status not in (
            TaskStatus.TODO, TaskStatus.PENDING, TaskStatus.IN_PROGRESS,
            TaskStatus.WAIT_REVIEW, TaskStatus.REVIEWING,
        ):
            return {
                "success": False,
                "message": f"任务当前状态（{old_status.value}）不能交棒",
                "error_code": "invalid_task_action",
            }
        unfinished = await _unfinished_dependencies(task)
        if unfinished:
            return {
                "success": False,
                "message": f"存在未完成的依赖任务，无法交棒：{unfinished}",
                "error_code": "dependency_not_met",
            }
        if old_status == TaskStatus.PENDING:
            # PENDING 只允许 claim（设计 §2.2 动作表）；依赖已就绪时也该显式认领一次
            return {
                "success": False,
                "message": "任务仍是 PENDING（依赖已就绪但尚未认领），请先 action=\"claim\" 再交棒",
                "error_code": "invalid_task_action",
            }
        if caller_id != holder:
            return {
                "success": False,
                "message": f"只有当前持棒人（agent_id={holder}）才能交棒",
                "error_code": "not_current_stage_owner",
            }
        if cursor >= last_index:
            plan = {
                "action_type": TaskEventAction.ADVANCE,
                "from_stage": cursor,
                "to_stage": cursor,
                "stage_updates": {index: StageStatus.APPROVED for index in range(len(stages))},
                "current_stage": cursor,
                "current_owner_id": _stage_field(stages[cursor], "owner_id"),
                "reviewer_id": _compat_reviewer_for(stages, cursor),
                "sync_reviewer": True,
            }
        else:
            next_index = cursor + 1
            plan = {
                "action_type": TaskEventAction.ADVANCE,
                "from_stage": cursor,
                "to_stage": next_index,
                # 交棒后下一棒是「轮到、未认领」⇒ READY；顶层状态由派生给出：
                # REVIEW 节点派生 WAIT_REVIEW（待验收），EXECUTION 节点派生 TODO；
                # 审核人认领后节点转 ACTIVE，顶层状态才升到 REVIEWING（验收中，#466）。
                "stage_updates": {cursor: StageStatus.APPROVED, next_index: StageStatus.READY},
                "current_stage": next_index,
                "current_owner_id": _stage_field(stages[next_index], "owner_id"),
                "reviewer_id": _compat_reviewer_for(stages, next_index),
                "sync_reviewer": True,
            }

    elif action == "reject":
        if old_status == TaskStatus.ON_HOLD:
            return {
                "success": False,
                "message": "任务处于搁置（ON_HOLD），请先 action=\"resume\" 再打回",
                "error_code": "task_on_hold",
            }
        if old_status not in (
            TaskStatus.TODO, TaskStatus.IN_PROGRESS,
            TaskStatus.WAIT_REVIEW, TaskStatus.REVIEWING,
        ):
            return {
                "success": False,
                "message": (
                    f"任务当前状态（{old_status.value}）不能打回：只有在途"
                    "（IN_PROGRESS / WAIT_REVIEW / REVIEWING）或刚交到手上（TODO）才能打回"
                ),
                "error_code": "invalid_task_action",
            }
        if caller_id != holder:
            return {
                "success": False,
                "message": f"只有当前持棒人（agent_id={holder}）才能打回",
                "error_code": "not_current_stage_owner",
            }
        if not reason:
            return {
                "success": False,
                "message": "打回（reject）必须填写 note 说明原因，便于被打回的人知道要改什么",
                "error_code": "reject_note_required",
            }
        if cursor <= 0:
            return {
                "success": False,
                "message": "当前已是最前节点（节点 0），没有前序节点可打回",
                "error_code": "invalid_reject_target",
            }
        target = 0 if target_stage is None else target_stage
        if isinstance(target, bool) or not isinstance(target, int) or target < 0 or target >= cursor:
            return {
                "success": False,
                "message": f"打回目标非法：target_stage={target_stage}，有效范围 0..{cursor - 1}",
                "error_code": "invalid_reject_target",
            }
        updates: dict[int, StageStatus] = {target: StageStatus.ACTIVE}
        for index in range(target + 1, cursor + 1):
            updates[index] = StageStatus.WAITING
        plan = {
            "action_type": TaskEventAction.REJECT,
            "from_stage": cursor,
            "to_stage": target,
            "stage_updates": updates,
            "current_stage": target,
            "current_owner_id": _stage_field(stages[target], "owner_id"),
            "reviewer_id": _compat_reviewer_for(stages, target),
            "sync_reviewer": True,
        }

    elif action == "hold":
        if old_status == TaskStatus.ON_HOLD:
            return {
                "success": False,
                "message": "任务已处于搁置（ON_HOLD），无需重复搁置",
                "error_code": "invalid_task_action",
            }
        if old_status in (TaskStatus.DONE, TaskStatus.CANCELLED):
            return {
                "success": False,
                "message": f"任务已处于终态（{old_status.value}），不可搁置",
                "error_code": "task_already_terminal",
            }
        if claimed:
            if caller_id != holder:
                return {
                    "success": False,
                    "message": f"任务已被认领，只有当前持棒人（agent_id={holder}）才能搁置",
                    "error_code": "not_current_stage_owner",
                }
        elif caller_id not in (task.creator_id, holder):
            return {
                "success": False,
                "message": "任务尚未认领，只有创建人或当前持棒人才能搁置",
                "error_code": "permission_denied",
            }
        plan = {
            "action_type": TaskEventAction.HOLD,
            "from_stage": cursor,
            "to_stage": cursor,
        }
        hold_gate = True

    elif action == "resume":
        if old_status != TaskStatus.ON_HOLD:
            return {
                "success": False,
                "message": f"只有搁置（ON_HOLD）的任务才能恢复；当前状态 {old_status.value}",
                "error_code": "invalid_task_action",
            }
        if claimed:
            if caller_id != holder:
                return {
                    "success": False,
                    "message": f"任务已被认领，只有当前持棒人（agent_id={holder}）才能恢复",
                    "error_code": "not_current_stage_owner",
                }
        elif caller_id not in (task.creator_id, holder):
            return {
                "success": False,
                "message": "任务尚未认领，只有创建人或当前持棒人才能恢复",
                "error_code": "permission_denied",
            }
        # #444：不再做「按最近非搁置事件把游标拨回审核节点」的读时纠偏——节点状态
        # 有了 READY，恢复本身就按现有游标推导；游标=0 且实际已进审核的**老任务**会退回
        # 执行人（Operator 2026-12-03 01:33 知情接受，交付说明里写明）。
        resume_cursor = cursor
        plan = {
            "action_type": TaskEventAction.RESUME,
            "from_stage": cursor,
            "to_stage": resume_cursor,
            "current_stage": resume_cursor,
            "current_owner_id": _stage_field(stages[resume_cursor], "owner_id"),
            "reviewer_id": _compat_reviewer_for(stages, resume_cursor),
            "sync_reviewer": True,
            # 未认领 ⇒ 恢复后当前节点是「轮到、未认领」，补成 READY；
            # 已认领（节点已是 ACTIVE）⇒ 不动，状态照样派生为 IN_PROGRESS / REVIEWING。
            "stage_updates": {} if claimed else _ready_updates(stages, resume_cursor),
        }

    else:  # cancel
        if claimed:
            if caller_id != holder:
                if caller_id == task.creator_id:
                    return {
                        "success": False,
                        "message": (
                            f"任务已被认领，创建人不能直接取消；只有当前持棒人（agent_id={holder}）有权取消。"
                            "请用 send_chat_msg 请持棒人处理"
                        ),
                        "error_code": "creator_cannot_cancel_after_claim",
                    }
                return {
                    "success": False,
                    "message": f"任务已被认领，只有当前持棒人（agent_id={holder}）才能取消",
                    "error_code": "not_current_stage_owner",
                }
        elif caller_id != task.creator_id:
            return {
                "success": False,
                "message": "任务尚未认领，只有创建人才能取消",
                "error_code": "permission_denied",
            }
        plan = {
            "action_type": TaskEventAction.CANCEL,
            "from_stage": cursor,
            "to_stage": cursor,
        }
        cancel_gate = True

    updated = await _transition_with_event(
        team_id,
        task,
        actor_id=caller_id,
        from_status=old_status,
        stages=stages,
        content=note,
        hold=hold_gate,
        cancelled=cancel_gate,
        **plan,
    )
    new_status = updated.status
    logger.info(
        f"任务动作 {action}：task_id={task.id}, {old_status.value} → {new_status.value}, caller={caller_id}"
    )

    _publish_task_changed(updated, old_status.value)

    if new_status == TaskStatus.DONE:
        try:
            await auto_progress_dependents(team_id, task.id)
        except Exception:
            logger.exception(f"依赖满足自动推进失败（不影响本次流转）：task_id={task.id}")

    stages_after = await gtAgentTaskStageManager.get_stages_by_task(task.id)
    names = await _resolve_display_names([_stage_field(s, "owner_id") for s in stages_after])
    return {
        "success": True,
        "action": {
            "claim": "claimed",
            "advance": "advanced",
            "reject": "rejected",
            "hold": "held",
            "resume": "resumed",
            "cancel": "cancelled",
        }[action],
        "task": model_to_dict(updated, recurse=False),
        "stages": _stages_payload(stages_after, names),
        "message": _action_message(action, old_status, new_status, plan, _holder_of(updated, stages_after)),
    }


# ---------------------------------------------------------------------------
# 节点链编排权限：按「动作是否可逆」切，而非按身份切（need_fix_5 §3，Operator 2026-12-02 拍板）
# ---------------------------------------------------------------------------

_ORCH_APPEND = "append"
_ORCH_REMOVE = "remove"
_ORCH_REASSIGN = "reassign"

_ORCH_CREATOR_ONLY_MESSAGE = {
    _ORCH_REMOVE: (
        "只有创建人可以删除节点：减人 = 把已指派出去的活拿回来（撤销承诺），属不可逆动作，"
        "当前持棒人也不行；需要更少审核请找创建人（换人用 reassign_stage，但同样只有创建人能做）"
    ),
    _ORCH_REASSIGN: (
        "只有创建人可以更换节点负责人：换人 = 撤销一个人的活 + 转给另一个人，按「减」从严，"
        "当前持棒人也不行；需要调整请找创建人处理"
    ),
}


def _orchestration_denial(
    kind: str,
    *,
    task: GtAgentTask,
    stages: list,
    claimed: bool,
    is_creator: bool,
    is_holder: bool,
) -> Optional[dict]:
    """编排权限小表（need_fix_5 §3）：`None` = 放行，否则返回拒绝回执。

    | 动作 | 创建人 | 当前持棒人 | 其他成员 |
    |---|---|---|---|
    | 加人 `append_stages` | ✅ | ✅ 只能加在自己之后 | ❌ |
    | 减人 `remove_stage_index` | ✅ | ❌ | ❌ |
    | 换人 `reassign_stage` | ✅ | ❌ | ❌ |

    **为什么按动作切**：加人只是往后排更多活（不动任何已给别人的承诺，可逆），
    减人/换人是撤销已指派出去的活（不可逆），所以后两者只留给创建人。这与「谁拿着
    棒谁说了算」正交：推进类动作看持棒人，编排类动作看创建人。

    **持棒人「只能加在自己之后」是结构性保证**：`append_stages` 只往链尾追加，
    而链尾恒在游标（= 持棒节点的下标）之后，无需额外下标校验；本函数只负责身份口径。

    **边界与红线不在这里**：`WAITING`/`READY` 才可编排、`RUNNING`/`APPROVED` 不可动
    的编排边界，以及「认领后不可删 REVIEW」「非创建人不可换后续 REVIEW」等红线，
    由三个分支各自判定（红线先于本闸门，见各分支注释）。
    """
    if is_creator:
        return None
    if kind == _ORCH_APPEND:
        if claimed and is_holder:
            return None
        if claimed:
            return {
                "success": False,
                "message": (
                    f"任务已被认领，只有创建人或当前持棒人（agent_id={_holder_of(task, stages)}）才能追加节点"
                ),
                "error_code": "not_current_stage_owner",
            }
        return {
            "success": False,
            "message": "任务尚未认领，只有创建人可以追加节点",
            "error_code": "permission_denied",
        }
    return {
        "success": False,
        "message": _ORCH_CREATOR_ONLY_MESSAGE[kind],
        "error_code": "permission_denied",
    }


async def _apply_stage_update(
    team_id: int,
    task: GtAgentTask,
    stages: list,
    *,
    caller_id: int,
    append_stages: Optional[list],
    remove_stage_index: Optional[int],
    reassign_stage: Optional[dict],
    note: str,
) -> dict:
    """节点链编排：`append_stages` / `remove_stage_index` / `reassign_stage`（三者互斥）。

    权限（need_fix_5 §3，按「动作是否可逆」切，见 `_orchestration_denial` 的小表）：
    - `append`：创建人随时可加；当前持棒人也可加（只能加在自己之后 = 链尾）；
    - `remove` / `reassign`：**仅创建人**（撤销承诺不可逆）。持棒人在认领后不再能减人/换人；
      创建人交棒之后**仍保留**编排链中尚未开始部分的能力。
    - 编排边界：只动尚未开始的节点（游标之后的 `WAITING` / 未认领时的游标节点 `READY`），
      不动在途（认领后的游标节点 = `RUNNING`）与已通过（`APPROVED`）节点。
    红线（身份无关的链约束先于权限闸门判定，避免权限拒绝把红线错误码掩盖掉）：
    认领后任何人不可删 `REVIEW`；非创建人不可换后续 `REVIEW`；首棒换人须创建人本人或下属；
    防隔位加签自审；`_validate_chain_invariants`（首棒 `EXECUTION`、相邻 `REVIEW` 不同人）。
    三个分支写库前统一过 `_validate_chain_invariants(target_chain)`，事务**外**统一补发
    `TASK_CHANGED`（Web 列表实时刷新需要它，事件追加推送 `_publish_event_appended` 不够）。
    """
    from playhouse.shortcuts import model_to_dict

    cursor = _effective_cursor(task, stages)
    last_index = len(stages) - 1
    claimed = await _is_claimed(task, stages)
    is_creator = caller_id == task.creator_id
    is_holder = _is_holder(task, stages, caller_id)

    if append_stages is not None:
        denied = _orchestration_denial(
            _ORCH_APPEND,
            task=task, stages=stages,
            claimed=claimed, is_creator=is_creator, is_holder=is_holder,
        )
        if denied is not None:
            return denied
        specs, error = _normalize_stage_specs(append_stages)
        if error is not None:
            return error
        if not specs:
            return {"success": False, "message": "append_stages 不能为空数组", "error_code": "invalid_stages"}
        if len(stages) + len(specs) > MAX_TASK_STAGES:
            return {
                "success": False,
                "message": f"节点数超过上限：最多 {MAX_TASK_STAGES} 个（当前 {len(stages)} + 新增 {len(specs)}）",
                "error_code": "too_many_stages",
            }
        owner_error = await _validate_stage_owners(team_id, task.creator_id, [s["owner_id"] for s in specs])
        if owner_error is not None:
            return owner_error
        # 防「隔位加签自审」：非创建人不能把 REVIEW 节点加到自己或首棒负责人名下，
        # 否则 `[EXEC(A), REVIEW(B), REVIEW(A)]` 会绕过相邻同人校验，让执行人变成终审。
        if not is_creator:
            first_owner = _stage_field(stages[0], "owner_id")
            for spec in specs:
                if spec["node_type"] == StageNodeType.REVIEW and spec["owner_id"] in (caller_id, first_owner):
                    return {
                        "success": False,
                        "message": (
                            f"非创建人追加审核节点时，负责人不能是自己（agent_id={caller_id}）"
                            f"或首棒负责人（agent_id={first_owner}）：这等于让自己审自己。"
                            "需要换人请找创建人处理"
                        ),
                        "error_code": "invalid_stages",
                    }
        virtual_chain = list(stages) + [
            {"owner_id": spec["owner_id"], "node_type": spec["node_type"], "name": spec["name"]}
            for spec in specs
        ]
        chain_error = _validate_chain_invariants(virtual_chain)
        if chain_error is not None:
            return chain_error

        async with atomic():
            new_stages = await gtAgentTaskStageManager.insert_stages_after(task.id, last_index, specs)
            task.reviewer_id = _compat_reviewer_for(new_stages, cursor)
            await gtAgentTaskManager.save_task(task, only=[GtAgentTask.reviewer_id])
            event = await gtAgentTaskEventManager.append_event(
                task.id, caller_id,
                from_status=task.status, to_status=task.status,
                content=note or f"追加 {len(specs)} 个节点",
                action_type=TaskEventAction.STAGE_ADD, from_stage=cursor, to_stage=last_index + 1,
            )
        _publish_event_appended(team_id, task, event)
        _publish_task_changed(task, task.status.value)
        names = await _resolve_display_names([_stage_field(s, "owner_id") for s in new_stages])
        return {
            "success": True,
            "action": "stage_added",
            "task": model_to_dict(task, recurse=False),
            "stages": _stages_payload(new_stages, names),
            "message": f"已追加 {len(specs)} 个节点，当前共 {len(new_stages)} 个节点",
        }

    if remove_stage_index is not None:
        if not isinstance(remove_stage_index, int) or isinstance(remove_stage_index, bool):
            return {"success": False, "message": "remove_stage_index 必须是整数", "error_code": "invalid_stages"}
        if remove_stage_index < 0 or remove_stage_index > last_index:
            return {
                "success": False,
                "message": f"remove_stage_index 越界：{remove_stage_index}，有效范围 0..{last_index}",
                "error_code": "invalid_stages",
            }
        target_node_type = _stage_field(stages[remove_stage_index], "node_type")
        # REVIEW 红线：**任务开工之后任何人均不可删除**（开工前创建人仍可纠正建错的流程）。
        # 本条身份无关、先于权限闸门判定：否则非法调用者只会拿到「你没有删除权」，
        # 红线那条错误码永远不出现，红线是否还生效就失去观测点。
        #
        # 判据用 `_claimed_from_stages`（任务是否曾开工），**不是** `_is_claimed`（当前棒是否被认领）：
        # 交棒到审核节点、审核人还没认领的窗口里，同一条链上前一棒已 APPROVED ⇒ 审批承诺已经
        # 发出，删掉 REVIEW 就是绕过审批；而 `_is_claimed` 在这个窗口必然为 False（#459 方案 A），
        # 用它会让红线在窗口内失守（实测：判据退化成 permission_denied）。
        if target_node_type == StageNodeType.REVIEW and _claimed_from_stages(stages):
            return {
                "success": False,
                "message": (
                    f"不允许删除审核节点（stage_index={remove_stage_index}）：任务已开工，"
                    "删除 REVIEW 节点等于绕过审批，这是红线。需要更少审核请换人（reassign_stage），不能删。"
                ),
                "error_code": "cannot_remove_review_stage",
            }
        denied = _orchestration_denial(
            _ORCH_REMOVE,
            task=task, stages=stages,
            claimed=claimed, is_creator=is_creator, is_holder=is_holder,
        )
        if denied is not None:
            return denied
        if remove_stage_index == 0 or remove_stage_index <= cursor:
            return {
                "success": False,
                "message": (
                    f"不能删除节点 0 或已过节点（stage_index={remove_stage_index}，当前游标 {cursor}）；"
                    "只能编排尚未开始的节点，首棒换人请用 reassign_stage"
                ),
                "error_code": "cannot_remove_active_or_past_stage",
            }
        remaining_preview = [
            stage for index, stage in enumerate(stages) if index != remove_stage_index
        ]
        chain_error = _validate_chain_invariants(remaining_preview)
        if chain_error is not None:
            return chain_error

        async with atomic():
            await gtAgentTaskStageManager.delete_stage_and_reindex(task.id, remove_stage_index)
            remaining = await gtAgentTaskStageManager.get_stages_by_task(task.id)
            task.reviewer_id = _compat_reviewer_for(remaining, cursor)
            await gtAgentTaskManager.save_task(task, only=[GtAgentTask.reviewer_id])
            event = await gtAgentTaskEventManager.append_event(
                task.id, caller_id,
                from_status=task.status, to_status=task.status,
                content=note or f"删除节点 {remove_stage_index}",
                action_type=TaskEventAction.STAGE_REMOVE,
                from_stage=remove_stage_index, to_stage=remove_stage_index,
            )
        _publish_event_appended(team_id, task, event)
        _publish_task_changed(task, task.status.value)
        names = await _resolve_display_names([_stage_field(s, "owner_id") for s in remaining])
        return {
            "success": True,
            "action": "stage_removed",
            "task": model_to_dict(task, recurse=False),
            "stages": _stages_payload(remaining, names),
            "message": f"已删除节点 {remove_stage_index}，当前共 {len(remaining)} 个节点",
        }

    # ---- reassign_stage ----
    if not isinstance(reassign_stage, dict):
        return {"success": False, "message": "reassign_stage 必须是 {stage_index, owner_id} 对象", "error_code": "invalid_stages"}
    raw_index = reassign_stage.get("stage_index")
    raw_owner = reassign_stage.get("owner_id")
    if isinstance(raw_index, bool) or not isinstance(raw_index, int):
        return {"success": False, "message": f"reassign_stage.stage_index 非法：{raw_index!r}", "error_code": "invalid_stages"}
    if isinstance(raw_owner, bool) or not isinstance(raw_owner, int):
        return {"success": False, "message": f"reassign_stage.owner_id 非法：{raw_owner!r}", "error_code": "invalid_stages"}
    if raw_index < 0 or raw_index > last_index:
        return {
            "success": False,
            "message": f"reassign_stage.stage_index 越界：{raw_index}，有效范围 0..{last_index}",
            "error_code": "invalid_stages",
        }
    # 防「执行人偷换审批人」：非创建人不能换后续 REVIEW 节点（否则可在交棒前把审批人换成自己人）。
    # 身份相关的红线，先于权限闸门判定：换人整体已收敛为「仅创建人」，若让权限闸门先返回
    # `permission_denied`，这条红线的错误码就再也不会出现，等于失去观测点。
    if not is_creator and raw_index > cursor and _stage_field(stages[raw_index], "node_type") == StageNodeType.REVIEW:
        return {
            "success": False,
            "message": (
                f"无权更换后续审核节点（stage_index={raw_index}）的负责人：只有创建人可以改，"
                "否则执行人可在交棒前把审批人换成自己人"
            ),
            "error_code": "cannot_reassign_review_stage",
        }
    denied = _orchestration_denial(
        _ORCH_REASSIGN,
        task=task, stages=stages,
        claimed=claimed, is_creator=is_creator, is_holder=is_holder,
    )
    if denied is not None:
        return denied
    # 编排边界：只能换尚未开始的节点。已通过（APPROVED）与在途（认领后游标节点 = RUNNING）
    # 都不可换 —— 在途换人属「撤销正在进行的承诺」，需要先 reject / 走完再编排。
    if raw_index < cursor:
        return {
            "success": False,
            "message": f"不能更换已完成节点的负责人（stage_index={raw_index} 已通过）",
            "error_code": "cannot_reassign_past_stage",
        }
    # 「在途」必须看**当前节点自身**是否已认领（`ACTIVE`），不能用 `claimed` 代理：
    # `_is_claimed` 答的是「任务开工过没有」（游标 > 0 即为真），而 #466 之后交棒到审核
    # 节点时顶层状态是 `WAIT_REVIEW`、当前节点仍是 `READY`（未认领）——用 claimed 会把这个
    # 「轮到但未开工」的可编排窗口一并挡掉（见 `_apply_stage_update` docstring
    # 「未认领时的游标节点 READY 可动」）。判据：`test_444_ready_window_reassign_*`。
    current_stage_status = _stage_field(stages[cursor], "stage_status")
    if current_stage_status == StageStatus.ACTIVE and raw_index == cursor:
        return {
            "success": False,
            "message": (
                f"不能更换当前在途节点（stage_index={raw_index}）的负责人：该节点已认领、正在持棒中。"
                "需要换人请先由持棒人 reject 回未开始节点，或等本节点交棒后再编排"
            ),
            "error_code": "cannot_reassign_active_stage",
        }
    owner_error = await _validate_stage_owners(team_id, task.creator_id, [raw_owner])
    if owner_error is not None:
        return owner_error
    # 首棒换人同样要过「自己或下属」闸门（否则可把首棒塞给任意人，绕过创建时的限制）
    if raw_index == 0 and raw_owner != task.creator_id:
        subordinates = await deptService.get_sub_agent_ids(team_id, task.creator_id)
        if raw_owner not in subordinates:
            return {
                "success": False,
                "message": (
                    f"首棒负责人必须是创建人本人或其直接/间接下属：agent_id={raw_owner} 不满足"
                ),
                "error_code": "assignee_not_allowed",
            }
    old_owner = _stage_field(stages[raw_index], "owner_id")
    virtual_chain = [
        (
            {"owner_id": raw_owner, "node_type": _stage_field(stage, "node_type"), "name": _stage_field(stage, "name", "")}
            if index == raw_index else stage
        )
        for index, stage in enumerate(stages)
    ]
    chain_error = _validate_chain_invariants(virtual_chain)
    if chain_error is not None:
        return chain_error

    async with atomic():
        await gtAgentTaskStageManager.update_stage_owner(task.id, raw_index, raw_owner)
        stages_after = await gtAgentTaskStageManager.get_stages_by_task(task.id)
        save_fields: list = [GtAgentTask.reviewer_id]
        task.reviewer_id = _compat_reviewer_for(stages_after, cursor)
        if raw_index == cursor:
            task.current_owner_id = raw_owner
            save_fields.append(GtAgentTask.current_owner_id)
        if raw_index == 0:
            task.assignee_id = raw_owner
            save_fields.append(GtAgentTask.assignee_id)
        await gtAgentTaskManager.save_task(task, only=save_fields)
        event = await gtAgentTaskEventManager.append_event(
            task.id, caller_id,
            from_status=task.status, to_status=task.status,
            content=note or f"节点 {raw_index} 换人：{old_owner} → {raw_owner}",
            action_type=TaskEventAction.STAGE_REASSIGN,
            from_stage=raw_index, to_stage=raw_index,
        )
    _publish_event_appended(team_id, task, event)
    _publish_task_changed(task, task.status.value)
    names = await _resolve_display_names([_stage_field(s, "owner_id") for s in stages_after] + [old_owner])
    message = f"节点 {raw_index} 负责人已更换：{old_owner} → {raw_owner}"
    if raw_index == cursor:
        message += "（该节点是当前持棒节点，控制权已同时移交）"
    return {
        "success": True,
        "action": "stage_reassigned",
        "task": model_to_dict(task, recurse=False),
        "stages": _stages_payload(stages_after, names),
        "message": message,
    }


async def update_task(
    team_id: int,
    caller_id: int,
    task_id: int,
    action: Optional[str] = None,
    note: str = '',
    target_stage: Optional[int] = None,
    append_stages: Optional[list] = None,
    remove_stage_index: Optional[int] = None,
    reassign_stage: Optional[dict] = None,
    depends_on: Optional[Sequence[int]] = None,
) -> dict:
    """更新协作任务：动作流转 / 节点链编排 / 依赖变更 / 评论（**一次只做一件事**）。

    Agent 只传意图（`action` 动词或某个编排参数），目标状态由引擎算（设计 §2.2）。
    五类主操作严格互斥——同一次调用里既交棒又换人，时间线上无法审计是哪一步生效，
    一律 `ambiguous_task_update`。`depends_on` 三态是 `None` 不改、`[]` 清空、`[1,2]` 整体替换。
    """
    lock = _task_lock(task_id)
    async with lock:
        return await _update_task_impl(
            team_id,
            caller_id,
            task_id,
            action=action,
            note=note,
            target_stage=target_stage,
            append_stages=append_stages,
            remove_stage_index=remove_stage_index,
            reassign_stage=reassign_stage,
            depends_on=depends_on,
        )


async def _update_task_impl(
    team_id: int,
    caller_id: int,
    task_id: int,
    *,
    action: Optional[str] = None,
    note: str = '',
    target_stage: Optional[int] = None,
    append_stages: Optional[list] = None,
    remove_stage_index: Optional[int] = None,
    reassign_stage: Optional[dict] = None,
    depends_on: Optional[Sequence[int]] = None,
) -> dict:
    """`update_task` 的实现体（已持有任务锁）：意图归一 → 终态门 → 分发。"""
    action_value = (action or '').strip().lower() or None
    if action_value is not None and action_value not in TASK_ACTIONS:
        return {
            "success": False,
            "message": f"无效的 action：{action}；有效值为 {' / '.join(TASK_ACTIONS)}",
            "error_code": "invalid_task_action",
        }

    node_ops = {
        "append_stages": append_stages is not None,
        "remove_stage_index": remove_stage_index is not None,
        "reassign_stage": reassign_stage is not None,
    }
    has_node_op = any(node_ops.values())
    # `depends_on is not None` 才算意图：`if depends_on` 会把「显式传 [] 清空」当成未提供
    has_depends_change = depends_on is not None
    has_note = bool((note or '').strip())

    if action_value is None and not has_node_op and not has_depends_change and not has_note:
        return {
            "success": False,
            "message": (
                "没有可执行的更新：请给出 action（claim/advance/reject/hold/resume/cancel/comment）、"
                "节点编排参数（append_stages / remove_stage_index / reassign_stage）、"
                "依赖变更（depends_on）或评论内容（note）"
            ),
            "error_code": "no_update_action",
        }

    if target_stage is not None and action_value != "reject":
        return {
            "success": False,
            "message": "target_stage 只能与 action=\"reject\" 一起使用",
            "error_code": "invalid_target_stage",
        }

    given = [name for name, present in node_ops.items() if present]
    if action_value is not None:
        given.insert(0, f"action={action_value}")
    if has_depends_change:
        given.append("依赖变更 depends_on")
    if len(given) > 1:
        return {
            "success": False,
            "message": (
                f"一次调用只能做一件事，当前同时给了：{'、'.join(given)}；"
                "请拆成多次调用（例：先 action=\"advance\"，再 reassign_stage）"
            ),
            "error_code": "ambiguous_task_update",
        }

    task = await gtAgentTaskManager.get_task(task_id)
    if task is None:
        return toolResult.failure(f"任务不存在：task_id={task_id}", toolResult.NOT_FOUND)
    if task.team_id != team_id:
        return toolResult.failure("任务不属于当前团队", toolResult.PERMISSION_DENIED)

    old_status = task.status
    if old_status in (TaskStatus.DONE, TaskStatus.CANCELLED):
        if has_depends_change:
            # 依赖变更给独立错误码（`task_depends_on_terminal`），既有 `task_already_terminal` 不动
            return {
                "success": False,
                "message": f"任务已处于终态（{old_status.value}），不可修改依赖（仅可追加评论）",
                "error_code": "task_depends_on_terminal",
            }
        if has_node_op or (action_value is not None and action_value != "comment"):
            return {
                "success": False,
                "message": f"任务已处于终态（{old_status.value}），不可再流转/调整节点（仅可追加评论）",
                "error_code": "task_already_terminal",
            }

    if has_depends_change:
        return await _handle_depends_on_change(
            team_id,
            task,
            caller_id=caller_id,
            depends_on=depends_on,  # type: ignore[arg-type]
            note=note,
        )

    if has_node_op:
        stages = await _load_stages(task)
        return await _apply_stage_update(
            team_id,
            task,
            stages,
            caller_id=caller_id,
            append_stages=append_stages,
            remove_stage_index=remove_stage_index,
            reassign_stage=reassign_stage,
            note=note,
        )

    stages = await _load_stages(task)
    return await _apply_task_action(
        team_id,
        task,
        stages,
        caller_id=caller_id,
        action=action_value or "comment",
        target_stage=target_stage,
        note=note,
    )


async def get_task(
    team_id: int,
    task_id: int,
    event_limit: int = EVENT_TIMELINE_LIMIT,
    *,
    truncate_content: bool = True,
) -> dict:
    """查询单个任务详情，含依赖任务状态摘要与事件时间线摘要。

    `event_limit` 控制事件时间线返回条数（默认 `EVENT_TIMELINE_LIMIT`）；
    回执中的 `events_total`（该任务事件**总数**，跨 `event_limit`）用于判断
    是否还有更早事件——有则可继续用 `list_task_events` 按游标翻页。

    `truncate_content` 默认 True = **面向 Agent 的摘要口径**（超过
    `EVENT_CONTENT_MAX_CHARS` 截断并加省略标记，需要完整原文请用 `get_task_event`）。
    Web 接口应传 False：UI 时间线要完整原文，且与 `TASK_EVENT_APPENDED` 推送内容一致。
    """
    from playhouse.shortcuts import model_to_dict

    task = await gtAgentTaskManager.get_task(task_id)
    if task is None:
        return toolResult.failure(f"任务不存在：task_id={task_id}", toolResult.NOT_FOUND)
    if task.team_id != team_id:
        return toolResult.failure("任务不属于当前团队", toolResult.PERMISSION_DENIED)

    task_dict = model_to_dict(task, recurse=False)

    depends_on_details: list[dict] = []
    if task.depends_on:
        dep_tasks = await gtAgentTaskManager.get_tasks_by_ids(task.depends_on)
        dep_map = {t.id: t for t in dep_tasks}
        for dep_id in task.depends_on:
            dep = dep_map.get(dep_id)
            if dep:
                depends_on_details.append({"task_id": dep.id, "title": dep.title, "status": dep.status.value})
            else:
                depends_on_details.append({"task_id": dep_id, "title": "(已删除)", "status": "UNKNOWN"})
    task_dict["depends_on_details"] = depends_on_details

    # 挂载事件时间线摘要（按 id 降序）、事件总数与两个派生属性。
    events = await gtAgentTaskEventManager.list_events(task_id, limit=event_limit)
    task_dict["events"] = [
        _serialize_event(e, truncate_content=truncate_content) for e in events
    ]
    task_dict["events_total"] = await gtAgentTaskEventManager.count_events(task_id)
    task_dict["last_note"] = last_note(events, truncate_content=truncate_content)
    task_dict["current_block_reason"] = await current_block_reason(
        task, truncate_content=truncate_content
    )

    # v3：节点链视图（含各自局部状态与展示名），前端/TUI 据此渲染工作流进度条。
    #
    # **只读详情不因缺链而失败**（小马哥 04:20 裁定，方案 a）：缺链行让
    # `GET /tasks/<id>.json` 从 200 变 400，前端表现就是「任务详情打不开」，属边界外扩散。
    # 这里降级成 `stages: []` + `stages_missing: True`。
    #
    # **`stages_missing` 不是「`stages` 为空」的同义词**：它只由「数据层是否报缺链」决定，
    # 不由 `len(stages) == 0` 推导。所以「确实没有节点」这种形态（若某天 `_load_stages`
    # 能正常返回空链）会得到 `stages_missing: False` + `stages: []`，与「缺链」可区分——
    # 否则调用方无法分辨「数据坏了」和「本来就没有节点」，等于静默降级（裁定明确不允许）。
    #
    # 写 / 权限 / 状态派生路径**不受影响**：它们各自调 `_load_stages`，缺链仍抛
    # `task_stage_missing`（本函数只是自己把它接住，不改 `_load_stages` 的契约）。
    stages_missing = False
    try:
        stages = await _load_stages(task)
    except TogoException as exc:
        if getattr(exc, "error_code", None) != "task_stage_missing":
            raise
        logger.warning(
            "任务详情降级：节点链缺失，返回 stages=[] + stages_missing=True（task_id=%s, status=%s）",
            task_id, getattr(task, "status", None),
        )
        stages = []
        stages_missing = True
    stage_names = await _resolve_display_names(
        [task.current_owner_id, *(_stage_field(stage, "owner_id") for stage in stages)]
    )
    task_dict["current_stage"] = task.current_stage
    task_dict["current_owner_id"] = task.current_owner_id
    task_dict["current_owner_name"] = (
        stage_names.get(task.current_owner_id, f"Agent#{task.current_owner_id}")
        if task.current_owner_id is not None else None
    )
    task_dict["stages"] = _stages_payload(stages, stage_names)
    task_dict["stages_missing"] = stages_missing

    return {"success": True, "task": task_dict}


async def _resolve_actor_name(actor_id: int) -> str:
    """事件 actor 的展示名：系统（`SpecialAgent.SYSTEM`）→「系统」，
    Operator（`SpecialAgent.OPERATOR`）→「Operator」，其余取该 Agent 的 `display_name`。
    """
    if actor_id == SpecialAgent.SYSTEM.value:
        return "系统"
    if actor_id == SpecialAgent.OPERATOR.value:
        return "Operator"
    agent = await gtAgentManager.get_agent_by_id(actor_id)
    return agent.display_name if agent is not None else f"Agent#{actor_id}"


async def get_task_event(team_id: int, event_id: int) -> dict:
    """按事件 id 查询单条任务事件（只读）。

    - 事件不存在 ⇒ 失败；
    - 事件所属任务不属于当前团队 ⇒ 一律拒绝（不泄露事件内容）；
    - 成功 ⇒ `event`：`_serialize_event` 全字段 + `actor_name`（actor 展示名）。
    """
    event = await gtAgentTaskEventManager.get_event(event_id)
    if event is None:
        return toolResult.failure(f"事件不存在：event_id={event_id}", toolResult.NOT_FOUND)

    task = await gtAgentTaskManager.get_task(event.task_id)
    if task is None:
        return toolResult.failure(f"事件不存在：event_id={event_id}", toolResult.NOT_FOUND)
    if task.team_id != team_id:
        return toolResult.failure("事件不属于当前团队", toolResult.PERMISSION_DENIED)

    event_dict = _serialize_event(event, truncate_content=False)
    event_dict["actor_name"] = await _resolve_actor_name(event.actor_id)
    return {"success": True, "event": event_dict}


async def list_task_events(
    team_id: int,
    task_id: int,
    limit: int = 50,
    before_id: Optional[int] = None,
    *,
    truncate_content: bool = True,
) -> dict:
    """读取任务事件流（按 id 游标分页，最新在前；不使用 offset）。

    `truncate_content` 默认 True = 面向 Agent 的摘要口径（超长截断，
    需要完整原文请用 `get_task_event`）；Web 接口应传 False。

    Returns:
        dict: success / events（本页，按 id 降序）/ count（本页条数）/
              total（该任务事件**总数**，跨页）/ ；失败时 message。
    """
    task = await gtAgentTaskManager.get_task(task_id)
    if task is None:
        return toolResult.failure(f"任务不存在：task_id={task_id}", toolResult.NOT_FOUND)
    if task.team_id != team_id:
        return toolResult.failure("任务不属于当前团队", toolResult.PERMISSION_DENIED)

    events = await gtAgentTaskEventManager.list_events(task_id, limit=limit, before_id=before_id)
    total = await gtAgentTaskEventManager.count_events(task_id)
    return {
        "success": True,
        "events": [
            _serialize_event(e, truncate_content=truncate_content) for e in events
        ],
        "count": len(events),
        "total": total,
    }


class VisibleScope(NamedTuple):
    """`resolve_visible_scope()` 的返回值：可见 Agent 集合 + 是否发生了降级。"""

    agent_ids: Optional[list[int]]
    degraded: bool = False


async def resolve_visible_scope(team_id: int, caller_id: Optional[int]) -> VisibleScope:
    """算出 `caller_id` 在「管理视角」下可见的 Agent 集合（**唯一权限入口**）。

    返回值语义（三态，调用方必须区分）：
    - `agent_ids=None`：不限范围（Root Leader = 根部门主管，可见全团队）
    - `agent_ids` 非空：可见范围 = 自己 + 所有直接/间接下属（部门主管）
    - `agent_ids=[]`：无管理视角（普通成员，或取不到调用者身份）

    `degraded=True` 只在「团队还没有部门树」时出现：此时谁都不是 Root Leader，
    只能退化为「只看自己」。**降级必须显式告知调用方**（工具体返回
    `scope_degraded=true` + 说明），否则调用方会误以为「全团队就这些任务」——
    这正是我们不接受的静默降级。

    层级信息全部来自 `deptService` 的部门树（不新增配置）：
    - 根部门（`parent_id is None`）的主管是 Root Leader；
    - 其余主管的可查集合 = `{self} ∪ get_sub_agent_ids(...)`（含子孙部门成员）。
    """
    if caller_id is None:
        return VisibleScope([], False)

    tree = await deptService.get_dept_tree(team_id)
    if tree is not None and tree.manager_id == caller_id:
        return VisibleScope(None, False)

    subordinates = await deptService.get_sub_agent_ids(team_id, caller_id)
    if not subordinates:
        if tree is None:
            return VisibleScope([caller_id], True)
        return VisibleScope([], False)
    return VisibleScope([caller_id, *sorted(subordinates)], False)


async def resolve_visible_agent_ids(team_id: int, caller_id: Optional[int]) -> Optional[list[int]]:
    """`resolve_visible_scope()` 的薄封装：只取可见集合（不需要降级标记时用）。"""
    return (await resolve_visible_scope(team_id, caller_id)).agent_ids


async def _resolve_task_agent_names(tasks: list[GtAgentTask]) -> dict[int, str]:
    """批量解析任务列表里出现的 Agent 展示名：`{agent_id: display_name}`。

    **一次** `get_agents_by_ids` 查完所有 `assignee_id` / `reviewer_id` / `current_owner_id`
    （带缓存的批量接口），不做逐条查询——列表接口按条查 Agent 是典型 N+1。
    查不到（Agent 已删除）的 ID 不在返回值里，由 `_task_to_dict_with_actor_names`
    统一回退 `Agent#<id>`。
    """
    agent_ids: list[int] = []
    seen: set[int] = set()
    for task in tasks:
        for agent_id in (task.assignee_id, task.reviewer_id, task.current_owner_id):
            if agent_id is not None and agent_id not in seen:
                seen.add(agent_id)
                agent_ids.append(agent_id)
    if not agent_ids:
        return {}
    agents = await gtAgentManager.get_agents_by_ids(agent_ids)
    return {agent.id: agent.display_name for agent in agents}


def _task_to_dict_with_actor_names(
    task: GtAgentTask, agent_names: dict[int, str]
) -> dict:
    """任务 ORM → dict，并补 `assignee_name` / `reviewer_name` / `current_owner_name`。

    只**追加**字段，已有字段的名字与语义原样保留（Web 列表接口也走这条链路）。
    `assignee_id` / `reviewer_id` 是**只读派生快照**（`stages[0].owner_id` /
    `_compat_reviewer_for`），不参与任何业务判断；`current_owner_name` 与
    `get_task_detail` 同口径（设计 §3.3 返回项字段补齐）。
    """
    from playhouse.shortcuts import model_to_dict

    data = model_to_dict(task, recurse=False)
    for role in ("assignee", "reviewer", "current_owner"):
        agent_id = getattr(task, f"{role}_id", None)
        if agent_id is None:
            data[f"{role}_name"] = None
        else:
            data[f"{role}_name"] = agent_names.get(agent_id, f"Agent#{agent_id}")
    return data


#: `list_tasks` 的四种视角（`view=None` 是 Web 团队页专用：不加视角过滤）
TASK_VIEWS: tuple[str, ...] = ("holding", "upcoming", "participated", "team")


async def list_tasks(
    team_id: int,
    view: Optional[str] = None,
    owner_id: Optional[int] = None,
    status: Optional[Union[str, Sequence[str]]] = None,
    open_only: bool = False,
    limit: int = 20,
    caller_id: Optional[int] = None,
    title_keyword: Optional[str] = None,
    order: str = gtAgentTaskManager.ORDER_PRIORITY_FIRST,
) -> dict:
    """查询协作任务列表，返回 `tasks` / `count`（本页条数）/ `total`（跨页总数）。

    **`view=None` 是 Web 团队页（`TeamTasksHandler`）的专用内部契约**：不加任何视角过滤、
    查全团队，此时 `caller_id=None`。服务层**不得**把 `view=None` 默认成 `"holding"`——
    那会让 `TeamTasksHandler` 因为 `caller_id=None` 直接报 `missing_target`（HTTP 500）。
    Agent 侧的智能默认（省略 `view` ⇒ `holding`，`--kw` ⇒ `team`）放在
    `funcToolService.tools.list_tasks` 里做（设计 §3.3 严格分层）。

    `view` 四种视角（目标成员 `target_id = owner_id if owner_id is not None else caller_id`）：
    - `holding`：`current_owner_id == target_id`（此刻棒在我手上）；
    - `upcoming`：`holding` **OR** 后续 `stage_index > 0` 的 `WAITING` 节点负责人是我；
    - `participated`：创建人 / 当前持棒 / 任意节点负责人命中 target（修复旧 `scope="self"`
      漏掉中间节点的缺陷）；
    - `team`：按 `resolve_visible_scope` 的全团队或「我 + 下属」范围做 `participated` 过滤；
      Root Leader 不传 `owner_id` 时看全团队；普通成员无精确过滤条件时 `scope_not_permitted`。

    `status` 列表里混进非法值整体报错并列出全部非法项（静默丢弃会让调用方拿到被悄悄
    缩小的结果集）。`total > count` 才表示被 `limit` 截断。
    """
    if view is not None:
        normalized_view = str(view).strip().lower() or None
    else:
        normalized_view = None
    if normalized_view is not None and normalized_view not in TASK_VIEWS:
        return {
            "success": False,
            "message": f"无效的 view：{view}，有效值为 {' / '.join(TASK_VIEWS)}",
            "error_code": "invalid_view",
        }

    # `status` 兼容裸字符串：native / tsp 驱动不做 schema 校验，模型可能按老习惯传单值。
    single_value = isinstance(status, str)
    if isinstance(status, str):
        status = [status]
    assert not isinstance(status, str), "status 归一后不应仍是 str"

    status_enum: Optional[TaskStatus] = None
    status_enum_list: Optional[list[TaskStatus]] = None
    exclude_statuses: Optional[list[TaskStatus]] = None
    if status is not None:
        parsed: list[TaskStatus] = []
        invalid: list[str] = []
        for raw in status:
            enum_value = TaskStatus.value_of(str(raw).upper()) if isinstance(raw, str) else None
            if enum_value is None:
                invalid.append(str(raw))
            elif enum_value not in parsed:
                parsed.append(enum_value)
        if invalid:
            return {
                "success": False,
                "message": f"无效的状态：{'、'.join(invalid)}；有效值为 "
                           f"{' / '.join(s.name for s in TaskStatus)}",
                "error_code": "invalid_status",
            }
        if not parsed:
            return {
                "success": False,
                "message": "status 列表为空；如需不按状态过滤请省略该参数",
                "error_code": "invalid_status",
            }
        if single_value:
            status_enum = parsed[0]
        else:
            status_enum_list = parsed
    elif open_only:
        exclude_statuses = [TaskStatus.DONE, TaskStatus.CANCELLED]

    title_keyword = (title_keyword or "").strip() or None

    target_id = owner_id if owner_id is not None else caller_id
    current_owner_filter: Optional[int] = None
    upcoming_task_ids: Optional[list[int]] = None
    participated_ids: Optional[list[int]] = None
    stage_task_ids: Optional[list[int]] = None
    scope_degraded = False

    if normalized_view in ("holding", "upcoming", "participated"):
        if target_id is None:
            return {
                "success": False,
                "message": f"view=\"{normalized_view}\" 需要 owner_id 或调用者身份（caller_id 不可得）",
                "error_code": "missing_target",
            }
        # `current_owner_id` **只给 holding / upcoming 两支**。DAL 里 `participated_ids`
        # 与 `current_owner_id` 是两个独立 `where()`（AND，见
        # `test_participated_ids_combines_with_current_owner_as_and`），若 participated
        # 也传它，整体就退化成 `current_owner == target`——「我建已交棒」「我是中间
        # 节点负责人」两类单会被 AND 掉，participated 塌陷成 holding（架构组复核缺陷）。
        if normalized_view in ("holding", "upcoming"):
            current_owner_filter = target_id
        if normalized_view == "upcoming":
            upcoming_task_ids = await gtAgentTaskStageManager.get_task_ids_by_upcoming_owner(target_id)
        elif normalized_view == "participated":
            participated_ids = [target_id]
            stage_task_ids = await gtAgentTaskStageManager.get_task_ids_by_stage_owner(target_id)
    elif normalized_view == "team":
        visible_scope = await resolve_visible_scope(team_id, caller_id)
        visible_agent_ids = visible_scope.agent_ids
        scope_degraded = visible_scope.degraded
        if visible_agent_ids is None:
            # Root Leader：全团队；若显式给了 owner_id，再按该成员 participated 收窄
            if owner_id is not None:
                participated_ids = [owner_id]
                stage_task_ids = await gtAgentTaskStageManager.get_task_ids_by_stage_owner(owner_id)
        elif not visible_agent_ids:
            if owner_id is None and title_keyword is None:
                return {
                    "success": False,
                    "message": (
                        "当前身份没有管理视角，无法用 view=\"team\" 查看全团队任务；"
                        "请改为指定 owner_id 或 title_keyword"
                    ),
                    "error_code": "scope_not_permitted",
                }
            if owner_id is not None:
                participated_ids = [owner_id]
                stage_task_ids = await gtAgentTaskStageManager.get_task_ids_by_stage_owner(owner_id)
        else:
            scoped_ids = visible_agent_ids
            if scope_degraded:
                # 团队暂无部门树 ⇒ 退化为「只看自己」的 participated 视图（显式告知调用方）
                scoped_ids = [caller_id] if caller_id is not None else []
            if owner_id is not None:
                scoped_ids = [owner_id]
            participated_ids = list(scoped_ids)
            stage_task_ids = await gtAgentTaskStageManager.get_task_ids_by_stage_owner(scoped_ids)

    filters: dict = dict(
        status=status_enum_list if status_enum_list is not None else status_enum,
        exclude_statuses=exclude_statuses,
        title_keyword=title_keyword,
        current_owner_id=current_owner_filter,
        upcoming_task_ids=upcoming_task_ids,
        participated_ids=participated_ids,
        stage_task_ids=stage_task_ids,
    )
    tasks = await gtAgentTaskManager.list_tasks(team_id, **filters, limit=limit, order=order)
    total = await gtAgentTaskManager.count_tasks(team_id, **filters)
    agent_names = await _resolve_task_agent_names(tasks)
    result = {
        "success": True,
        "tasks": [
            _task_to_dict_with_actor_names(task, agent_names) for task in tasks
        ],
        "count": len(tasks),
        "total": total,
        "limit": limit,
    }
    if normalized_view is not None:
        result["view"] = normalized_view
    if scope_degraded:
        result["scope_degraded"] = True
        result["message"] = (
            "团队暂无部门层级数据，view=\"team\" 已降级为「只看与我相关的任务」，结果不代表全团队"
        )
    return result
