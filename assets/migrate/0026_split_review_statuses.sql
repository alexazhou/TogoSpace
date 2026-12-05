-- 0026: 任务状态拆分 WAIT_REVIEW（待验收）/ REVIEWING（验收中）的存量数据分流回填（#466）
--
-- 背景：顶层状态原先只有 `REVIEWING` 一个值，同时承担两种语义——「棒交到审核节点、
-- 审核人还没认领（待验收）」与「审核人已认领、正在验收（验收中）」。于是「认领验收」
-- 这个动作在时间线上渲染成「待验收 → 待验收」（Operator 2026-12-05 11:50 定案）。
-- 代码侧（#466）把两种语义拆成两个值：`WAIT_REVIEW` = 待验收、`REVIEWING` = 验收中
-- （`REVIEWING` 的**值不变**，含义收窄）。本迁移负责把存量数据按新语义归位。
--
-- 三件事：
--   ① 任务表：`status='REVIEWING'` 的存量行按**当前节点状态**分流；
--   ② 事件表 `to_status`：非 `CLAIM` 事件的 `REVIEWING` 都是「待验收」；
--   ③ 事件表 `from_status`：只有 `CLAIM` 事件的「前一状态」是「待验收」。
--
-- 为什么必须按节点状态分流（②之前的①）：任务表的状态只是节点链的物化缓存，真值在
-- `agent_task_stages`。存量 `REVIEWING` 行的当前节点可能是
--   - `ACTIVE`  ⇒ 审核人已认领 ⇒ 真·验收中 ⇒ **保持** `REVIEWING`；
--   - `READY` / `WAITING` ⇒ 还没认领 ⇒ 待验收 ⇒ 改 `WAIT_REVIEW`。
-- 若不看节点、把 `REVIEWING` 一刀切改成 `WAIT_REVIEW`，所有正在验收的任务会被误标成
-- 「待验收」（权限与待办口径随之错位）；一刀切保持 `REVIEWING` 则本单要修的那个错句
-- 在历史数据上原样留着。
--
-- 为什么事件表要分「to_status 全量、from_status 只给 CLAIM」两步（与任务单写的
-- 「先全量 REVIEWING→WAIT_REVIEW，再把 CLAIM 的 to_status 回填 REVIEWING」等价但不完全一样）：
--   任务单的「全量」若连 `from_status` 一起翻，会把「验收中 → 待验收」这类**交棒**事件
--   （`ADVANCE` 从审核节点交到下一个审核节点：前一状态是验收中、落点是待验收）写成
--   「待验收 → 待验收」——那正是本单要修掉的错句，不能在迁移里再造一遍。
--   所以口径收紧为：
--     - `to_status`：除 `CLAIM` 外全部翻成 `WAIT_REVIEW`（旧语义下它们都表示待验收）；
--     - `from_status`：**只**翻 `CLAIM` 事件（认领动作的前一状态必然是待验收）。
--   净效果：认领事件 = `待验收 → 验收中`（D 项要的「历史语义还原」），交棒事件 =
--   `验收中 → 待验收`。
--
-- 幂等性（`src/db.py` 要求脚本自身可重放；账本另有一层保护）：
--   - ① 以 `status='REVIEWING'` 为过滤，重跑时已改过的行不再命中；保持 `REVIEWING` 的
--     `ACTIVE` 行重跑仍是 `ACTIVE`、仍不改；
--   - ②③ 都以「当前值为 `REVIEWING`」为过滤，重跑时已经改过的行不再命中。
--
-- 已知残余（**不静默**，报告 §未覆盖项 有实测计数）：
--   - `action_type IS NULL` 的历史事件（v3 之前的 v2 事件）：`to_status='REVIEWING'` 一律
--     按「待验收」翻（v2 时代 `REVIEWING` 就是「等人验收」，语义正确），但 `from_status`
--     保持 `REVIEWING`——它们没有 `action_type` 可用于区分「验收中」与「待验收」；
--   - `RESUME`（从搁置恢复）事件：`RESUME` 到审核节点时，旧代码在「已认领」与「未认领」
--     两种情形下都写 `REVIEWING`，事件本身不含区分信息 ⇒ 其 `to_status` 按非 CLAIM 处理
--     （翻成 `WAIT_REVIEW`），个别「搁置后回到验收中」的历史行会显示为待验收；
--   - 当前节点缺行 / 游标越界的脏行：① 不动它们（无法证明「未认领」，宁可保持 `REVIEWING`
--     也不误标）。这类行正常路径不存在（0022 已为全部存量行物化节点链）。
--
-- 不改历史迁移脚本（0015 / 0022 是已执行过的账本项），也不动 `created_at` / `updated_at`：
-- 本次是状态词汇的语义订正，不是业务变更。

BEGIN;

-- ① 任务表：按当前节点状态分流 ------------------------------------------------
-- 只改「能证明未认领」的行（当前节点 READY / WAITING）。
UPDATE agent_tasks
SET status = 'WAIT_REVIEW'
WHERE status = 'REVIEWING'
  AND EXISTS (
      SELECT 1
      FROM agent_task_stages AS s
      WHERE s.task_id = agent_tasks.id
        AND s.stage_index = agent_tasks.current_stage
        AND s.stage_status IN ('READY', 'WAITING')
  );

-- ② 事件表 to_status：除认领时刻外，旧的 REVIEWING 都表示「待验收」 ----------------
UPDATE agent_task_events
SET to_status = 'WAIT_REVIEW'
WHERE to_status = 'REVIEWING'
  AND COALESCE(action_type, '') <> 'CLAIM';

-- ③ 事件表 from_status：只有认领事件的「前一状态」是「待验收」 --------------------
UPDATE agent_task_events
SET from_status = 'WAIT_REVIEW'
WHERE from_status = 'REVIEWING'
  AND action_type = 'CLAIM';

COMMIT;
