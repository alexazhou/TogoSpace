-- #433（设计 docs/design/2026-12-02-resource-storage/step2_technical.md §2.2）
-- 团队资源服务：SQLite 存轻量元数据 + 本地磁盘存物理文件（S3 式单 `resource_path` 模型）。
--
-- 编号必须是 0024：主干 assets/migrate/0023_add_mcp_servers.sql 已在各环境执行过
-- （迁移账本 id=23），0022 / 0023 一个字都不能动。
--
-- 表结构口径（与技术文档 §2.2 逐字段对应）：
--   * `resource_path` 恒为规范化逻辑路径（以 `/` 开头），**不存目录 + 文件名两个字段**；
--   * 只存 `mime_type`，不设冗余 `category`（分类由 mime 前缀表达，如 `image/`）；
--   * `storage_rel_path` 相对 `RESOURCES_ROOT`，**不对外序列化**（模型 JSON_EXCLUDE）；
--   * 物理文件按 `team_<team_id>/<uuid前2位>/<uuid><ext>` 落盘 ⇒ 同路径重复上传天然不冲突、
--     Team 改名无需搬移目录。
--
-- 三个复合索引与查询形态一一对应（技术文档 §2.2 末段）：
--   (team_id, resource_path, id DESC)  —— 路径前缀半开区间查询 + 「按路径取最新」；
--   (team_id, mime_type, id DESC)      —— 类型前缀（`image/`）过滤；
--   (team_id, creator_id, id DESC)     —— 按创建者过滤（管理后台「来源」筛选）。
CREATE TABLE IF NOT EXISTS team_resources (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  team_id           INTEGER  NOT NULL,
  creator_id        INTEGER  NOT NULL,
  resource_path     TEXT     NOT NULL,
  mime_type         TEXT     NOT NULL,
  size_bytes        INTEGER  NOT NULL,
  sha256            TEXT     NOT NULL,
  description       TEXT     NOT NULL DEFAULT '',
  storage_rel_path  TEXT     NOT NULL,
  created_at        DATETIME NOT NULL DEFAULT (datetime('now', 'localtime')),
  updated_at        DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS ix_team_resources_path
  ON team_resources(team_id, resource_path, id DESC);
CREATE INDEX IF NOT EXISTS ix_team_resources_mime
  ON team_resources(team_id, mime_type, id DESC);
CREATE INDEX IF NOT EXISTS ix_team_resources_creator
  ON team_resources(team_id, creator_id, id DESC);
