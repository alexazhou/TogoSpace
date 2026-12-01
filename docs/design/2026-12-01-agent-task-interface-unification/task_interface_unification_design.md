# Agent 任务接口统一方案（去单节点兼容逻辑、收敛为纯单棒接力模型）

> **状态**：方案设计已确认，待实施  
> **前置基线**：
> - [Agent 任务系统 v3 产品文档](../2026-11-14-agent-task-system-v3/step1_product.md)
> - [Agent 任务系统 v3 技术设计](../2026-11-14-agent-task-system-v3/step2_technical.md)
> - [Console CLI 元数据收敛设计](../2026-11-20-console-tool-metadata/console_tool_metadata_design.md)

---

## 1. 背景与第一性原理分析

### 1.1 问题背景：新老两套模型并存导致接口割裂

在 v3 引入多节点工作流（`agent_task_stages`）后，底层存储虽已通过 `0022_add_agent_task_stages.sql` 全量物化为有序节点链，但**提供给 Agent 的工具接口、服务层分支、系统提示词与回合门禁**为了向下兼容 v2（固定 `1 执行人 + 0/1 验收人`），把新老两套心智模型混装在同一组接口中：

| 模块 / 接口 | 老逻辑残留（v2 单节点/单审心智） | 新逻辑（v3 多节点单棒接力心智） | 混杂后果 |
| --- | --- | --- | --- |
| `create_task` | `assignee_id` + `reviewer_id` | `assignee_id`（节点 0）+ `stages`（节点 `1..N`） | 两套定义审核的方式互斥（`ambiguous_task_stages`）；`stages[0]` 落库实际变成 `stage_index=1`，造成后续下标 `+1` 偏移陷阱 |
| `update_task` | `new_status`（猜状态）、`reviewer_id`、`clear_fields=["reviewer_id"]` | `workflow_action`、`target_stage`、`append_stages`、`remove_stage_index`、`reassign_stage` | 单工具膨胀至 **11 个参数**；服务层需维护 `_plan_for_compat_transition` 与 `_handle_reviewer_change` 数百行翻译代码；多节点下传 `reviewer_id` 或 `new_status="DONE"` 直接报错 |
| `list_tasks` | `assignee`、`reviewer`、`scope="self"\|"team"`（无参默认自动补 `scope="self"`） | `mine=True`、`include_upcoming=True` | 5 个重叠过滤参数；默认 `scope="self"` 只查 `assignee_id \| reviewer_id`，既漏掉中间节点负责人，又把已交棒给他人的任务混入待办 |
| 唤醒复核门 & `finish_action` | 硬编码判 `assignee_id` 与 `is_task_reviewer` | 调度器 `get_first_active_task` 按 `current_owner_id` 唤醒 | **真实 Bug ①**：`[EXEC(A), EXEC(B), REVIEW(C)]` 棒传给 `B` 后，`B` 被唤醒却被 `_needs_task_attention` 当成无关人员直接跳过回合 |
| 任务通知模板 & 提示词 | `review_task_turn.j2` 写死“通过改 `DONE`，打回改 `IN_PROGRESS`” | 节点链要求逐级 `advance` / `reject` | **真实 Bug ②**：多级审核（初审 $\rightarrow$ 终审）中，初审按系统提示词调 `DONE` 100% 触发 `non_final_stage_cannot_done` 报错 |
| 搁置恢复逻辑 | `ON_HOLD → IN_PROGRESS` 写死目标状态 | 节点分 `EXECUTION` 与 `REVIEW` | **真实 Bug ③**：审核人在 `REVIEWING` 阶段搁置任务后恢复，状态错误变成 `IN_PROGRESS` |
| 创建即搁置权限判定 | `can_cancel` 与 `_apply_stage_update` 硬判 `status not in (PENDING, TODO)` 为“已认领” | 创建即搁置（`hold_on_create=True`）尚未被首棒认领 | **真实 Bug ④**：创建人给下属建 `ON_HOLD` 任务后，创建人自己既不能 `cancel`（报 `creator_cannot_cancel_after_claim`）也不能 `resume`（报 `permission_denied`） |

### 1.2 第一性原理推导

回到协作任务的本质，一个任务仅由 **3 个正交维度** 构成：

1. **前置依赖图（何时能发棒）**：`parent_id`（目标拆解树）+ `depends_on`（前置阻塞条件），决定任务处于 `PENDING` 还是 `TODO`。
2. **有序节点链（谁按什么顺序接力）**：长度 $N \ge 1$ 的有序数组 `stages[0 .. N-1]` + 唯一游标 `current_stage`。
3. **生命周期动作（这根棒此刻怎么动）**：对当前游标施加的**动词**（认领、交棒前进、打回、搁置、恢复、取消、评论）。

由此确立本次重构的 **3 条核心公理**：

- **公理 1（结构归一）**：单人无验收任务（`[EXECUTION(A)]`，$N=1$）与单人验收任务（`[EXECUTION(A), REVIEW(B)]`，$N=2$）不是独立模型，只是有序节点链的平凡特例。创建时统一使用单个 `stages` 数组表达全链（**形态 A**），彻底消除 `reviewer_id`、`assignee_id` 与下标偏移。
- **公理 2（状态只读派生）**：顶层 `TaskStatus`（`PENDING / TODO / IN_PROGRESS / REVIEWING / ON_HOLD / DONE / CANCELLED`）是**游标位置 + 当前节点类型 + 阻塞标志的只读投影（Projection）**，绝不作为 Agent 的输入参数。Agent 只传意图动作 `action`，目标状态由引擎唯一计算得出。
- **公理 3（控制权唯一真值）**：唤醒、复核、流转门禁与待办查询一律以 `current_owner_id`（当前持棒人）与 `creator_id`（创建人）为唯一真值，彻底废除业务判断对 `assignee_id` / `reviewer_id` 的依赖。

### 1.3 为什么可以零包袱直接去掉老逻辑（且零新增数据库 Migrate）？

1. **所有写入口仅面向 Agent**：路由层（`src/route.py`）无任何人类直接写任务的 HTTP POST/PUT 接口，全部写操作均经由 Agent 工具（`create_task` / `update_task` 及 `console task ...`）。LLM 每轮根据当前下发的 Tool Schema 与 Prompt 生成调用，不存在“旧版外部客户端兼容”问题。
2. **存量数据早已完成迁移，本次硬约束“零新增 Migrate”**：
   - `0022` 迁移已将所有历史任务回填至 `agent_task_stages` 并填充 `current_stage` / `current_owner_id`。
   - DAL 层 `gtAgentTaskStageManager.create_stages`（`:31`）的 `stage_status` 默认值**本来就是 `WAITING`**，此前只是 `taskService.create_task` 显式写死了 `ACTIVE`。删掉该显式覆盖即可让新建任务首节点初始为 `WAITING`，**零 Schema 变更、零新增 SQL 迁移文件**。
   - 存量 `0022` 回填产生的 `stages[0].stage_status == 'ACTIVE'`（含历史 `PENDING / TODO / 创建即 ON_HOLD` 行）在服务层通过统一的 `await _is_claimed(task, stages)` 结合事件表 `to_status IN ('IN_PROGRESS', 'REVIEWING')` 精确消解（详见 §2.2），无需回填脚本。
3. **前端与 TUI 零破坏**：数据库主表 `agent_tasks` 内部继续保留 `assignee_id`（恒同步为 `stages[0].owner_id`）与 `reviewer_id`（同步为当前或末级 `REVIEW` 节点 `owner_id`）作为**只读派生快照列**，Web 前端与 TUI 的只读展示接口无需改动即可平滑工作。

---

## 2. 统一后的核心模型与状态机

### 2.1 节点链定义与简写规则（形态 A）

每个任务由非空有序节点数组 `stages[0 .. N-1]`（$1 \le N \le 20$）定义，数组下标严格对应 `stage_index`（`0` 对齐，无偏移）：

| 位置 | 允许的输入形态 | 默认 `node_type` | 业务约束 |
| --- | --- | --- | --- |
| **`stages[0]`（首棒）** | 整数 `owner_id`，或 `{"owner_id": int, "node_type"?: "EXECUTION", "name"?: str}` | **`EXECUTION`** | **强制为 `EXECUTION`**（显式传 `"REVIEW"` 直接拒绝报 `invalid_stages`）；`owner_id` 必须是 `creator_id` 本人或其直接/间接下属（`assignee_not_allowed`） |
| **`stages[1 .. N-1]`（后续棒）** | 整数 `owner_id`，或 `{"owner_id": int, "node_type"?: "EXECUTION"\|"REVIEW", "name"?: str}` | **`REVIEW`** | `owner_id` 必须是本团队在职成员（`invalid_stage_owner`）；若某节点为 `REVIEW` 且与紧邻前序节点 `stages[i-1]` 为同一人，拒绝并报 `invalid_stages`（无需自己审核自己） |

> **全链不变量纯函数 `_validate_chain_invariants(chain)`**：  
> 任何产生或修改节点链的入口（**`create_task`、`append_stages`、`remove_stage_index`、`reassign_stage`**）在写库前必须统一调用 `_validate_chain_invariants(chain)`，校验：
> 1. `len(chain) >= 1` 且 `chain[0].node_type == StageNodeType.EXECUTION`；
> 2. 对任意 $1 \le k < \text{len}(chain)$，若 `chain[k].node_type == StageNodeType.REVIEW`，则 `chain[k].owner_id != chain[k - 1].owner_id`（防止 `remove_stage_index` 删掉中间节点、或 `reassign_stage` 换人后与前/后节点撞成相邻同人自审）。
> - **存量兼容策略**：只拦新写与本次操作触及的链结构；不写迁移脚本追溯未改动的历史存量任务。

典型场景写法一目了然：
- **单人执行（无验收）**：`stages=[5]` $\rightarrow$ `[0: EXEC(5)]`
- **单人执行 + 单人验收**：`stages=[5, 7]` $\rightarrow$ `[0: EXEC(5), 1: REVIEW(7)]`
- **开发 + 初审 + 终审**：`stages=[5, 7, 9]` $\rightarrow$ `[0: EXEC(5), 1: REVIEW(7), 2: REVIEW(9)]`
- **多段执行接力 + 验收**：`stages=[{"owner_id": 5, "name": "后端"}, {"owner_id": 6, "node_type": "EXECUTION", "name": "前端联调"}, {"owner_id": 7, "name": "测试验收"}]`

### 2.2 动作驱动状态机（Action $\rightarrow$ Projection）

Agent 不再指定 `new_status`，所有生命周期流转统一通过 `action` 触发：

```mermaid
flowchart LR
    PENDING["PENDING<br/>(前置依赖未完成)"] -->|依赖全 DONE 自动推进| TODO["TODO<br/>(待首棒认领)"]
    TODO -->|"claim (或调度自动认领)"| ACTIVE
    TODO -->|"advance (节点0一步完成)"| NEXT_OR_DONE{"k < N-1 ?"}

    subgraph WF["工作流运行态（谁拿棒，谁说话）"]
        direction LR
        ACTIVE["持棒运行中<br/>EXECUTION → IN_PROGRESS<br/>REVIEW → REVIEWING"]
        ACTIVE -->|"hold"| ON_HOLD["ON_HOLD<br/>(已搁置)"]
        ON_HOLD -->|"resume<br/>(按当前节点类型还原状态)"| ACTIVE
        ACTIVE -->|"advance"| NEXT_OR_DONE
        NEXT_OR_DONE -->|"是：进入 k+1"| ACTIVE
        ACTIVE -.->|"reject (target_stage=0..k-1)"| ACTIVE
    end

    NEXT_OR_DONE -->|"否：k == N-1"| DONE(["DONE (已完成)"])
    PENDING & TODO -->|"cancel (仅创建人)"| CANCELLED(["CANCELLED (已取消)"])
    ACTIVE & ON_HOLD -->|"cancel (认领后仅当前持棒人)"| CANCELLED
```

#### 全部 `action` 的前置条件、权限与状态派生表

> **判定任务“是否已认领（`claimed`）”的全仓唯一函数 `await _is_claimed(task, stages) -> bool`（零 Migrate 精确口径）**：  
> 全仓 **5 处消费点**（`can_cancel`、`_apply_stage_update`、`hold / resume / cancel` 权限裁定、以及 `agentTurnRunner` 注入给 `task_turn.j2` 的 `can_cancel` 提示）**必须同源调用 `_is_claimed`**，严禁再写 `task.status not in (PENDING, TODO)`。判定逻辑：
> 1. 若 `task.status in (TaskStatus.PENDING, TaskStatus.TODO)` $\rightarrow$ 返回 **`False`**（直接屏蔽 `0022` 回填导致存量 `PENDING/TODO` 行 `stages[0].stage_status == ACTIVE` 的历史值）；
> 2. 若 `task.status in (TaskStatus.IN_PROGRESS, TaskStatus.REVIEWING)` 或 `_effective_cursor(task, stages) > 0` $\rightarrow$ 返回 **`True`**；
> 3. 唯一歧义态 `task.status == TaskStatus.ON_HOLD` 且 `_effective_cursor(task, stages) == 0`：
>    - 若 `stages[0].stage_status == StageStatus.WAITING` $\rightarrow$ 返回 **`False`**（所有新建任务 `hold_on_create=True` 或认领前搁置均 O(1) 命中此分支）；
>    - 若 `stages[0].stage_status == StageStatus.ACTIVE`（新任务认领后搁置，或 `0022` 存量回填的创建即搁置）$\rightarrow$ 执行一次单索引查询 `EXISTS (SELECT 1 FROM agent_task_events WHERE task_id = ? AND to_status IN ('IN_PROGRESS', 'REVIEWING') LIMIT 1)`：
>      - 存在 $\rightarrow$ 返回 **`True`**（历史上只有持棒人认领/流转才能产生 `to_status IN ('IN_PROGRESS', 'REVIEWING')` 事件；注：只查 `to_status`，不查 `0022` 前为 `NULL` 的 `action_type`）；
>      - 不存在 $\rightarrow$ 返回 **`False`**（存量“创建即搁置且从未认领”的任务）；
>    - 其余脏值（如 `stages[0].stage_status == StageStatus.APPROVED`）或查库异常 $\rightarrow$ **fail-closed 返回 `True`**（宁可限制创建人取消，绝不放开误删在途任务的权限口子）。
> - **核心耦合不变量（须写入 `_is_claimed` docstring 与单测）**：「凡 `to_status IN ('IN_PROGRESS', 'REVIEWING')` 的事件，必然代表任务已被认领开工」。因此当创建人 `resume` 一张未认领（`not claimed`）的 `ON_HOLD` 任务时，派生出的 `to_status` **必须是 `TODO`（有未完成依赖则为 `PENDING`）**，绝不能写成 `IN_PROGRESS`；并且 `reject` 打回 `target_stage=0` 时 `stages[0].stage_status` **必须保持 `ACTIVE`**（任务已开过工，`claimed` 恒为 `True`）。

| `action` | 允许的当前 `status` | 权限要求 | 节点与顶层 `status` 派生结果 | 事件 `action_type` |
| --- | --- | --- | --- | --- |
| `claim` | `TODO`，或依赖已全 `DONE` 的 `PENDING` | 仅 `current_owner_id`（节点 `0` 负责人） | `stages[0] = ACTIVE`，`status = IN_PROGRESS` | `CLAIM` |
| `advance` | `IN_PROGRESS`、`REVIEWING`、或 `TODO`（允许节点 `0` 顺手做完一步交棒，免多余 `claim`；`TODO` 下同样须校验前置依赖已全 `DONE`） | 仅 `current_owner_id` | 若 `k < N-1`：`stages[k]=APPROVED, stages[k+1]=ACTIVE, current_stage=k+1, current_owner_id=stages[k+1].owner_id`，`status` 按 `stages[k+1].node_type` 映射；<br>若 `k == N-1`：全部节点 `APPROVED`，`status = DONE`，触发下游依赖自动推进 | `ADVANCE` |
| `reject` | `IN_PROGRESS`、`REVIEWING`（且 `current_stage >= 1`，`note` 必填） | 仅 `current_owner_id` | 目标 `t = target_stage ?? 0`（`0 <= t < k`）；`stages[t]=ACTIVE`（即使 $t=0$ 也必须置 `ACTIVE`，保持 `claimed=True`），`stages[t+1..k]=WAITING`，`current_stage=t`，`current_owner_id=stages[t].owner_id`，`status` 按 `stages[t].node_type` 映射 | `REJECT` |
| `hold` | `PENDING`、`TODO`、`IN_PROGRESS`、`REVIEWING` | `not claimed`：`creator_id` 或 `current_owner_id`；<br>`claimed`：仅 `current_owner_id` | 游标与各节点 `stage_status` 不变，`status = ON_HOLD`（`note` 记为搁置原因） | `HOLD` |
| `resume` | `ON_HOLD` | `not claimed`：`creator_id` 或 `current_owner_id`；<br>`claimed`：仅 `current_owner_id` | ① 若仍有未完成依赖 $\rightarrow$ `PENDING`；<br>② 否则若 `not claimed` $\rightarrow$ `TODO`；<br>③ 否则已认领 $\rightarrow$ 按 `stages[cursor].node_type` 精确还原为 `IN_PROGRESS` 或 `REVIEWING`（**存量读时纠偏**：若 `current_stage == 0` 且 `stages[0]` 为 `EXECUTION` 但链上存在 `REVIEW` 节点且最近一次非搁置流转事件 `to_status == 'REVIEWING'`，则将 `cursor` 纠偏至首个 `REVIEW` 节点并还原为 `REVIEWING`） | `RESUME` |
| `cancel` | 非终态（`PENDING / TODO / IN_PROGRESS / REVIEWING / ON_HOLD`） | `not claimed`：仅 `creator_id`；<br>`claimed`：仅 `current_owner_id`（创建人调报 `creator_cannot_cancel_after_claim`） | `status = CANCELLED` | `CANCEL` |
| `comment` | 任意状态（含 `DONE` / `CANCELLED`），`note` 必填 | 本团队任意成员 | 状态与游标不变，仅追加评论事件 | `COMMENT` |

> **注：关于 `ON_HOLD` 的出边约束**：删除旧 `_VALID_TRANSITIONS` 后，`ON_HOLD` 状态只允许 `resume`、`cancel`、`comment`（以及合法的节点编排/依赖修改），直接调用 `advance` / `reject` 必须拒绝并报 `task_on_hold`，直接调用 `claim` / `hold` 报 `invalid_task_action`。

> **细节修正（节点 0 初始 `stage_status`）**：  
> 旧实现在 `create_task` 时无条件把 `stages[0].stage_status` 写成 `ACTIVE`，导致 `TODO` / `PENDING` / 创建即 `ON_HOLD` 与真正已 `CLAIM` 的 `IN_PROGRESS` 在节点表上无法区分。统一后：
> - 新建任务时所有节点初始均为 `StageStatus.WAITING`；
> - 执行 `claim`（含调度器自动 `claim_task`）或从 `TODO` 直接 `advance` 时，才将节点置为 `ACTIVE` / `APPROVED`。
> - 这样节点局部状态 `WAITING / ACTIVE / APPROVED` 的语义在全生命周期 100% 自洽，也为 `resume` 还原状态提供精确依据。

---

## 3. Agent 工具接口契约设计（`tools.py` + `console`）

本次保持 `update_task` **不拆分**，任务工具集仍为 5 个（`create_task`、`update_task`、`list_tasks`、`get_task_detail`、`list_task_events` + `get_task_event`），其中 `get_task_detail` / `list_task_events` / `get_task_event` 入参保持不变。

### 3.1 `create_task`

#### Python 签名与 Console 绑定
```python
@tool(
    visibility=ToolVisibility.BOTH,
    console=(ConsoleCommand("task", "create", payload=True),),
)
async def create_task(
    title: str,
    stages: list[dict | int],
    description: str = "",
    priority: Literal["HIGH", "NORMAL", "LOW"] = "NORMAL",
    parent_id: Optional[int] = None,
    depends_on: Optional[list[int]] = None,
    room_id: Optional[int] = None,
    hold_on_create: bool = False,
    note: str = "",
    _context: Optional[ToolCallContext] = None,
) -> dict:
```

#### 变更对比
- **移除参数**：`assignee_id`、`reviewer_id`、`status`（原 `Literal["TODO", "ON_HOLD"]`）。
- **新增/调整参数**：
  - `stages`（**必填**）：有序工作流节点链 `[节点 0, 节点 1, ...]`。节点 `0` 恒为首棒执行节点（整数简写默认 `EXECUTION`，只能是自己或直接/间接下属）；后续节点整数简写默认 `REVIEW`（审核节点），也可传 `{"owner_id": int, "node_type": "EXECUTION"|"REVIEW", "name": str}`。
  - `hold_on_create`（默认 `False`）：设为 `True` 时创建即进入 `ON_HOLD`（`note` 作为初始搁置原因）；`False` 时按 `depends_on` 自动推导 `PENDING` 或 `TODO`。
- **Console 调用示例**（复用 `consoleSchema` 已有的 `list[dict | int]` 解析能力，零解析层改造）：
  - 单人任务：`task create --title "修复样式" --stages 5`
  - 单级验收：`task create --title "支付验签" --stages 5,7`
  - 复杂多节点：`task create --from payload`（payload 传 JSON）

---

### 3.2 `update_task`（单一工具，不拆分）

#### Python 签名与 Console 绑定
```python
@tool(
    visibility=ToolVisibility.BOTH,
    console=(
        ConsoleCommand("task", "update", payload=True, args=(
            Arg(Target("task_id", type=int), positional=True, required=True),
        )),
    ),
)
async def update_task(
    task_id: int,
    action: Optional[
        Literal["claim", "advance", "reject", "hold", "resume", "cancel", "comment"]
    ] = None,
    note: str = "",
    target_stage: Optional[int] = None,
    append_stages: Optional[list[dict | int]] = None,
    remove_stage_index: Optional[int] = None,
    reassign_stage: Optional[dict] = None,
    depends_on: Optional[list[int]] = None,
    _context: Optional[ToolCallContext] = None,
) -> dict:
```

#### 变更对比与单次调用互斥规则
- **移除参数**：`new_status`、`reviewer_id`、`clear_fields`、`workflow_action`（升级合并为 `action`）。
- **移除常量与别名**：`constants.ClearField`、`constants.ALLOWED_CLEAR_FIELDS`、Console 的 `--status` / `--remove-field` 别名全部移除（`action` 天然对应 `--action`）。
- **单次调用意图归一化（严禁混合操作）**：
  1. 若全部参数为空（`action / target_stage / append_stages / remove_stage_index / reassign_stage / depends_on` 全为 `None` 且 `note` 为空白）$\rightarrow$ 返回 `no_update_action`。
  2. `target_stage` 仅允许与 `action="reject"` 搭配，否则返回 `invalid_target_stage`。
  3. 仅传非空 `note`（其余操作参数全为 `None`）$\rightarrow$ 自动归一为 `action="comment"`。
  4. 五类主操作：**① `action`（显式传入）**、**② `append_stages`**、**③ `remove_stage_index`**、**④ `reassign_stage`**、**⑤ `depends_on`** 严格互斥——同一次调用中出现超过一类时直接拒绝并返回 `ambiguous_task_update`（当单独传 ②/③/④/⑤ 且未传 `action` 时，`note` 作为该次变更的原由写入时间线事件）。

#### 节点链编排权限完善（覆盖原 `reviewer_id` 全部合法场景）
- **四处写库前统一校验全链不变量与事务外广播**：
  - `append_stages`、`remove_stage_index`、`reassign_stage` 在构造出目标节点链后、写库前，必须统一调用 `_validate_chain_invariants(target_chain)`（校验首节点为 `EXECUTION` 且全链任意相邻 `REVIEW` 节点不能同人自审）；
  - 三条分支在 `atomic()` 事务块**外**除发布 `_publish_event_appended` 外，**必须统一补发 `_mb.publish(_MBT.TASK_CHANGED, task=task, old_status=task.status.value)`**，确保 Web 前端列表实时刷新。
- **`append_stages`（后置加签）**：
  - 认领前（`not claimed`）仅 `creator_id` 可调；认领后（`claimed`）仅 `current_owner_id` 可调。每项简写整数默认 `REVIEW`（原“补设验收人”即为 `append_stages=[7]`）。
  - 校验 `MAX_TASK_STAGES` 上限、在职成员校验与 `_validate_chain_invariants`。
  - **防执行人隔位加签自审旁路**：当 `caller_id != task.creator_id` 时，追加的任意 `REVIEW` 节点 `owner_id` **不得等于 `caller_id` 本人或 `stages[0].owner_id`**（否则节点 0 执行人 A 可调 `append_stages=[B, A]` 造出 `[EXEC(A), REVIEW(B), REVIEW(A)]` 绕过相邻自审校验，把自己加为终审人；违者拒绝并报 `invalid_stages`）。
- **`remove_stage_index`（删除未开始节点）**：
  - `stage_index == 0` 任何时候不可整节点删除（首棒执行人换人用 `reassign_stage`）；
  - 认领前（`not claimed`）：仅 `creator_id` 可删除 `1 .. N-1` 任意节点（含建错的 `REVIEW` 节点，覆盖原“创建人认领前撤销验收人”场景）；
  - 认领后（`claimed`）：仅 `current_owner_id` 可删除 `> current_stage` 的 `EXECUTION` 节点；**删除 `REVIEW` 节点一律拒绝并报 `cannot_remove_review_stage`**（防绕过审批红线）；
  - 删除节点 $i$ 后必须对剩余节点链 `remaining` 执行 `_validate_chain_invariants(remaining)`（防止 `[EXEC(A), EXEC(B), REVIEW(A)]` 删掉节点 1 后变成 `[EXEC(A), REVIEW(A)]` 自审）。
- **`reassign_stage`（节点换人 `{"stage_index": i, "owner_id": new_id}`）**：
  - 仅允许更换 `i >= current_stage`（当前或未开始节点），已完成节点（`i < current_stage`）禁改（`cannot_reassign_past_stage`）；
  - **首棒（`i == 0`）下属关系强制校验**：当 `stage_index == 0` 时，新 `owner_id` 除在职校验外，**必须同样满足“`new_owner == task.creator_id` 或属于 `task.creator_id` 的直接/间接下属”**（违者拒绝并报 `assignee_not_allowed`，封堵创建后通过 `reassign_stage(0)` 把首棒塞给非下属的旁路）；
  - **全链相邻自审校验**：换人后的虚拟链必须通过 `_validate_chain_invariants`（既不与 $i-1$ 同人自审，也不与 $i+1$ 处的 `REVIEW` 节点同人自审）；
  - **权限对齐产品规范 §3.3**：允许 **`current_owner_id` 或 `creator_id`** 执行（确保当前持棒人异常/离职时创建人可接管改派，同时自然覆盖原“创建人/当前验收人修改验收人”场景；执行人处于节点 0 时虽为 `current_owner_id`，但不能把后续 `REVIEW` 节点改成自己——见自审防呆，且**认领后非创建人不允许改他人负责的后续 `REVIEW` 节点**！）。
  - > **关键安全约束（防执行人自换审批人）**：  
    > 原 v2 有一条重要防线 D1：“执行人不能把验收人换成自己人”。在节点链模型下将其提炼为精确规则：
    > - `creator_id` 可更换任意 `i >= current_stage` 节点的 `owner_id`（若 `i == 0` 仍须满足下属关系校验）；
    > - 非创建人的 `current_owner_id` **只能更换自己当前持棒节点（`i == current_stage`，即工作/审批平级交接）或后续 `EXECUTION` 节点**，**无权更换后续 `REVIEW` 节点的负责人**（否则节点 0 执行人可在交棒前把节点 1 审核人偷偷换成别人，违者报 `cannot_reassign_review_stage`）！这条规则既保留了当前审核人把审核棒转交给同事的能力，又封死了执行人篡改后续审批人的漏洞。

---

### 3.3 `list_tasks`

#### Python 签名与 Console 绑定
```python
@tool(
    visibility=ToolVisibility.BOTH,
    console=(
        ConsoleCommand("task", "ls", args=(Arg(Target("title_keyword"), alias="kw"),)),
    ),
)
async def list_tasks(
    view: Optional[Literal["holding", "upcoming", "participated", "team"]] = None,
    owner_id: Optional[int] = None,
    status: Optional[
        list[Literal["TODO", "PENDING", "IN_PROGRESS", "ON_HOLD", "REVIEWING", "DONE", "CANCELLED"]]
    ] = None,
    title_keyword: Optional[str] = None,
    open_only: bool = True,
    limit: Optional[int] = None,
    _context: Optional[ToolCallContext] = None,
) -> dict:
```

#### 变更对比与视角语义
- **移除参数**：`assignee`、`reviewer`、`scope`、`mine`、`include_upcoming`（5 个重叠参数合并为 `view` + `owner_id`）。
- **`view` 四种视角定义**（设目标成员 `target_id = owner_id if owner_id is not None else caller_id`）：
  1. **`"holding"`（当前持棒待办）**：过滤 `current_owner_id == target_id`。精准返回此刻接力棒在目标成员手上的任务（零噪音）。
  2. **`"upcoming"`（含即将接棒）**：过滤 `current_owner_id == target_id` **OR** `id IN (stage_index > 0 且 stage_status == WAITING 且 owner_id == target_id 的节点所属 task_id)`。**注意必须限定 `stage_index > 0`**：因为新任务未认领时 `stages[0]` 也是 `WAITING`，但节点 0 的负责人已经是 `current_owner_id`，排除 `stage_index == 0` 才能保持“后续节点即将轮到我”的精确语义。
  3. **`"participated"`（我参与过的）**：过滤 `creator_id == target_id` **OR** `current_owner_id == target_id` **OR** `id IN (任意节点 owner_id == target_id)`。完整覆盖创建人、首棒、中间执行棒、各级审核棒，修复原 `scope="self"` 漏掉中间节点的缺陷。
  4. **`"team"`（团队/部门管理视角）**：按 `resolve_visible_scope(team_id, caller_id)` 计算可见成员集合 `visible_ids`：
     - Root Leader：全团队任务（若显式传了 `owner_id`，则在该范围内进一步按 `owner_id` 的 `participated` 过滤）；
     - 部门主管：`creator_id / current_owner_id / 任意节点 owner_id` 落在 `[self, *subordinates]` 内的任务（若团队暂无部门树触发 `scope_degraded=True`，则退化为 `caller_id` 本人的 `participated` 视图，并保留 `scope_degraded=True` 与降级提示 `message`）；
     - 普通成员：无精确过滤条件（未传 `owner_id` 且未传 `title_keyword`）时返回 `scope_not_permitted`；若传了 `owner_id` 或 `title_keyword`，按对应精确条件查询（注：`scope_not_permitted` 仅是防止普通成员无条件拉全表的查询兜底，不是保密权限边界——团队内任务本来对全员只读可见）。
- **工具层与服务层的严格分层（严禁在服务层把 `view=None` 推导为 `"holding"`）**：
  - **工具层 `tools.py:list_tasks`（负责智能默认）**：
    - 若省略 `view`（`view is None`）：当传了非空 `title_keyword` 且未传 `owner_id`（如 `task ls --kw 登录`）时推导为 `view="team"`；其余情况（含无参裸调 `list_tasks()` 或只传 `owner_id=7`）推导为 `view="holding"`（无需再塞 `auto_filled_filters` 告警文案）。
  - **服务层 `taskService.list_tasks`（必须在 docstring 写死契约）**：
    - `view=None` 是 Web 端 `TeamTasksHandler` 的**专用内部契约**（表示不加视角过滤、查全团队；此时 `caller_id=None`，若在服务层默认成 `holding` 会直接触发 `missing_target` 导致团队任务页 HTTP 报错！）。
    - `AgentTasksHandler` 调用服务层时显式传 `view="holding"`（未完成视图）或 `view="participated"`（含已关闭视图），并显式传 `owner_id=agent.id`（被查看的 Agent ID），避免将“被查看者 `owner_id`”与“调用者 `caller_id`”混用。
- **返回项字段补齐**：每条任务除既有 `assignee_name` / `reviewer_name` 外，统一在 `_task_to_dict_with_actor_names` 中补齐 `current_owner_name`（与 `get_task_detail` 口径一致）。

---

## 4. 唤醒、门禁与提示词层的彻底统一

去掉老逻辑后，Agent 运行时与任务相关的三处配套逻辑一并收敛到“单棒接力”单一口径：

### 4.1 唤醒查询与复核门（修复多执行节点跳过回合 Bug）

1. **`gtAgentTaskManager.get_first_active_task(agent_id)`**：
   - 简化查询条件为唯一真值：`current_owner_id == agent_id AND status IN (TODO, IN_PROGRESS, REVIEWING)`（按 `id ASC` 取最早一条）。
   - `taskService.claim_task(caller_id, task_id)` 同步改为校验 `task.current_owner_id == caller_id and task.status == TaskStatus.TODO`。
2. **`AgentTurnRunner._needs_task_attention(agent_task)`**（`src/service/agentService/agentTurnRunner.py`）：
   - 删除 `agent_task.assignee_id` 与 `taskService.is_task_reviewer` 判断；
   - 收口为一句话：
     ```python
     return (
         agent_task.current_owner_id == self.gt_agent.id
         and agent_task.status in (TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.REVIEWING)
     )
     ```

### 4.2 `finish_action` 结束行动门禁（`src/service/funcToolService/tools.py`）

删除 `is_assignee` / `is_reviewer` 双分支，统一判断**接力棒是否仍停留在当前 Agent 手上且未处理**：
- 拦截条件：`agent_task.current_owner_id == _context.agent_id and agent_task.status in (TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.REVIEWING)`。
- 拒绝提示文案按当前节点属性动态生成（单一口径，永不误导）：
  - 正向完成/通过：调用 `update_task(task_id=..., action="advance", note="...")`；
  - 若 `agent_task.current_stage > 0`（存在前序节点）：补充打回指引 `update_task(task_id=..., action="reject", target_stage=0, note="打回原因")`；
  - 需暂缓：调用 `update_task(task_id=..., action="hold", note="阻塞原因")`；
  - 取消权限按 `await taskService.can_cancel(agent_task, _context.agent_id)`（内部同源调用 `_is_claimed`）给出 `action="cancel"` 或请持棒人/创建人处理提示。

### 4.3 任务回合通知模板合一与系统提示词更新

1. **合并 `todo_task_turn.j2` 与 `review_task_turn.j2` 为单一模板 `task_turn.j2`**（或保留文件名入口但统一内容），并**彻底移除 `has_reviewer` 分支**：
   - **为什么必须删掉 `has_reviewer`**：多段执行无审核链（如 `[EXEC(A), EXEC(B)]`）的 `reviewer_id` 为 `None`，若按 `has_reviewer` 分支会误导首棒去调 `DONE`；新模型下无论后续是执行节点、审核节点还是末节点，正向完成一律是 `action="advance"`（可用 `is_last_stage = (current_stage == total_stages - 1)` 仅作“交棒给下一节点 / 完成整单”的文案说明）。
   - **注入当前节点进度与前序节点简表**（由 `agentTurnRunner` 调用 `gtAgentTaskStageManager.get_stages_by_task` + 名字解析获取，**必须包在 `try ... except` 中，异常时降级为不渲染节点简表，绝不阻断任务通知回合**）：
     - `当前节点: 第 {{ current_stage + 1 }} / {{ total_stages }} 棒 — {{ stage_label }}（{{ "执行" if node_type == "EXECUTION" else "审核" }}）`
     - 当 `current_stage > 0` 且 `prev_stages` 可用时，一行式展示前序节点与**合法 `target_stage` 区间**：
       - `前序节点: 0: 阿张(执行) → 1: 小李(审核)（打回 target_stage 可选范围: 0 .. {{ current_stage - 1 }}，默认 0）`
   - **操作指引统一为动词**：
     - 完成本棒产出 / 审核通过 $\rightarrow$ `update_task(task_id={{ task_id }}, action="advance", note="结果说明")`
     - （当 `current_stage > 0` 时展示）审核不通过或需前序返工 $\rightarrow$ `update_task(task_id={{ task_id }}, action="reject", target_stage=0, note="打回原因")`（`target_stage` 取值 `0 .. {{ current_stage - 1 }}`）
     - 外部阻塞需暂缓 $\rightarrow$ `update_task(task_id={{ task_id }}, action="hold", note="原因")`
     - 取消指引（按同源 `_is_claimed` 驱动的 `can_cancel` 展示 `action="cancel"`）
2. **更新 `system_prompt.j2`「任务管理工具」章节**：
   - `create_task`：说明 `stages=[首棒执行人ID, 后续审核人ID...]` 简写规则；
   - `update_task`：说明 `action="advance" | "reject" | "hold" | "resume" | "cancel" | "comment"` 动词流转模型；
   - `list_tasks`：说明默认查看当前持棒待办（`view="holding"`）。

---

## 5. 服务层、DAL 层与前端兼容边界

### 5.1 `taskService.py` 删减与收敛清单

| 待删除的旧兼容函数 / 分支 | 替代实现 |
| --- | --- |
| `_VALID_TRANSITIONS` 状态矩阵 | 由各 `action` 的前置状态检查直接内聚表达（特别注意 `ON_HOLD` 只允许 `resume / cancel / comment`，调 `advance / reject` 报 `task_on_hold`，调 `claim / hold` 报 `invalid_task_action`） |
| `_plan_for_compat_transition` | 删除；全部走统一的 `_apply_task_action` |
| `_handle_reviewer_change` & `_update_reviewer_with_event` | 删除；由 `_apply_stage_update`（`append_stages` / `remove_stage_index` / `reassign_stage`）统一承担，且在事务外补发 `TASK_CHANGED` |
| `_update_task_impl` 中的 `new_status` 流转大分支、`clear_fields` 归一校验、`only_reviewer_and_transition` 特例 | 删除；统一为 5 类互斥操作分发（`action` / `append_stages` / `remove_stage_index` / `reassign_stage` / `depends_on`） |
| `is_task_reviewer(task, caller_id)` | 删除；全仓无调用方（全部改为 `_is_holder` 或节点类型判断） |
| `can_cancel` 与 `_apply_stage_update` 中散落的 `status not in (PENDING, TODO)` 认领判断 | 统一替换为 `await _is_claimed(task, stages)`（5 处消费点同源） |

### 5.2 DAL 层扩展（`gtAgentTaskStageManager.py` & `gtAgentTaskManager.py` & `gtAgentTaskEventManager.py`）

- `gtAgentTaskStageManager`：
  - 新增 `get_task_ids_by_stage_owner(owner_id: int | Sequence[int]) -> list[int]`：查询任意节点 `owner_id` 命中的 `task_id` 列表，支撑 `view="participated"` 与部门主管 `view="team"` 查询；
  - 修改 `get_task_ids_by_upcoming_owner(owner_id: int)`：增加 `GtAgentTaskStage.stage_index > 0` 条件（排除未认领的首棒 `WAITING` 节点）。
- `gtAgentTaskEventManager`：
  - 新增 `has_claimed_event(task_id: int) -> bool`：执行 `SELECT 1 FROM agent_task_events WHERE task_id = ? AND to_status IN ('IN_PROGRESS', 'REVIEWING') LIMIT 1`，支撑 `_is_claimed` 在 `ON_HOLD & current_stage==0 & stages[0]==ACTIVE` 时的 O(1) 索引判定。
- `gtAgentTaskManager._filtered_task_query` 清理：
  - 移除老版 `(assignee_id IN agent_ids) | (reviewer_id IN agent_ids)` 硬编码拼装，改为支持按 `participated`（`creator_id` / `current_owner_id` / `stage_task_ids` 联合条件）过滤。

### 5.3 数据库兼容列与 HTTP / 前端边界

1. **主表快照列保留自动同步（不改表结构、零新增 Migrate）**：
   - `GtAgentTask.assignee_id` 始终在写库事务内自动同步为 `stages[0].owner_id`；
   - `GtAgentTask.reviewer_id` 始终同步为 `_compat_reviewer_for(stages, cursor)`（当前 `REVIEW` 节点负责人，或最后一个 `REVIEW` 节点负责人，无则为 `None`）。
2. **Controller 层（`src/controller/agentController.py`）适配**：
   - `AgentTasksHandler`：`include_closed=False` 传 `view="holding", owner_id=agent.id`；`include_closed=True` 传 `view="participated", owner_id=agent.id`（顺手修复原 Web 端 Agent 任务面板在已完成视图下看不到自己担任中间节点的任务的问题）。
   - `TeamTasksHandler`：保持 `view=None`（内部全团队无范围限制查询）。
3. **Web 前端必改加固（`frontend/src/components/agent/AgentTaskPanel.vue`）**：
   - **必改 ①**：移除第 179 行的实时事件早退过滤 `if (nextTask.assignee_id !== agentId && nextTask.reviewer_id !== agentId) return;`，避免多段执行/多级审核链路下中间节点负责人的任务卡收不到实时事件更新；
   - **必改 ②**：当收到实时事件（`task_event_appended` / `task_changed`）且 `idx < 0`（该任务此前不在当前面板列表中）时，若 `nextTask.current_owner_id === agentId`（接力棒刚传到该 Agent 手上），触发一次 `loadTasks()` 重拉列表，确保新接棒任务即时出现。

---

## 6. 错误码规范对照表

清理老专用错误码（`no_reviewer`、`review_required`、`non_final_stage_cannot_done`、`reviewer_change_must_be_separate`、`reviewer_required_in_reviewing`、`reviewer_change_requires_reassign_stage`、`ambiguous_reviewer_change`、`invalid_reviewer`、`invalid_clear_field`、`ambiguous_task_stages`），收敛为清晰的统一错误码：

| 错误码 (`error_code`) | 触发条件 |
| --- | --- |
| `invalid_stages` | `stages` / `append_stages` / `reassign_stage` / `remove_stage_index` 形态或下标非法、空数组、`stages[0]` 非 `EXECUTION`、任意变更后导致相邻 `REVIEW` 节点同人自审、或非创建人通过 `append_stages` 将自己/`stages[0].owner_id` 加为 `REVIEW` 节点 |
| `too_many_stages` | 节点总数超过 `MAX_TASK_STAGES`（20） |
| `assignee_not_allowed` | `create_task` 时 `stages[0].owner_id`、或 `reassign_stage(stage_index=0)` 的新 `owner_id` 既非创建人本人也非其直接/间接下属 |
| `invalid_stage_owner` | 节点负责人不存在、不属于当前团队或已离职（`OFF_BOARD`） |
| `no_update_action` | `update_task` 未传入任何有效动作、变更字段或评论内容 |
| `ambiguous_task_update` | 单次 `update_task` 同时传入多类互斥操作（如既传 `action="advance"` 又传 `append_stages`） |
| `invalid_task_action` | 非法 `action` 枚举值，或当前任务状态不支持该动作（如对非 `ON_HOLD` 任务调 `resume`、对 `ON_HOLD` 任务调 `claim`/`hold`、对已认领任务重复调 `claim`） |
| `invalid_target_stage` | `target_stage` 未配合 `action="reject"` 使用 |
| `invalid_reject_target` | 在节点 `0` 调用 `reject`，或 `target_stage` 不在 `0 .. current_stage - 1` 范围内 |
| `reject_note_required` | `action="reject"` 时未填写非空 `note` |
| `empty_note` | `action="comment"` 时未填写非空 `note` |
| `task_already_terminal` | 任务已处于 `DONE` / `CANCELLED`，尝试执行评论以外的操作（修改依赖仍报既有 `task_depends_on_terminal`） |
| `task_on_hold` | 任务处于 `ON_HOLD` 时直接调用 `advance` / `reject`（需先 `resume`） |
| `dependency_not_met` | 前置依赖未全部 `DONE` 时尝试 `claim` 或 `advance` |
| `not_current_stage_owner` | 非当前持棒人尝试执行持棒人专属操作 |
| `creator_cannot_cancel_after_claim` | 任务认领后，非当前持棒人的创建人尝试调用 `action="cancel"` |
| `cannot_remove_review_stage` | 任务认领后尝试删除 `REVIEW` 类型节点 |
| `cannot_remove_active_or_past_stage` | 尝试删除 `stage_index == 0` 或 `stage_index <= current_stage` 的节点 |
| `cannot_reassign_past_stage` | 尝试更换已完成节点（`stage_index < current_stage`）的负责人 |
| `cannot_reassign_review_stage` | 任务认领后，非创建人的持棒人尝试更换后续（`> current_stage`）`REVIEW` 节点的负责人 |
| `scope_not_permitted` | 无管理视角的普通成员调用 `list_tasks(view="team")` 且未提供精确过滤条件 |
| `task_depends_on_*` | 依赖变更系列错误码（`not_creator` / `invalid_input` / `invalid_target` / `cycle` / `terminal`）原样保留 |

---

## 7. 实施步骤与测试迁移清单（待执行阶段参考）

> **硬性实施约束**：**严禁新增任何数据库迁移文件（`0023_*.sql`）**，也不修改既有 `0022_add_agent_task_stages.sql`。存量 `PENDING / TODO` 行中 `stages[0].stage_status == 'ACTIVE'` 属于已知历史回填值，不迁移，由 `_is_claimed` 直接通过顶层状态与事件表 `to_status` 精确判别。

1. **Step 1 — 常量、DAL 与服务层重构**：
   - 清理 `src/constants.py` 中的 `ClearField` / `ALLOWED_CLEAR_FIELDS`；
   - `gtAgentTaskStageManager` 新增 `get_task_ids_by_stage_owner`，并在 `get_task_ids_by_upcoming_owner` 中增加 `stage_index > 0`；`gtAgentTaskEventManager` 新增 `has_claimed_event`；`gtAgentTaskManager` 更新 `_filtered_task_query` 与 `get_first_active_task`；
   - `taskService` 实现 `_is_claimed`（5 处同源调用）、`_validate_chain_invariants`（4 处写库前调用），重写 `create_task`（新建节点全为 `WAITING`）、`update_task`（`_apply_task_action` + `_apply_stage_update` 事务外补发 `TASK_CHANGED`）、`list_tasks`（保留 `view=None` 供 `TeamTasksHandler` 专用），删除全部 v2 兼容翻译函数。
2. **Step 2 — Agent 工具层与 Console 同步**：
   - 更新 `src/service/funcToolService/tools.py` 中 `create_task`、`update_task`、`list_tasks`（工具层做 `view` 智能默认）签名、docstring 与 `@tool(console=...)` 声明；
   - 更新 `finish_action` 的 `TODO_TASK` 门禁逻辑（`can_cancel` 改为 `await taskService.can_cancel(...)`）；
   - 清理 `src/service/funcToolService/consoleTool.py` 中 `_HELP_OVERLAY` 的旧选项说明与 `_CLEAR_FIELDS_PLACEHOLDER`。
3. **Step 3 — Agent 回合运行时、提示词与前端面板同步**：
   - 更新 `AgentTurnRunner._needs_task_attention` 与任务通知构建参数（`try/except` 读取节点链，传入 `current_stage / total_stages / stage_label / node_type / prev_stages`，彻底移除 `has_reviewer`）；
   - 合并更新 `todo_task_turn.j2` / `review_task_turn.j2` 与 `system_prompt.j2`；
   - 更新 `src/controller/agentController.py` 的 `AgentTasksHandler` 调用参数，并同步修改 `frontend/src/components/agent/AgentTaskPanel.vue`（移除第 179 行早退过滤 + `idx < 0 && current_owner_id === agentId` 时重拉列表）。
4. **Step 4 — 测试与 Schema 快照全量对齐**：
   - 更新 `tests/fixtures/tool_schema_snapshot.json`；
   - 删除专门测 v2 废弃接口的测试（如 `test_task_reviewer_update` 中针对 `clear_fields=["reviewer_id"]` 的旧用例，转为测 `reassign_stage` / `append_stages` / `remove_stage_index` 及 `cannot_reassign_review_stage`）；
   - 迁移 `test_task_service.py`、`test_task_tools.py`、`test_console_task.py`、`test_finish_action.py`、`test_agent_turn_runner.py`、`test_collaboration_task_flow`、`test_task_workflow_v3` 等用例，并补充以下**必测判据**：
     - `[EXEC(A), EXEC(B), REVIEW(C)]` 中间执行节点 `B` 的自动唤醒、复核通过与交棒闭环；
     - `[EXEC(A), REVIEW(B), REVIEW(C)]` 初审 `B` 收到通知（含前序节点简表与 `target_stage` 范围 `0..0`）提示 `action="advance"` 并顺利交棒给 `C`；
     - `REVIEW` 节点 `hold` 后 `resume` 精确还原为 `REVIEWING`（含模拟 `0022` 存量 `current_stage=0` 行的读时纠偏）；
     - 创建人 `create_task(hold_on_create=True)` 给下属建单后，创建人可成功 `resume`（事件 `to_status == TODO` 且随后 `_is_claimed` 仍为 `False`）或直接 `cancel`（模拟 `0022` 存量 `stages[0]=ACTIVE` 但无 `IN_PROGRESS/REVIEWING` 事件的任务同样可由创建人 `cancel`）；
     - 同一 `(task, caller)` 组合下，`_is_claimed` 驱动的 `can_cancel`、`_apply_stage_update`、`cancel/hold/resume` 权限裁定结果完全一致；
     - 认领后节点 `0` 执行人尝试用 `reassign_stage` 篡改后续 `REVIEW` 节点被 `cannot_reassign_review_stage` 拦截；尝试用 `reassign_stage(0)` 换给非下属被 `assignee_not_allowed` 拦截；尝试用 `append_stages=[B, A]` 给自己加终审节点或通过 `remove_stage_index` 制造相邻同人自审被 `invalid_stages` 拦截。
