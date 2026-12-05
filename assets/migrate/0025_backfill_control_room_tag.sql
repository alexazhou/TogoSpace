-- 0025: 历史数据补齐 —— 给存量「控制房」补 `CONTROL` 标签（#464）。
--
-- 背景：`#464` 起新建的控制房由 `get_or_create_control_room()` 落库时直接带
-- `RoomTag.CONTROL`；但在此之前创建的控制房 `tags` 是 `[]`，识别它们只能靠隐式条件
-- 「`type='PRIVATE'` 且 `agent_ids` 含 OPERATOR(-1)」。本迁移把这些存量行补上标签，
-- 让「是不是控制房」从此有一个显式、可查询的字段来源。
--
-- 命中口径（与 `gtRoomManager.get_operator_control_room()` 的既有判据**逐条对齐**）：
--   ① `type = 'PRIVATE'`            —— 控制房一定是私聊房（2 人）；
--   ② `agent_ids` 含 `-1`（OPERATOR）—— 操作者必须是成员；
--   ③ `agent_ids` 含至少一个非负 id   —— 排除「只有操作者」的异常行（`get_operator_control_room`
--                                       要求「含 -1 且含指定 agent」，没有真实 agent 就无从定位）；
--   ④ 尚未含 `CONTROL`               —— 幂等的关键：已标记的行不再追加。
--
-- 幂等性（本仓 `src/db.py` 的注释要求「脚本需自行保证幂等」）：
--   - 迁移账本保证整份文件只执行一次；
--   - 但本 SQL 自身也写成可重放：第 ④ 条把已标行排除，`json_insert` 只在缺省时追加，
--     因此手工重跑或账本丢失后重跑都不会产生重复 `CONTROL`，也不会改动其他 tag。
--
-- 不误伤：
--   - `type` 不是 `PRIVATE` 的房间（部门群/普通群）一条都不碰；
--   - 其它 tag（如 `DEPT`）原样保留（`json_insert` 只追加，不重写数组）；
--   - `tags` / `agent_ids` 不是合法 JSON 的行**跳过**（`json_valid` 守住）——宁可漏补也不要写坏。
--
-- 不改 `updated_at`：本次是元数据订正，不是业务变更；刷新它会让「按更新时间排序」的
-- 界面表现与本迁移耦上（房间内容一字未动）。
--
-- 复盘要点（给下一个人）：控制房从此**有两套可判据**——标签（新）与隐式条件（旧）。
-- 旧判据 `get_operator_control_room()` 保持不动（它是「按 agent 精确定位」的查询路径，
-- 与标签互补）；新代码要判断「这是不是控制房」时用 `CONTROL` 标签。

BEGIN;

UPDATE rooms
SET tags = json_insert(tags, '$[#]', 'CONTROL')
WHERE type = 'PRIVATE'
  AND json_valid(agent_ids)
  AND json_valid(tags)
  AND EXISTS (SELECT 1 FROM json_each(rooms.agent_ids) WHERE value = -1)
  AND EXISTS (SELECT 1 FROM json_each(rooms.agent_ids) WHERE value >= 0)
  AND NOT EXISTS (SELECT 1 FROM json_each(rooms.tags) WHERE value = 'CONTROL');

COMMIT;
