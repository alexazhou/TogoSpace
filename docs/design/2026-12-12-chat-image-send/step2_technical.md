# 对话粘贴与发送图片 — 技术方案（Step 2）

> **日期**：2026-12-12  
> **关联产品方案**：[step1_product.md](./step1_product.md)  
> **关联已有方案**：[资源存储技术方案](../2026-12-02-resource-storage/step2_technical.md)

---

## 1. 总体架构与核心链路

本方案充分复用现有的**团队资源存储（`resourceService`）**与**实时消息总线（`chatRoom` / `messageBus`）**，采用「**前端暂存待发图片 → 点击发送时统一上传拿 `resource_id` → 随消息携带附件引用发出 → 前端按资源内容接口渲染 → Agent 侧透传 `resource_id` 按需读取**」的链路：

```text
[用户输入区] 粘贴 / 选图 / 拖拽
       │  (前置校验：图片格式 / 单张大小 / 单条数量上限；仅浏览器本地 ObjectURL 预览，不上传)
       ▼
[点击发送] 并发上传尚未上传的图片：POST /teams/{team_id}/resources/upload.json
       │  (已成功上传的项缓存 resource_id；若部分失败则保留草稿与缓存，重试只补传失败项)
       ▼
[发送消息] POST /rooms/{room_id}/messages/send.json  或  POST /agents/{agent_id}/supervise.json
       │  请求体：{ content, resource_ids, insert_immediately }
       ▼
[后端持久化 & 广播]
  ├─ 校验 resource_ids 归属当前 team 且为图片类型
  ├─ GtRoomMessage 持久化 content + attachments（resource_id / filename / mime_type）
  ├─ WebSocket 推送 room_message（含 attachments）给 PC / 手机端
  └─ Agent 轮次构造 Prompt 时在消息文本附带 [附件: resource_id=..., filename=..., mime_type=...]
```

---

## 2. 后端设计（遵循四层架构）

严格遵守 `controller -> service -> dal -> model -> util` 分层约束：

### 2.1 数据模型与迁移（`model` / `dal`）

1. **`GtRoomMessage`**（[gtRoomMessage.py](file:///Volumes/PDATA/GitDB/TeamAgent/src/model/dbModel/gtRoomMessage.py)）：
   - 表 `room_messages` 新增可空 JSON 列 `attachments: list[dict] | None = JsonField(null=True)`（`src/model/dbModel/base.py` 的 `JsonField`，底层是 TEXT，读写自动与 JSON 互转；列名沿用仓内约定「名词本身」，不带 `_json` 后缀），存储结构化附件元信息数组，包含 `resource_id`、`filename` 与 `mime_type`（便于 Agent 在获取资源前识别类型与文件名，也避免列表查询 N+1 JOIN `resources` 表）：
     ```json
     [
       {
         "resource_id": 42,
         "filename": "screenshot.png",
         "mime_type": "image/png"
       }
     ]
     ```
   - **数据库迁移**：遵循项目唯一迁移机制（`src/db.py` `migrate_database`），新增 `assets/migrate/0029_add_room_message_attachments.sql`：
     ```sql
     ALTER TABLE room_messages ADD COLUMN attachments TEXT;
     ```
   - **能力边界说明**：选用 `attachments` 列存储意味着不提供基于 SQL JOIN 的反向引用计数（如「删除资源前提示被 N 条消息引用」），资源被物理删除后相关消息展示占位图。

2. **消息序列与 API 响应**：
   - `attachments` 列用 `JsonField` 后，`to_json()` 拿到的已是 `list[dict] | None`。仍需在 `GtRoomMessage.to_json()` 上兜一层：`None` 或非数组一律输出 `attachments: []`（存量行为 `NULL`），保证老消息、无附件消息对外恒为数组。
   - HTTP 历史接口与 WebSocket `ROOM_MSG_ADDED` / `ROOM_MSG_CHANGED` 均经由 `to_json()` 序列化，改此一处即可两端同步。

### 2.2 接口变更（`controller`）

1. **上传复用与资源目录规范**：
   - 直接复用 `TeamResourceUploadHandler`（`POST /teams/<id>/resources/upload.json`，见 [resourceController.py](file:///Volumes/PDATA/GitDB/TeamAgent/src/controller/resourceController.py)）与 `TeamResourceContentHandler`（`GET /teams/<id>/resources/<resource_id>/content`，已自带 `X-Content-Type-Options: nosniff`、`resolve_content_mime` 危险类型降级与 `Cache-Control: no-store` 防线）。
   - **系统保留前缀与列表隔离**：
     - `/.system/` 为系统功能资源保留前缀，聊天图片统一存储在 `/.system/chat/<yyyyMMdd>/<短随机前缀>_<filename>`，避免剪贴板默认同名（如 `image.png`）冲突。
     - `resourceService.list_resources` 与 `count_resources` 默认排除 `resource_path LIKE '/.system/%'`（保留 `include_system=True` 参数供内部按需查询），避免聊天截图淹没「设置 → 资源管理」列表。
     - 在 `normalize_resource_path`（或上传 service 入口）增加保留前缀校验：普通用户手动上传拒绝写入 `/.system/`，仅内部系统功能入口（或显式系统标记）允许写入。

2. **房间发消息**：`RoomMessagesHandler.post`（`POST /rooms/{id}/messages/send.json`，见 [roomController.py](file:///Volumes/PDATA/GitDB/TeamAgent/src/controller/roomController.py)）
   - `SendMessageRequest` 新增可选字段 `resource_ids: list[int] = Field(default_factory=list)`。
   - `content` 允许为空字符串 `""`，改为校验 `bool((content and content.strip()) or resource_ids)`，任一非空即可发送。

3. **督导发指令**：`AgentSuperviseHandler.post`（`POST /agents/{id}/supervise.json`，见 [superviseController.py](file:///Volumes/PDATA/GitDB/TeamAgent/src/controller/superviseController.py)）
   - `SuperviseRequest` 同样新增可选字段 `resource_ids: list[int] = Field(default_factory=list)`，放宽 `content` 与 `resource_ids` 至少其一非空。

### 2.3 业务逻辑与校验（`service`）

1. **附件解析与校验**：
   - 在 `roomService` / `resourceService` 提供统一校验方法：
     - 单条消息 `resource_ids` 数量上限校验（如最多 `4` 张，超限抛 `invalid_request`）。
     - 按 `team_id` 批量查询并校验每个 `resource_id` 均存在、属于当前房间所属团队（防止跨团队越权引用），且 `mime_type` 为允许的图片类型（`image/png`、`image/jpeg`、`image/webp`、`image/gif`）。
     - 校验通过后，由服务端按 `resources` 表记录构造 `[{ "resource_id", "filename", "mime_type" }]`（`filename` 取 `resource_path` 文件名）传给 `chatRoom.add_message(..., attachments=...)`。

2. **Agent 侧按需读取（[promptBuilder.py](file:///Volumes/PDATA/GitDB/TeamAgent/src/service/agentService/promptBuilder.py)）**：
   - 在 `build_turn_begin_prompt_from_messages` 与 `build_turn_update_prompt` 构造传给 Agent 的消息文本时，若 `msg.attachments` 非空，仅在渲染输出这一层拼接附件提示，**不得回写修改 `msg.content`**：
     ```text
     [附件: resource_id=42, filename="screenshot.png", mime_type="image/png"]
     ```
   - 当消息为纯图片（`content` 为空）时，Agent 仍能收到完整的发送者、时间与 `[附件: resource_id=...]` 文本，不会因空正文而丢失上下文。
   - **工具链前提**：目前 Agent 读图链路为 `get_resource`（BASIC）→ `download_resource`（WRITE）→ `read_image`（READ）。实施时需确认默认工具权限包含 `WRITE`（或评估将只读下载资源纳入 `READ` 档），否则无 `WRITE` 权限的角色无法下载图片文件。

---

## 3. 前端设计（PC & 手机端共用逻辑 + 分端 UI）

### 3.1 共享能力抽离（避免两端重复实现）

1. **API 类型、归一化与预览（关键链路）**：
   - `RawMessageInfo`（`frontend/src/api/types/raw.ts`）与 `MessageInfo`（`frontend/src/types/`，由 `frontend/src/api` 统一导出）均新增 `attachments?: MessageAttachment[]`（`{ resource_id: number; filename: string; mime_type: string }`）。
   - `normalizeMessage(teamId, raw)`（`frontend/src/realtime/runtimeStore.ts`）必须同步透传 `attachments: raw.attachments ?? []`，保证 HTTP 历史与 WS 实时两条路径口径一致。
   - `messageIdentity`（`frontend/src/realtime/runtimeStore.ts`）：对无 `db_id` 的临时消息生成身份键时将 `attachments` 摘要纳入，避免多条纯图片消息撞键。
   - `resolveRoomPreview`（`frontend/src/realtime/roomPreview.ts`）：当 `lastMessage.content` 为空且存在 `attachments` 时，返回 `[图片]` 占位（有正文时展示正文）。
   - `postRoomMessage(roomId, content, insertImmediately, resourceIds?)`（`frontend/src/api/rooms.ts`）与 `superviseAgent(agentId, content, insertImmediately, resourceIds?)`（`frontend/src/api/agents.ts`）支持传入 `resourceIds`。

2. **纯校验与暂存/发送上传 Composable**（建议放在 `frontend/src/composables/useChatImageAttachments.ts`）：
   - 常量与校验规则（复用 [resourceUploadRules.ts](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/components/settings/resourceUploadRules.ts) 思路）：
     - 支持 MIME：`image/png`、`image/jpeg`、`image/webp`、`image/gif`（不含未转换的 `image/heic`）。
     - 数量上限：单条消息最多 `4` 张；单张大小上限对齐后端 `max_resource_size_mb`（复用前端配置下发值或明确同步 `MAX_RESOURCE_SIZE_MB`）。
   - 状态管理：维护本地待发送列表 `items: PendingImageItem[]`，每项含 `{ localId, file, previewUrl, uploadedResource?: ResourceItem }`。输入阶段仅本地校验并生成 `URL.createObjectURL(file)` 缩略图，不产生服务端请求与孤儿文件。
   - 方法：`addFiles(files)`、`remove(localId)`、`uploadAll(teamId)`（仅对尚未缓存 `uploadedResource` 的项并发调用 `uploadResource`，并将成功结果写回 `uploadedResource` 缓存）、`clear()`、`dispose()`（卸载时释放 `URL.createObjectURL`）。
   - 发送拦截：`canSend` 条件为 `!sending && (draft.trim().length > 0 || items.length > 0)`；点击发送后先执行 `uploadAll(teamId)` 拿到全部 `resource_ids` 再发消息；若上传或发消息失败，保留草稿、待发图片及已缓存的 `uploadedResource`，重试时只补传未成功项，不重复上传。

3. **图片内容加载与缓存**：
   - 桌面端与手机端开启 Token 鉴权时，`<img>` 直接写裸 `/teams/.../content` URL 无法携带 `Authorization` 头。
   - 统一封装带缓存的 Blob URL 加载器（复用现有 `fetchResourceContent(teamId, resourceId)` → `URL.createObjectURL`），按 `(teamId, resourceId)` 缓存，避免列表重渲染重复请求。

### 3.2 输入区接入

- **PC 端**：
  - [ChatComposer.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/components/chat/ChatComposer.vue)：绑定 `@paste` 拦截 `clipboardData.files` / `items` 中的图片；增加选图按钮（`<input type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple hidden>`）；配合拖拽投放区展示预览条。
  - [AgentActivityDialog.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/components/agent/AgentActivityDialog.vue) 督导输入区：复用同一个 `useChatImageAttachments`，支持粘贴、选图与拖拽。
- **手机端**：
  - [MobileChatComposer.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/mobile/components/chat/MobileChatComposer.vue)：在输入条左侧增加图片按钮（`accept="image/*"` 调起系统相册/拍照），支持 `@paste`，预览条置于 `.mx-composer__row` 上方，兼容虚拟键盘弹出时的视口高度。
  - 房间对话页（[MobileChatPage.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/mobile/pages/MobileChatPage.vue)）与 Agent 督导页（[MobileAgentActivityPanel.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/mobile/components/agent/MobileAgentActivityPanel.vue)）均共用 `MobileChatComposer` 的图片发送能力。

### 3.3 消息流展示与大图预览

- **PC 端**：[MessageStream.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/components/chat/MessageStream.vue) 内嵌图片网格组件（单图限宽限高、多图网格、失败重试），点击打开模态灯箱（支持左右切图、ESC/遮罩关闭、下载）。
- **手机端**：`MobileMessageList.vue` 复用同一缩略图网格数据逻辑，点击打开移动端全屏预览覆盖层（需预留横屏安全区 `var(--mx-safe-left)` / `var(--mx-safe-right)`）。

---

## 4. 关键边界与风险控制

1. **内存与对象 URL 释放**：预览条本地缩略图和消息流拉取的 Blob URL 需在移除或组件卸载时调用 `URL.revokeObjectURL`，防止长时间停留页面内存泄漏。
2. **防重传与防连点**：点击发送即进入 `sending` 态禁用发送按钮；`uploadAll` 缓存已成功图片的 `uploadedResource`，避免部分失败重试时重复上传同一张图。
3. **跨团队隔离**：后端校验 `resource_ids` 必须属于 `gt_room.team_id`，不信任前端传入的 `resource_path` 或 `mime_type`（全部以服务端 `resources` 表记录为准）。
4. **向后兼容**：老消息 `attachments` 为 `NULL` 时序列化为 `[]`，现有房间消息接口、WS 推送与 Agent Prompt 逻辑无需额外兼容分支。
