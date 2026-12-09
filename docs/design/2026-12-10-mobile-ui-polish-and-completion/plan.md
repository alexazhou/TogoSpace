# 手机端 UI 美化与功能补全改造计划

日期：2026-12-10  
范围：`frontend/src/mobile/`（`mobile.html` 手机端独立入口）

---

## 一、背景与问题诊断（基于 390×844 真机视口浏览器巡检）

### 1.1 全局共性视觉问题
1. **开关控件未统一**：`三方服务集成`、`MCP 服务`、`团队管理` 使用全宽胶囊按钮（`.mx-btn` / `.mx-chip.is-on`）充当启用/停用开关，暗色模式下渲染为整行亮白大胶囊；而 `SettingsToggle.vue` 已在 `高级设置` 中验证可用。
2. **全宽按钮竖向堆叠**：`panels.css` 中 `.mx-btn` 默认 `width: 100%`，导致：
   - `角色管理` 左侧文字被右侧巨大「编辑」按钮挤压成 2–3 行竖条；
   - `大模型服务管理`、`MCP 服务`、`资源管理`、`团队管理` 每张卡片竖向堆叠 2–3 个全宽按钮，卡片高度膨胀，滚动冗长。
3. **下拉框双箭头（`▼ ⌄`）**：`<select>` 同时出现浏览器原生箭头与自定义 `⌄` 背景箭头。
4. **选中态对比度过低**：`.mx-segmented__item.is-active` 和 `.mx-btn--primary` 使用 `background: var(--state-success); color: #fff;`，在暗色主题下亮绿/浅青底配白字难以辨识。
5. **底部 TabBar 图标与二级路由问题**：`系统设置` Tab 使用了人像图标；设置子页面共用 `#/settings` 同一 URL，无法使用返回手势且底栏常驻遮挡内容。

### 1.2 分页面功能与体验问题
- **聊天页（`MobileChatPage.vue`）**：
  - 1:1 聊天顶部头像优先取 `current_turn_agent_id`，当轮次指针指向操作者或首位成员时会显示错误头像；
  - 群聊缺少右上角房间信息/成员列表入口；
  - 输入栏缺少 `@提及` 快速选人入口。
- **任务页（`MobileTasksPage.vue` / `MobileTaskDetailPanel.vue`）**：
  - 任务详情描述与完成说明未走 Markdown 渲染（`` `...` `` 以原始字符展示）；
  - 列表缺少当前团队标识、搜索过滤与排序优化（已完成默认正序）。
- **设置子页面（`frontend/src/mobile/components/settings/panels/`）**：
  - `ThirdPartyPanel.vue`：顶部说明文字贴边无内边距；开关为全宽按钮；
  - `McpServersPanel.vue`：空描述占位 `"—"` 多余；全宽开关与按钮堆叠；
  - `RolesPanel.vue`：左侧角色名称被右侧 `100%` 宽度的「编辑」按钮挤窄；
  - `ResourcesPanel.vue`：点击「预览」后预览区渲染在页面最底部（屏幕外），用户感知为无效点击；卡片内 `#ID` 与「预览」「删除」竖向堆叠；
  - `TokenUsagePanel.vue`：图表标题与 Y 轴顶部刻度（如 `12.5亿`）重叠；加载态显示 `"时间范围..."`；
  - `TeamsPanel.vue`：列表卡片使用全宽开关与按钮；部门按钮拉伸；
  - `ModelsPanel.vue`：服务商卡片 `模型 / 编辑 / 删除` 竖向堆叠；
  - `AdvancedPanel.vue`：当前版本显示「未设置」，与设置主页的 `0.7.0` 不一致；
  - `ThemePresetPicker` / 主题页：选项选中态区分度不足。

---

## 二、分阶段实施计划

### Phase 1：样式系统止血与核心视觉修复（本次优先落地）
1. **重构 `frontend/src/mobile/styles/panels.css`**：
   - 新增 `.mx-btn--compact` / `.mx-btn--sm` / `.mx-btn--ghost` 与横向操作栏 `.mx-inline-actions`，让卡片内操作横向紧凑排列、不再强占 100% 宽度；
   - 修复 `.mx-select`（补全 `-webkit-appearance: none; appearance: none;` 并检查冲突样式），消除双箭头；
   - 修复 `.mx-segmented__item.is-active` 与 `.mx-btn--primary` 在暗色/浅色模式下的文字对比度；
   - 新增 `.mx-panel-note` 统一文本说明的内边距（`12px 14px`）。
2. **统一开关与卡片布局**：
   - `ThirdPartyPanel.vue`、`McpServersPanel.vue`、`TeamsPanel.vue` 改用 `SettingsToggle.vue` 置于标题行右侧；
   - `RolesPanel.vue` 改为左文右紧凑「编辑」按钮；
   - `ModelsPanel.vue`、`McpServersPanel.vue`、`ResourcesPanel.vue`、`TeamsPanel.vue` 卡片底部操作改用 `.mx-inline-actions` 横向排列；移除 MCP 空 `"—"` 占位。
3. **修复高感知子页面 Bug**：
   - `ResourcesPanel.vue`：资源预览改为弹窗/Bottom Sheet 展示，点击「预览」立即可见；
   - `TokenUsagePanel.vue`：将趋势图标题移出图表顶部区域避免与 Y 轴刻度碰撞，修正加载态占位文案；
   - `AdvancedPanel.vue`：从 `appVersion` / `system/status` 正确读取并显示当前版本号；
   - `MobileTabBar.vue`：将设置图标修正为齿轮图标（`fa-gear` / SVG 齿轮）。

### Phase 2：页面功能与交互补全
1. **聊天页（`MobileChatPage.vue` / `MobileChatComposer.vue`）**：
   - 修复 1:1 聊天顶部头像计算逻辑（排除操作者，准确取对方 Agent）；
   - 增加输入栏 `@提及` 成员快捷选择弹窗；
   - 增加群聊/单聊右上角房间成员抽屉入口。
2. **任务页（`MobileTasksPage.vue` / `MobileTaskDetailPanel.vue`）**：
   - 详情页接入 Markdown 渲染（复用 `markdown.ts`）；
   - 列表页增加搜索框、当前团队提示，优化已完成任务默认排序为最新在前。
3. **设置路由与导航（`router.ts` / `MobileSettingsPage.vue`）**：
   - 支持 `#/settings/:section` 子路由，进入子页面自动隐藏底部 TabBar 并支持浏览器/系统返回。

### Phase 3：验证与回归
1. 运行 `frontend` 单元测试与 `vue-tsc --noEmit` 类型检查；
2. 通过浏览器在 `390×844` 视口下逐页截图验收。
