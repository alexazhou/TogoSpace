# 团队资源服务（Resource Service） - 技术文档

> **关联文档**：[产品文档 (step1_product.md)](./step1_product.md)

## 1. 方案概览

### 1.1 核心思路

采用 **「SQLite 存轻量元数据 + 本地磁盘存物理文件」** 的分离架构，参考 S3 对象存储以单个 `resource_path`（如 `/reports/q4/sales.csv`）承载逻辑路径与文件名，由 `resourceService` 统一承接 Web 管理后台与 Agent 工具的存取请求：

```text
Web 管理后台 (SettingsPage) ──► resourceController (HTTP) ──┐
                                                             ├──► resourceService ──► gtResourceManager (SQLite: team_resources)
Agent 工具 / console resource ─► funcToolService/tools.py ──┘           │
                                                                        └──► STORAGE_ROOT/resources/team_<id>/... (物理文件)
```

### 1.2 关键技术决策

| 决策点 | 方案 | 理由 |
|---|---|---|
| **统一 `resource_path` 代替目录+文件名双字段** | 存完整逻辑路径（如 `/reports/q4/sales.csv`），下载文件名取末段 | 贴合对象存储模型，上传既可传目录前缀自动补文件名也可重命名，前缀过滤一步到位 |
| **仅保留 `mime_type`，不设冗余 `category`** | 入库时结合扩展名准确识别 `mime_type`，支持按前缀（如 `image/`）过滤 | 消除派生字段冗余与人工分类歧义，图标与预览分派由前端按 `mime_type` 处理 |
| **物理文件按 `team_id` + `UUID` 落盘** | `resources/team_<team_id>/<2位分桶>/<uuid><ext>` | Team 改名无需搬移目录；相同 `resource_path` 多次上传天然不冲突 |
| **写删一致性顺序** | 上传：**先写临时盘 → 原子移动 → 写库**（失败回滚删盘）；删除：**先删库 → 后删盘** | 杜绝“有库无盘”坏记录，异常崩溃遗留临时文件由 `startup()` 清扫 `.staging/` 兜底 |
| **跨容器文件收发** | 宿主走本地流式拷贝 + `realpath` 校验；容器走 `docker cp` TAR 流 | 容器无需依赖 `bash`/`sh`，兼容受管与外部容器，且可在 TAR 头部即时熔断超大文件与目录 |
| **前端预览与下载** | 走带 Bearer Token 的 `fetch -> Blob -> ObjectURL` | 兼容 Tauri 桌面端跨源（`tauri://localhost`）强鉴权，避免原生 `<img>`/`<a>` 401 或 URL 暴露 Token |

---

## 2. 存储与数据模型

### 2.1 物理存储目录

`appPaths.py` 新增 `RESOURCES_ROOT = STORAGE_ROOT/resources`（派生常量，不做成配置字段：它必须与 `DATA_DIR` / `WORKSPACE_ROOT` 同源，否则「换 `STORAGE_ROOT` 换整套可写目录」这条既有隔离语义会被打破），`SettingConfig` 新增单文件上限 `max_resource_size_mb`（默认 `50`）：

```text
STORAGE_ROOT/resources/
├── .staging/                          # 上传临时区（启动时自动清理残留 .tmp）
└── team_<team_id>/
    └── <uuid前2位>/
        └── <uuid4><ext>               # 实际物理文件
```

### 2.2 数据表 `team_resources`（迁移 `0024_add_team_resources.sql`）

对应 ORM 模型 `GtResource`（`JSON_EXCLUDE = ["storage_rel_path"]`）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `INTEGER PK` | 资源唯一自增 ID |
| `team_id` | `INTEGER` | 所属团队 ID |
| `creator_id` | `INTEGER` | 创建者：`-1` 为 `SpecialAgent.OPERATOR`，`> 0` 为 Agent ID |
| `resource_path` | `TEXT` | 规范化完整逻辑路径（恒以 `/` 开头，如 `'/reports/q4/sales.csv'`） |
| `mime_type` | `TEXT` | 标准 MIME 类型（结合文件扩展名修正通用流类型） |
| `size_bytes` | `INTEGER` | 文件字节大小 |
| `sha256` | `TEXT` | 内容 SHA-256 摘要 |
| `description` | `TEXT` | 可选资源说明 |
| `storage_rel_path` | `TEXT` | 相对 `resources_root` 的物理路径（不对外序列化） |
| `created_at` / `updated_at` | `DATETIME` | 创建与更新时间 |

核心索引：`(team_id, resource_path, id DESC)`、`(team_id, mime_type, id DESC)`、`(team_id, creator_id, id DESC)`。

---

## 3. 核心业务机制（`resourceService`）

1. **`resource_path` 归一与前缀范围查询**：
   - 上传时若省略 `resource_path` 或以 `/` 结尾（如 `"/reports/"`），自动拼接净化后的源文件名；拦截 `..`、反斜杠、连续 `//` 与控制字符。
   - `prefix` 与 `mime_type` 过滤均采用 B-Tree 字符串半开区间范围查询（`col >= p AND col < next_prefix(p)`），天然规避 SQLite `LIKE` 中 `_` / `%` 通配符逃逸并直接命中复合索引。
2. **宿主与 Docker 容器双向文件传输**：
   - **宿主环境（`ExecEnv.HOST`）**：上传校验源文件 `realpath` 在 `team_workdir` 内（防软链接读取 `setting.json` / `data.db`）；下载默认使用 `resource_path` 末尾文件名落入 `agent_workdir` 内，已有同名文件且 `overwrite=False` 时拒绝覆盖。
   - **容器环境（`ExecEnv.CONTAINER`）**：受管容器 `/workspace/self` 与 `/workspace/team_shared` 映射回宿主目录处理（`team_shared` 禁写）；容器私有路径或外部容器通过 `docker cp` TAR 流传输，上传时先检查首包 TAR Header 即刻拦截目录、软链接、空文件与超限大文件。
3. **属主删除与生命周期联动**：
   - 删除时校验 `team_id`；Agent 仅允许删 `creator_id == agent_id` 的记录，Operator 可删任意记录。
   - `teamService.clear_team_data` 与 `delete_team` 同步清空 `team_resources` 表记录与 `resources/team_<team_id>/` 物理目录；`clear_agent_data` 不删资源。

---

## 4. 接口与工具设计

### 4.1 Agent 工具与 `console` 命令组

在 `funcToolService/tools.py` 新增 5 个工具（`ToolVisibility.BOTH`，通过 `@tool(console=ConsoleCommand("resource", ...))` 自动派生 `console` 子命令，查询类归 `BASIC`、写删类归 `WRITE`）：

| 工具名 | `console` 命令 | 核心参数与说明 |
|---|---|---|
| `upload_resource` | `resource upload <file_path>` | 可选 `--resource-path`（省略或 `/` 结尾时自动拼原文件名）、`--description` |
| `list_resources` | `resource ls` | 可选 `--prefix`、`--mime-type`（支持前缀如 `image/`）、`--creator-id`、`--kw` |
| `get_resource` | `resource get <id>` | 按正整数 ID 查询单条元数据 |
| `download_resource` | `resource download <id>` | 可选 `--dest-path`、`--overwrite`；落地到当前宿主或容器工作区 |
| `delete_resource` | `resource rm <id>` | 按正整数 ID 删除该 Agent 自己创建的资源 |

**整数选项的值域例外**：console 的 `integer` 选项默认按「正整数」收敛（id 语义），而 `--creator-id -1`（`-1` = Operator 的创建者 id）与 `--offset 0`（第一页）是合法值。这两个参数在 `Arg(Target(..., allow_non_positive=True))` 上声明例外；同一命令的 `--limit` 与位置槽 `<id>` 仍只收正整数。

### 4.2 HTTP 接口（`resourceController.py`）

全部继承 `BaseHandler`（自动接入 Token 鉴权与演示模式只读拦截）：

| 方法与路由 | 说明 |
|---|---|
| `GET /teams/(\d+)/resources/list.json` | 支持 `prefix` / `mime_type` / `creator_id` / `keyword` / `limit` / `offset` 查询；返回 `{"resources": [...], "total": N}`（`total` 是**筛选后**总数，不是本页条数） |
| `POST /teams/(\d+)/resources/upload.json` | `multipart/form-data` 上传（`file`、`resource_path?`、`description?`），返回 `GtResource` |
| `GET /teams/(\d+)/resources/(\d+).json` | 查询单条资源元数据 |
| `GET /teams/(\d+)/resources/(\d+)/content` | 分块输出文件内容流（下载文件名取 `resource_path` 末段；HTML/SVG/脚本类强制降级防 XSS） |
| `POST /teams/(\d+)/resources/(\d+)/delete.json` | 操作者物理删除指定资源 |

---

## 5. Web 管理后台接入要点

1. **挂载位置**：在 `SettingsPage.vue` 左侧导航新增 `resources`（资源管理）分段，不动 `ConsolePage`。
2. **界面组成**：顶部 Team 切换下拉 + 上传弹窗（支持拖拽，可填 `resource_path`）+ 筛选栏（路径前缀、`mime_type` 快捷筛选、来源、关键词）+ 资源表格（前端将 `creator_id` 映射为 Operator 或成员名）。
3. **鉴权安全预览**：封装 `requestBlob` 携带 `Authorization` 头拉取内容流，按 `mime_type` 对图片、PDF、文本/Markdown/代码做只读弹窗预览，关闭时 `URL.revokeObjectURL` 释放内存。

---

## 6. 改动模块清单

| 模块路径 | 改动概要 |
|---|---|
| `assets/migrate/0024_add_team_resources.sql` | 新建 `team_resources` 表与索引 |
| `src/appPaths.py`、`src/util/configUtil/configTypes.py` | 新增 `RESOURCES_ROOT` 派生常量与 `max_resource_size_mb` 配置 |
| `src/util/resourceUtil.py` | `resource_path` 规范化与补全、MIME 推断、宿主路径边界检查 |
| `src/model/dbModel/gtResource.py`、`src/dal/db/gtResourceManager.py` | ORM 模型与数据库 CRUD / 前缀半开区间查询 |
| `src/service/resourceService.py`、`src/service/teamService.py`、`src/backend_main.py` | 资源核心业务逻辑、宿主/容器文件桥接、服务启停与团队清理联动 |
| `src/service/funcToolService/tools.py`、`consoleRegistry.py`、`toolRegistry.py` | 注册 5 个资源工具并接入 `console resource` 命令组 |
| `src/controller/resourceController.py`、`src/route.py` | 管理后台资源 HTTP 接口与路由注册 |
| `frontend/src/api/`、`frontend/src/components/settings/` | `requestFormData`/`requestBlob` 封装与管理后台「资源管理」组件 |
