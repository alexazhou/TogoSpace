-- 0029: 对话图片附件 —— `room_messages` 表新增 `attachments_json`（#526，设计 step2 §2.1）。
--
-- 编号来历：`assets/migrate/` 当前最后一条是 `0028_add_agent_avatar.sql`，故取 `0029`。
-- 执行器（`src/db.py::migrate_database`）按文件名排序、按文件名判「是否已应用」，
-- 不校验连续性；链上有缺号不影响本迁移单独执行。
--
-- 列形态：`attachments_json TEXT`，存结构化附件数组的 JSON 文本
--   [{"resource_id": 42, "filename": "screenshot.png", "mime_type": "image/png"}]
-- 为什么是 TEXT 存 JSON 而不是关联表：
--   * 消息列表是最热的读路径，关联表要为「每条消息附带 N 个附件」引入一次 JOIN（或 N+1）；
--   * 附件是**消息的固有内容**，不单独变更、不单独查询，没有「按附件反查消息」的需求；
--   * 代价是不提供 SQL JOIN 级别的反向引用计数 —— 删除资源时不会提示「被 N 条消息引用」，
--     资源被物理删除后消息展示占位图。这是设计明确接受的取舍（step2 §2.1「能力边界说明」）。
--
-- 存量数据：可空、不回填 ⇒ 历史消息天然是「无附件」；读路径把 NULL 序列化成 `[]`，
-- 因此老库升级后历史消息接口照常返回 `attachments: []`，前端不需要额外兼容分支。
-- 只存 `resource_id` / `filename` / `mime_type`：文件名与 MIME 在**入库时**从 `resources`
-- 表取（不信任前端传值），之后资源被改/删也不回写消息。
--
-- 幂等性：本仓执行器把 `duplicate column name` 视为可忽略错误并照常记账，
-- 因此重复执行安全（升级中断后重跑不会卡住）。仍显式包 BEGIN/COMMIT：
-- SQLite 的 DDL 可回滚，失败不会留下「加了一半」的表结构。
BEGIN;

ALTER TABLE room_messages ADD COLUMN attachments_json TEXT;

COMMIT;
