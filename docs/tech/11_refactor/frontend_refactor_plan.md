# 前端代码清理与重构计划

> 记录日期：2026-11-29
> 范围：`frontend/src/`（Vue 3 + TypeScript + Vite）
> 关联文档：[frontend_architecture_optimization.md](./frontend_architecture_optimization.md)
> 目标：按「先清理死代码 → 再抽公共基础 → 最后拆大模块」的顺序推进，每一步都保持 `npm run test:run` 与 `npm run build`（`vue-tsc --noEmit && vite build`）全绿。

---

## 阶段一：清理无用代码与历史遗留

### 1. 移除废弃页面 `TeamDetailPage.vue`
- **现状**：`frontend/src/router.ts` 已将 `/teams/:teamId/detail` 重定向至 `settings`，`frontend/src/pages/TeamDetailPage.vue` 在 `src/` 中无任何引用。
- **操作**：
  - 删除 `frontend/src/pages/TeamDetailPage.vue`。
  - 更新 `frontend/src/components/console/ConsoleTaskTreePanel.vue` 中引用其名称的注释。
  - 保留仍在被设置页使用的 `TeamInfoCard.vue` 和 `TeamMembersCard.vue`。

### 2. 移除过渡期快照 `_golden_AgentActivityItem.vue`
- **现状**：`frontend/src/components/agent/_golden_AgentActivityItem.vue`（1,500 行）仅服务于 `frontend/src/components/agent/__tests__/activityDomEquivalence.test.ts`，其注释已明确在拆分合并后可删除。
- **操作**：
  - 删除 `frontend/src/components/agent/_golden_AgentActivityItem.vue`。
  - 删除 `frontend/src/components/agent/__tests__/activityDomEquivalence.test.ts`。
  - 保留其余功能性测试（`AgentActivityItem*.test.ts`、`activityStyleHitSet.test.ts`）。

---

## 阶段二：抽取公共组件与基础工具

> 先把公共组件和存储工具抽出来，后续拆分 `SettingsPage` 和 `ThirdPartyServicesSection` 时可以直接复用。

### 3. 抽取公共错误横幅 `<ErrorBanner>`
- **现状**：`.error-banner` 在 `TeamCreateSection.vue`、`AgentMemoryPanel.vue`、`AgentTaskPanel.vue`、`AgentActivityDialogShell.vue`、`AgentActivityPanel.vue`、`ConsoleTaskTreePanel.vue`（及已删的 `TeamDetailPage.vue`）中重复声明样式与结构。
- **操作**：
  - 新增 `frontend/src/components/ui/ErrorBanner.vue`（支持默认 slot 或 `message` prop，统一圆角、背景、边框、文字色与内边距，同时兼容暗色/浅色 token）。
  - 逐个替换上述 6 个组件中的手写 `.error-banner` 模板与重复 scoped CSS。
  - `ErrorBanner` 根元素保留 `.error-banner` class，保证现有单测（如 `AgentMemoryPanel.test.ts`）无缝兼容。

### 4. 将手写遮罩弹窗迁移至 `ModalDialog.vue`
- **现状**：虽已有 `frontend/src/components/ui/ModalDialog.vue`，但仍有 4 个弹窗手写 `position: fixed; inset: 0` 遮罩。
- **迁移范围与策略**（遵循 `frontend/src/components/ui/__tests__/modalMigrationContract.test.ts` 的行为契约，不改变遮罩点击、Esc、焦点、滚动行为与视觉参数）：
  1. `ThirdPartyServicesSection.vue` 内的 `.test-dialog-overlay` → 在拆出的测试弹窗子组件中使用 `ModalDialog`。
  2. `QuickInitModal.vue` → 迁移外层遮罩至 `ModalDialog`。
  3. `AgentTaskDetailModal.vue` → 迁移外层遮罩至 `ModalDialog`。
  4. `AgentActivityDialogShell.vue` → 评估是否适合迁移（它包含独特的侧边栏/抽屉布局与自定义关闭动画，若语义差异过大可保留定制壳子，仅对标准居中弹窗迁移）。

### 5. 收口零散 `localStorage` 直接调用
- **现状**：`main.ts`、`utils/desktopLog.ts`、`authStore.ts`、`teamStore.ts` 仍在裸调 `localStorage.getItem/setItem`。
- **操作**：
  - 在 `frontend/src/utils/storage.ts` 提供轻量同步安全读写工具 `readStorageItem(key)` / `writeStorageItem(key, value)`（内置 `typeof window !== 'undefined'` 与 `try-catch` 容错）。
  - 让 `useLocalStorageState.ts` 与上述 4 个非响应式/启动期模块共用该工具，消除裸调用与无保护读写。

---

## 阶段三：拆分巨石组件

### 6. 拆分 `ThirdPartyServicesSection.vue`（888 行 → 多子组件）
- **职责拆解**：
  - `McpServerTestDialog.vue`（或 `ThirdPartyServiceTestDialog.vue`）：抽离连接测试弹窗的模板、状态与样式，内部直接复用 `ModalDialog.vue`。
  - `McpServerEditorForm.vue`（或按实际表单区块拆分）：抽离新增/编辑第三方服务（MCP）的表单与校验逻辑。
  - `ThirdPartyServicesSection.vue` 本身收拢为列表展示、操作分发与子组件协调（目标降至 350 行以内）。

### 7. 瘦身 `SettingsPage.vue`（1,160 行 → 页面壳 + 导航/状态子模块）
- **职责拆解**：
  - 将各设置分组对应的弹窗/抽屉协调或局部表单逻辑下沉到对应 Section 或 composable（已有 `useSettingsRouting`、`useSettingsTeamDetailState`、`useSettingsTeamMutations`）。
  - 将侧边导航栏 / 移动端顶部切换抽离为 `SettingsSidebar.vue`（或 `SettingsNav.vue`）。
  - 清理页面级样式中可复用的部分，使 `SettingsPage.vue` 仅作为路由容器与 Section 编排壳（目标降至 400–500 行以内）。

---

## 阶段四：全量验证

每完成一个阶段执行一次，最终完成后执行全量检查：
1. `cd frontend && npm run test:run`（Vitest 全量单元测试）
2. `cd frontend && npm run build`（`vue-tsc --noEmit && vite build`，验证类型检查与产物构建无报错）
3. `git diff --stat` 复核改动范围，确认无遗漏或误删。
