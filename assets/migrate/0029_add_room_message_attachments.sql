-- 0029: 对话图片附件 —— `room_messages` 表新增 `attachments`（#526 引入，列名由 #530 定）。
--
-- 编号来历：`assets/migrate/` 当前最后一条是 `0028_add_agent_avatar.sql`，故取 `0029`。
-- 执行器（`src/db.py::migrate_database`）按文件名排序、按文件名判「是否已应用」，
-- 不校验连续性；链上有缺号不影响本迁移单独执行。
--
-- ── 列名为什么是 `attachments` 而不是 `attachments_json` ──────────────────────
-- #526 首版写的是 `attachments_json`（裸 TEXT + 手写 dump/parse）。Operator 2026-12-12
-- 判定偏离本仓既有约定：库内**列名含 `json` 的列 0 个**，实际存 JSON 的列一律用
-- 「名词本身」（`i18n` / `config` / `tags` / `depends_on` / `metadata` / `usage` …），
-- 模型层统一走 `src/model/dbModel/base.py::JsonField`（TEXT ↔ JSON 自动互转）。
--
-- 本迁移**就地改名而不是新开 0030 打 RENAME COLUMN 补丁**（先例 #279 改 `0023` 列名）：
-- 依据是「没有任何库跑过 0029」——运行库 `dev_storage_root/data/data.db` 无该列，
-- 本地 19 个分支与全部远端分支只有本特性占 0029，且该特性从未合入主干/发布。
-- 这是唯一的零成本改名窗口；一旦有库执行过 0029，就只能走 0030 的 RENAME 补丁。
--
-- 列形态：`attachments TEXT`，存结构化附件数组的 JSON 文本
--   [{"resource_id": 42, "filename": "screenshot.png", "mime_type": "image/png"}]
-- 为什么是「一列 JSON」而不是关联表：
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

ALTER TABLE room_messages ADD COLUMN attachments TEXT;

COMMIT;
