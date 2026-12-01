# 团队资源服务（Resource Service） - 开发任务表

> **关联文档**：[产品文档](./step1_product.md) · [技术文档](./step2_technical.md)

## 任务概览

共 8 个任务，按依赖顺序排列。任务 1~5 是后端核心，任务 6~7 是对外入口，任务 8 是前端。

```mermaid
flowchart LR
    T1["1 数据层"] --> T3["3 服务层核心"]
    T2["2 工具函数"] --> T3
    T3 --> T4["4 容器桥接"]
    T3 --> T5["5 团队清理联动"]
    T3 --> T7["7 HTTP 接口"]
    T4 --> T6["6 Agent 工具与 console"]
    T7 --> T8["8 管理后台前端"]
```

---

## 任务列表

### 任务 1：数据层（配置、迁移、模型、DAL）

**依赖**：无

**文件**：
- `src/appPaths.py`、`src/util/configUtil/configTypes.py`（修改）
- `assets/migrate/0024_add_team_resources.sql`（新建）
- `src/model/dbModel/gtResource.py`（新建）
- `src/dal/db/gtResourceManager.py`（新建）、`src/dal/db/__init__.py`（修改）

**子任务**：
- [ ] 新增 `RESOURCES_ROOT`；`SettingConfig` 新增 `resources_root`（测试环境指向 `test_data/resources`）与 `max_resource_size_mb`（默认 50）
- [ ] 迁移建表 `team_resources` 及三个复合索引
- [ ] `GtResource` 模型，`JSON_EXCLUDE = ["storage_rel_path"]`
- [ ] DAL：插入、按 ID + team 查询、删除、按团队批量删除、列表查询（`prefix` / `mime_type` 前缀用半开区间，`creator_id`、`keyword` 过滤，分页 + 总数）

**验收**：迁移可执行；前缀 `/report` 能命中 `/report_v2`、`/reports/a`（纯字符串前缀），路径含 `_`、`%` 时不误匹配。

---

### 任务 2：工具函数 `resourceUtil`

**依赖**：无

**文件**：`src/util/resourceUtil.py`（新建）

**子任务**：
- [ ] `normalize_resource_path(raw, source_file_name)`：补首部 `/`；为空或以 `/` 结尾时拼接源文件名；拦截 `..`、`.`、`\`、`//`、控制字符，限制深度与长度
- [ ] `sanitize_file_name`：剥离两种路径分隔符，拦截空名与控制字符
- [ ] `detect_mime_type(file_name, declared_mime)`：扩展名表修正 `application/octet-stream`，`mimetypes` 兜底
- [ ] `is_path_within(path, root)`：基于 `realpath` 的边界校验（防软链接逃逸）

**验收**：单元测试覆盖上述边界情况。

---

### 任务 3：服务层核心 `resourceService`（宿主环境）

**依赖**：任务 1、2

**文件**：
- `src/service/resourceService.py`（新建）
- `src/backend_main.py`（修改，接入启停）
- `src/constants.py`（修改，补充错误码常量，如有需要）

**子任务**：
- [ ] 接入生命周期注解（`s_status` + `startup` / `shutdown`）；`startup` 创建目录并清理 `.staging/` 残留
- [ ] 通用入库流程：写 `.staging` 临时文件 → 校验非空与大小 → 计算 SHA-256 → 原子移入 `team_<id>/<桶>/<uuid><ext>` → 写库（失败删盘）
- [ ] `upload_from_bytes`（供 HTTP 使用）与 `upload_from_agent`（宿主路径，校验在 `team_workdir` 内）
- [ ] `list_resources` / `get_resource`
- [ ] `download_to_agent`（宿主）：目标须在 `agent_workdir` 内，默认文件名取 `resource_path` 末段，`overwrite` 控制覆盖
- [ ] `delete_resource(team_id, resource_id, actor_id)`：Agent 只能删自己的；先删库后删盘
- [ ] `open_content(team_id, resource_id)`：供 HTTP 输出文件流，物理文件缺失时报 `resource_blob_missing`
- [ ] 将 `service.resourceService` 加入 `tests/lifecycle/service/test_service_lifecycle.py` 受检清单

**验收**：写库异常时无孤儿文件；Agent 删他人资源被拒绝；跨团队 ID 返回 `resource_not_found`。

---

### 任务 4：容器环境文件桥接

**依赖**：任务 3

**文件**：`src/service/resourceService.py`（修改）

**子任务**：
- [ ] 按 Agent 当前执行环境分派：宿主 / 受管容器挂载路径 / 容器私有路径或外部容器
- [ ] 受管容器 `/workspace/self`、`/workspace/team_shared` 映射回宿主目录（`team_shared` 禁止下载写入）
- [ ] 上传：`docker cp <cid>:<path> -` 读 TAR 流，先解析 Header 拦截目录、软链接、空文件、超限文件，再流式落盘
- [ ] 下载：构造 TAR 流送入 `docker cp - <cid>:<dir>`；`overwrite=False` 时先探测目标是否存在
- [ ] 外部容器传相对路径时报错，要求绝对路径
- [ ] 子进程超时与异常时按进程组回收

**验收**：使用 Mock `DockerCli` 的集成测试覆盖上传、下载、各类拦截场景。

---

### 任务 5：团队生命周期联动

**依赖**：任务 3

**文件**：`src/service/teamService.py`（修改）

**子任务**：
- [ ] `resourceService.delete_all_team_resources(team_id)`：删库记录 + 删 `team_<id>/` 目录
- [ ] `clear_team_data` 调用并把 `resources` 计入返回统计
- [ ] `delete_team` 调用清理
- [ ] 确认 `clear_agent_data`、`export_team_preset` 不涉及资源

**验收**：清空 / 删除团队后库记录与磁盘目录均清空；清除 Agent 数据后资源保留。

---

### 任务 6：Agent 工具与 `console` 命令

**依赖**：任务 4

**文件**：
- `src/service/funcToolService/tools.py`（修改）
- `src/service/funcToolService/consoleRegistry.py`（修改，`RESOURCE_ORDER` 加 `resource`）
- `src/service/agentService/toolRegistry.py`（修改，登记类目）

**子任务**：
- [ ] 新增 `upload_resource` / `list_resources` / `get_resource` / `download_resource` / `delete_resource`，`ToolVisibility.BOTH`
- [ ] 各工具挂 `ConsoleCommand("resource", ...)`，`get` / `download` / `rm` 以正整数 `<id>` 为位置参数，`upload` 以 `<file_path>` 为位置参数
- [ ] 类目：`list` / `get` 为 `BASIC`，`upload` / `download` / `delete` 为 `WRITE`
- [ ] 工具 docstring 写清用途与参数（会作为模型可见说明与 `console help`）
- [ ] 同步更新 console 自举数量相关的校验 / 测试（如有工具总数断言）

**验收**：`help resource` 正常渲染；`console` 调用与直调结果一致；D2 关闭时工具收敛为仅 console 可见。

---

### 任务 7：HTTP 接口

**依赖**：任务 3

**文件**：
- `src/controller/resourceController.py`（新建）
- `src/route.py`（修改）
- `src/backend_main.py`（修改，`HTTPServer` 的 `max_body_size` 按配置放大）

**子任务**：
- [ ] `list.json`、`upload.json`（`multipart/form-data`）、`{id}.json`、`{id}/content`、`{id}/delete.json`
- [ ] 返回值直接复用 `GtResource` 序列化
- [ ] `content` 接口：分块输出；`Content-Disposition` 使用 RFC 5987 编码；HTML / SVG / 脚本类强制降级；加 `nosniff`

**验收**：API 测试覆盖上传、筛选、下载、删除，以及鉴权开启时的 401。

---

### 任务 8：管理后台「资源管理」前端

**依赖**：任务 7

**文件**：
- `frontend/src/api/client.ts`（修改，新增 `requestFormData` / `requestBlob`）
- `frontend/src/api/resources.ts`（新建）、`frontend/src/api/index.ts`（修改）
- `frontend/src/components/settings/sections.ts`、`settingsNavItems.ts`（修改）
- `frontend/src/components/settings/ResourcesSettingsSection.vue`、`ResourceUploadDialog.vue`、`ResourcePreviewModal.vue`（新建）
- `frontend/src/pages/SettingsPage.vue`（修改）
- `frontend/src/locales/zh-CN.json`、`en.json`（修改）

**子任务**：
- [ ] 导航新增 `resources` 分段
- [ ] 主面板：团队切换、筛选栏（路径前缀 / 类型 / 来源 / 关键词）、资源表格、复制 ID、删除确认
- [ ] 上传弹窗：多文件、拖拽、资源路径与说明、前端预校验空文件与超限
- [ ] 预览弹窗：按 `mime_type` 分派图片 / 文本 / PDF / 其他；SVG 按源码展示；关闭时释放 `ObjectURL`；遮罩 `z-index < 200`
- [ ] 前端单测

**验收**：Web 与桌面端（开启 Token 鉴权）均可正常预览与下载。

---

## 测试检查清单

- [ ] `./scripts/run_tests.sh` 默认测试全绿（unit + integration + lifecycle）
- [ ] `./scripts/run_tests.sh tests/api` 资源接口用例通过
- [ ] `frontend` 单测通过
- [ ] 手动验证：后台上传 → Agent（宿主 / 容器）拉取；Agent 上传 → 后台预览下载；清空团队后磁盘无残留
