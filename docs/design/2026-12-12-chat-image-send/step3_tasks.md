# 对话粘贴与发送图片 — 开发任务表（Step 3）

> **日期**：2026-12-12  
> **关联文档**：[step1_product.md](./step1_product.md) · [step2_technical.md](./step2_technical.md)

---

## 1. 依赖关系与实施顺序

```text
T1 后端模型与迁移 ──► T2 发送接口与校验 ──► T3 Agent Prompt 透传
                            │
                            ▼
                     T4 前端 API 与共享逻辑
                       ├──► T5 PC 端输入与展示接入
                       └──► T6 手机端输入与展示接入
```

- **Phase 1（后端底座）**：`T1` → `T2` → `T3` 可独立完成并跑通后端单测与 API 测试。
- **Phase 2（前端共享层）**：`T4` 依赖 `T2` 接口契约确定，完成后 `T5`（PC）与 `T6`（手机端）可并行推进。

---

## 2. 开发任务拆分

| 编号 | 任务 | 涉及文件 / 模块 | 关键交付物 | 依赖 |
|------|------|----------------|------------|------|
| **T1** | 后端消息模型、迁移与序列化 | `src/model/dbModel/gtRoomMessage.py`、`assets/migrate/0029_add_room_message_attachments.sql`、`messageStore.py` | 新增 `0029` 迁移文件为 `room_messages` 增加 `attachments_json`；重写 `GtRoomMessage.to_json()` 解析输出 `attachments: list[dict]` 并将 `attachments_json` 加入 `JSON_EXCLUDE` | — |
| **T2** | 发送接口扩展、校验与系统前缀隔离 | `src/controller/roomController.py`、`src/controller/superviseController.py`、`src/service/resourceService.py`、`src/util/resourceUtil.py` | `SendMessageRequest` 与 `SuperviseRequest` 新增 `resource_ids`；允许空 `content` + 非空 `resource_ids`；校验数量上限（≤4）、同团队与图片 MIME；`list_resources`/`count_resources` 默认排除 `/.system/%` 并校验保留前缀 | T1 |
| **T3** | Agent Prompt 透传与读图权限确认 | `src/service/agentService/promptBuilder.py`、`src/service/agentService/toolRegistry.py` | `build_turn_begin_prompt_from_messages` 与 `build_turn_update_prompt` 在渲染层追加 `[附件: resource_id=..., filename="...", mime_type="..."]`（不改 `msg.content`）；核查 `download_resource` 工具权限档位 | T1 |
| **T4** | 前端 API、归一化与共享附件 Composable | `frontend/src/api/types/raw.ts`、`frontend/src/types/`、`frontend/src/realtime/runtimeStore.ts`、`frontend/src/realtime/roomPreview.ts`、`frontend/src/api/rooms.ts`、`frontend/src/api/agents.ts`、新增 `useChatImageAttachments.ts` | `RawMessageInfo`、`normalizeMessage`、`MessageInfo` 同步加 `attachments`；`messageIdentity` 纳入附件摘要；`resolveRoomPreview` 空正文返回 `[图片]`；`useChatImageAttachments` 本地 `ObjectURL` 预览、发送时上传到 `/.system/chat/`（`uploadedResource` 缓存防重传）及 Blob URL 缓存 | T2 |
| **T5** | PC 端输入与消息流接入 | `ChatComposer.vue`、`ChatPanel.vue`、`MessageStream.vue`、`AgentActivityDialog.vue` | 粘贴 / 选图 / 拖拽接入、待发送缩略图预览条、气泡内单图/多图网格、点击打开模态灯箱（切图/关闭/下载） | T4 |
| **T6** | 手机端输入与消息流接入 | `MobileChatComposer.vue`、`MobileChatPage.vue`、`MobileMessageList.vue`、`MobileAgentActivityPanel.vue` | 相册/拍照按钮与粘贴接入、预览条（兼容虚拟键盘视口）、消息流缩略图网格、全屏预览覆盖层（预留横屏安全区） | T4 |

---

## 3. 复用说明

1. **上传与内容流**：直接复用后端 `TeamResourceUploadHandler`（`POST /teams/<id>/resources/upload.json`）与 `TeamResourceContentHandler`（`GET /teams/<id>/resources/<resource_id>/content`），以及前端 `uploadResource` / `fetchResourceContent`，不新造上传接口或临时图床。
2. **图片校验规则**：`useChatImageAttachments.ts` 复用 [resourceUploadRules.ts](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/components/settings/resourceUploadRules.ts) 的纯函数校验风格（空文件 / 超限 / 非图片类型即时报错）。
3. **手机端双场景共用**：[MobileChatComposer.vue](file:///Volumes/PDATA/GitDB/TeamAgent/frontend/src/mobile/components/chat/MobileChatComposer.vue) 已同时用于房间对话页与 Agent 督导活动页，接入图片能力后两处自动同时生效。
4. **Agent 读图工具**：Agent 侧不新增工具、不注入多模态上下文，直接复用现有 `get_resource` / `read_image` 等资源读取能力按 `resource_id` 按需查看。

---

## 4. 测试检查清单

### 4.1 后端测试（`./scripts/run_tests.sh` + `tests/api`）
- [ ] **数据库迁移**：无 `attachments_json` 列的旧库升级后 `_migrations` 记录 `0029_*`、历史消息可读（`attachments` 为 `[]`）、重启幂等。
- [ ] **正常发送与实时广播**：纯图片（`content=""` + `resource_ids`）与图文混排在 `POST /rooms/{id}/messages.json`、`POST /agents/{id}/supervise.json` 均成功落库并经 WS 广播 `attachments`（而非原始 `attachments_json` 字符串）。
- [ ] **校验拦截与目录隔离**：`content` 与 `resource_ids` 同空、超过 4 张、引用其他团队资源 ID、引用非图片 MIME 资源（如 PDF，不信任前端 MIME）均被服务端拒绝；`/.system/chat/` 图片不出现在默认 `list_resources` 与 `total` 中，且普通上传不能写入 `/.system/`。
- [ ] **Prompt 构造**：`promptBuilder` 对带附件消息正确输出 `[附件: resource_id=..., filename="...", mime_type="..."]`，不污染 `msg.content`，纯图片消息不丢失发送者与时间上下文。

### 4.2 前端测试（`cd frontend && npx vue-tsc --noEmit && npm run test:run`）
- [ ] **归一化与双路径一致**：HTTP 历史与 WS 实时消息经 `normalizeMessage` 后均携带 `attachments`；纯图片消息在 `resolveRoomPreview` 显示 `[图片]`，且 `messageIdentity` 不撞键。
- [ ] **共享 Composable 与鉴权加载**：非图片/HEIC/超限/空文件拦截、`uploadAll` 按 `/.system/chat/...` 上传、部分失败后重试不重复上传已成功图片；开启 auth 时经 `fetchResourceContent` 加载 Blob URL，卸载正确 `revokeObjectURL`。
- [ ] **资源被删边界**：对应资源被物理删除后，消息流渲染占位图且不崩溃、不阻断其它消息。
- [ ] **PC 端**：`ChatComposer` 粘贴/选图/拖拽加入待发列表、上传失败保留草稿；`MessageStream` 渲染缩略图与点击打开灯箱。
- [ ] **手机端**：`MobileChatComposer` 选图/粘贴与发送、`MobileMessageList` 渲染缩略图与全屏预览；`ios-hig-p0.test.ts`、`reused-pc-styles.test.ts` 与 `higTouchTargets.test.ts` 全部通过。
