# 像素风头像色彩系统技术方案

- **日期**：2026-12-05
- **状态**：待实施
- **涉及模块**：`frontend/src/theme/tokens.css`、`frontend/src/avatar.ts`、`frontend/public/avatars/` 及头像消费组件

---

## 1. 背景与现状问题

当前 Web 前端通过 `frontend/src/avatar.ts` 中的 `getAgentAvatarUrl(agentName)` 将 Agent 名称哈希映射到 `frontend/public/avatars/001.png` ~ `077.png`。这些静态 PNG 将背景色直接烘焙在图片中，从色彩科学与 UI 工程角度存在以下问题：

1. **感知明度（OKLCH $L$）跳跃**：部分头像使用高明度浅绿/浅蓝，部分使用低明度深紫，在未选中状态的会话列表中形成不均衡的视觉权重。
2. **背景彩度（OKLCH $C$）过高**：高饱和薄荷绿、亮粉与界面整体的冷灰白 + 钴蓝主色冲突，且在 32–36px 小尺寸下与像素主体争夺焦点。
3. **纯黑描边（`#000000`）**：在浅色高饱和背景上产生强烈的同时对比（Simultaneous Contrast）边缘刺眼感。
4. **背景与主题耦合**：烘焙背景无法随 `:root[data-theme='light']` / `:root:not([data-theme='light'])` 动态切换明度。

---

## 2. 色彩科学设计规范

### 2.1 背景色板：OKLCH 等明度低彩度 Token

使用感知均匀的 **OKLCH** 色彩空间锁定明度 $L$ 与彩度 $C$，确保所有头像在列表中具有一致的视觉权重。

| Token 名称 | 色相语义 | 浅色模式 (`data-theme='light'`) | 深色模式 (`:not([data-theme='light'])`) |
|---|---|---|---|
| `--avatar-bg-0` | 钴蓝灰（呼应主色） | `oklch(0.92 0.032 250)` (`#DCE6F4`) | `oklch(0.25 0.038 250)` (`#253142`) |
| `--avatar-bg-1` | 鼠尾草绿 | `oklch(0.92 0.028 155)` (`#DCEAE1`) | `oklch(0.25 0.034 155)` (`#223329`) |
| `--avatar-bg-2` | 暖沙杏 | `oklch(0.92 0.032 65)` (`#F2E6D9`) | `oklch(0.25 0.036 65)` (`#382D22`) |
| `--avatar-bg-3` | 干枯玫瑰 | `oklch(0.92 0.030 15)` (`#F1DFE1`) | `oklch(0.25 0.036 15)` (`#39262A`) |
| `--avatar-bg-4` | 雾霾紫 | `oklch(0.92 0.030 295)` (`#E7E2F3`) | `oklch(0.25 0.036 295)` (`#2E293D`) |
| `--avatar-bg-5` | 冷雾灰（中性锚点） | `oklch(0.92 0.010 240)` (`#E4E7EC`) | `oklch(0.25 0.015 240)` (`#2A2E35`) |

同时定义微弱边界与像素内描边辅助 Token：
- `--avatar-ring-subtle`：浅色 `rgba(15, 23, 42, 0.06)` / 深色 `rgba(255, 255, 255, 0.08)`，用于头像容器内描边，防止浅色背景与白色面板边界融化。

### 2.2 像素主体美术/生成规范

无论重绘新像素图标还是对存量资产做后处理，前景像素应遵循：

1. **透明背景**：资产本身不包含底色，输出带 Alpha 通道的 PNG 或像素网格 SVG。
2. **深色相墨水描边**：使用深石板蓝 `#232738`（`oklch(0.27 0.03 265)`）替代纯黑 `#000000`，在保持 $> 10:1$ 对比度的同时消除边缘生硬感。
3. **色相偏移（Hue-Shifting）着色**：
   - 亮部：提高 $L$，色相向暖黄/青白偏移；
   - 暗部：降低 $L$，色相向冷蓝/靛紫偏移，避免直接加黑导致的发灰发脏。
4. **全局限色盘**：整套图标共享 16–24 色主色盘（统一肤色、服饰色与阴影色），保证多 Agent 同屏时的风格一致性。

---

## 3. 技术实现方案

核心思路为 **“前景资产透明化 + 背景 Token 动态注入 + 统一头像组件封装”**。

### 3.1 步骤一：在主题层注册背景 Token

修改 `frontend/src/theme/tokens.css`，分别在 `:root[data-theme='light']` 和 `:root:not([data-theme='light'])` 区块中补充上述 6 个 `--avatar-bg-*` 变量及 `--avatar-ring-subtle`。

```css
/* :root[data-theme='light'] */
--avatar-bg-0: #DCE6F4;
--avatar-bg-1: #DCEAE1;
--avatar-bg-2: #F2E6D9;
--avatar-bg-3: #F1DFE1;
--avatar-bg-4: #E7E2F3;
--avatar-bg-5: #E4E7EC;
--avatar-ring-subtle: rgba(15, 23, 42, 0.06);

/* :root:not([data-theme='light']) */
--avatar-bg-0: #253142;
--avatar-bg-1: #223329;
--avatar-bg-2: #382D22;
--avatar-bg-3: #39262A;
--avatar-bg-4: #2E293D;
--avatar-bg-5: #2A2E35;
--avatar-ring-subtle: rgba(255, 255, 255, 0.08);
```

> 说明：使用 Hex 常量而非直接写 `oklch()` 可确保兼容所有旧版内置 WebView（如部分系统的 Tauri WebView 内核），同时视觉上已通过 OKLCH 精确校准。

### 3.2 步骤二：扩展 `frontend/src/avatar.ts`

在保留 `getAgentAvatarIndex` 与 `getAgentAvatarUrl` 的基础上，新增背景色映射函数。建议对 `agentName` 加盐做二次哈希（而非直接对头像序号取模），使 77 个头像与 6 种背景形成正交组合：

```ts
const AVATAR_BG_COUNT = 6;

export function getAgentAvatarBgVar(agentName: string): string {
  if (!agentName) {
    return 'var(--avatar-bg-0)';
  }
  const index = hashString(`bg:${agentName}`) % AVATAR_BG_COUNT;
  return `var(--avatar-bg-${index})`;
}
```

### 3.3 步骤三：抽离统一组件 `AgentAvatar.vue`

当前项目中共有 7 处直接渲染 `<img :src="getAgentAvatarUrl(...)">`：
- `frontend/src/components/console/RoomListSection.vue`
- `frontend/src/components/console/CreateRoomDialog.vue`
- `frontend/src/components/chat/MessageStream.vue`
- `frontend/src/components/chat/ChatMembersDrawer.vue`
- `frontend/src/components/chat/pending/PendingMessageBar.vue`
- `frontend/src/components/agent/AgentListSection.vue`
- `frontend/src/components/agent/AgentCardBase.vue`

建议在 `frontend/src/components/ui/AgentAvatar.vue` 中统一封装：
- **Props**：`name: string`、`alt?: string`、`size?: number | string`、`rounded?: 'full' | 'lg'`、`clickable?: boolean`。
- **容器样式**：绑定 `:style="{ backgroundColor: getAgentAvatarBgVar(name) }"`，并设置 `box-shadow: inset 0 0 0 1px var(--avatar-ring-subtle)`。
- **像素锐利渲染**：在 `<img>` 上强制启用 `image-rendering: pixelated;`（及 Safari 兼容属性 `image-rendering: crisp-edges;`），确保高分屏下像素边缘不模糊。

逐步将上述 7 处 `<img>` 替换为 `<AgentAvatar>`，避免重复样式散落在各业务组件中。

### 3.4 步骤四：存量/新制头像资产处理流水线

在 `scripts/` 下可提供一个一次性 Python 资产处理脚本（基于 `Pillow` + `numpy`，仅用于研发期资产构建，不进入运行时依赖）：

1. **背景透明化（针对存量 PNG）**：
   - 从图像四角像素采样背景基准色；
   - 使用 BFS/连通域泛洪填充（Flood Fill），将与四角色差在容差阈值内的外围背景像素 Alpha 设为 `0`（避免误伤角色内部的同色像素）。
2. **纯黑描边替换**：
   - 扫描不透明像素中 $R, G, B$ 均低于阈值（如 `< 25`）的纯黑描边像素，替换为深石板蓝 `#232738`（保留原 Alpha）。
3. **新图标规范校验**：
   - 若后续引入全新像素风图标，要求直接按透明底 PNG/SVG 提交至 `frontend/public/avatars/`，并可复用该脚本做纯黑描边检查与分辨率校验。

---

## 4. 验证计划

1. **单元测试**：
   - 为 `frontend/src/avatar.ts` 补充 `getAgentAvatarBgVar` 单测，验证空字符串回退与 `[0, 5]` 范围分布均匀性。
   - 运行前端测试套件确认现有 `MessageStream.test.ts`、`PendingMessageBar.test.ts` 等全部通过。
2. **视觉与主题回归**：
   - 在浅色模式（`data-theme='light'`）与深色模式（`data-theme='dark'`）间切换，确认会话列表、消息流、成员抽屉、待发送队列及 Agent 卡片中头像背景自动适配且明度均衡。
   - 在 macOS Retina 屏幕下检查 24px / 32px / 36px 尺寸的 `image-rendering: pixelated` 锐度。
