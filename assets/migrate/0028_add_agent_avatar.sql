-- 0028: Agent 头像可选设置 —— `agents` 表新增 `avatar_index`（#517）。
--
-- 编号来历：本分支从 `0.7_dev` 的 `a55fa09f` 分出，`assets/migrate/` 最后一条是
-- `0027_add_room_pin.sql`，本单取 `0028`。执行器按文件名排序、不校验连续性
-- （`src/db.py::migrate_database`），链上有缺号不影响本迁移单独执行。
--
-- 需求（Operator 2026-12-09 02:10）：Agent 头像可以设置，做法是「独立头像选择器控件 +
-- 给 agent 新增一个字段记录用哪张头像」。此前头像完全由**名字哈希**决定
-- （`frontend/src/avatar.ts`：`hash(name) % 100 + 1`），没有任何持久化字段。
--
-- 为什么允许 NULL、且不给默认值：
--   * `NULL` = **未设置** ⇒ 前端沿用按 name 哈希的老规则。这样加列不会让任何存量
--     Agent 的头像发生变化（产品硬线：不许因为加字段把头像整体洗牌）。
--   * 若给一个非空默认值（例如 1），等于一次性把所有 Agent 钉到同一张头像上；
--     若回填 hash 结果，则把「展示规则」变成「数据」，以后调整 hash 分配就不能整体生效。
--   * 于是「未设置」与「显式设置为 1」必须是两个不同状态 ⇒ 不能用 0 代替 NULL
--     （0 不是合法素材编号，但也无法与"未设置"区分语义）。
--
-- 取值范围放在写入路径校验（`src/constants.py: AVATAR_INDEX_MIN/MAX`）而不是 DDL：
--   SQLite 的 `ALTER TABLE ... ADD COLUMN` 不支持附带 CHECK 约束，且素材张数会随
--   `frontend/public/avatars/` 增删演进（当前 001–116），把范围钉死在 DDL 里会在下次
--   换素材时逼出一条只为改约束的迁移。DB 层只负责存，合法性由 API 把关。
--
-- 幂等性：执行器（`src/db.py::apply_migration`）把 `duplicate column name` 视为可忽略
-- 并照常记账，因此重复执行安全。仍显式包事务：SQLite 的 DDL 可回滚，失败不会留下
-- 「加了一半」的表结构。
--
-- 存量数据：`avatar_index` 允许 NULL，存量行天然就是「未设置」，无需回填。
BEGIN;

ALTER TABLE agents ADD COLUMN avatar_index INTEGER;

COMMIT;
