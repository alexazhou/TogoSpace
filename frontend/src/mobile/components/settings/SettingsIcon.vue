<script setup lang="ts">
/**
 * 设置页行图标（#507）。
 *
 * 参考设计图里每一行左侧都是「彩色圆角方块 + 白色线性图标」，颜色按语义分组
 * （外观=蓝、语言=绿、系统=琥珀…）。这里只做这一件事，不引入图标库：
 * 图形用内联 SVG（`currentColor` 描边），底色用 `color-mix` 从同一个色相推出来，
 * 因此浅色/深色主题共用一套代码，不需要第二份配色表。
 *
 * 为什么不用 emoji：跨平台字形不一致（Windows/Android 上会变成系统 emoji 风格），
 * 而设计稿要求的是统一的线性图标观感。
 */
import { computed } from 'vue';
import type { SettingsIconName, SettingsIconTone } from './types';

const props = withDefaults(defineProps<{
  /** 图标语义名，决定画哪个字形。 */
  name: SettingsIconName;
  /** 色相语义，决定底色与描边颜色。 */
  tone?: SettingsIconTone;
  /** 视觉尺寸（px），默认与参考图的行高比例一致。 */
  size?: number;
}>(), {
  tone: 'blue',
  size: 30,
});

const TONES: Record<string, string> = {
  blue: '#4a9eff',
  green: '#4ec6b0',
  amber: '#e5a13a',
  violet: '#a78bfa',
  gray: '#8ba0b7',
};

// 每个色调一个色相变量：底色取 22% 透明度，深色主题下也够对比，不用另写一套。
const style = computed(() => {
  const hue = TONES[props.tone] ?? TONES.blue;
  return {
    '--sicon-hue': hue,
    width: `${props.size}px`,
    height: `${props.size}px`,
    borderRadius: `${Math.round(props.size * 0.32)}px`,
  };
});
</script>

<template>
  <span class="mx-sicon" :style="style" aria-hidden="true">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
      <!-- 外观 / 主题：半明半暗的圆（与参考图的圆点水滴观感接近，但不复制其具体图形） -->
      <g v-if="name === 'appearance'">
        <circle cx="12" cy="12" r="8" />
        <path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor" stroke="none" opacity="0.55" />
      </g>
      <!-- 语言：地球经纬 -->
      <g v-else-if="name === 'language'">
        <circle cx="12" cy="12" r="8" />
        <path d="M4 12h16M12 4c2.2 2.4 2.2 13.6 0 16M12 4c-2.2 2.4-2.2 13.6 0 16" />
      </g>
      <!-- 团队：三人 -->
      <g v-else-if="name === 'team'">
        <circle cx="9" cy="9" r="3.2" />
        <path d="M3.5 19c.6-3 2.8-4.6 5.5-4.6S13.9 16 14.5 19" />
        <path d="M16 6.2a3 3 0 0 1 0 5.6M17.5 14.8c1.8.5 2.8 2 3.2 4.2" />
      </g>
      <!-- 系统：齿轮 -->
      <g v-else-if="name === 'system'">
        <circle cx="12" cy="12" r="3.1" />
        <path d="M12 3.6v2.2M12 18.2v2.2M4.6 12h2.2M17.2 12h2.2M6.7 6.7l1.6 1.6M15.7 15.7l1.6 1.6M17.3 6.7l-1.6 1.6M8.3 15.7l-1.6 1.6" />
      </g>
      <!-- 版本：标签 -->
      <g v-else-if="name === 'version'">
        <path d="M4.5 9.5V5.5h4l11 11-4 4z" />
        <circle cx="8" cy="8" r="1.1" fill="currentColor" stroke="none" />
      </g>
      <!-- 账号：人像 -->
      <g v-else-if="name === 'account'">
        <circle cx="12" cy="8.5" r="3.4" />
        <path d="M5 19.5c.8-3.4 3.6-5.2 7-5.2s6.2 1.8 7 5.2" />
      </g>
      <!-- 模型服务：芯片（对外接脚 + 内方块） -->
      <g v-else-if="name === 'models'">
        <rect x="7" y="7" width="10" height="10" rx="2.2" />
        <path d="M10.2 4v3M13.8 4v3M10.2 17v3M13.8 17v3M4 10.2h3M4 13.8h3M17 10.2h3M17 13.8h3" />
      </g>
      <!-- 第三方服务：拼图块 -->
      <g v-else-if="name === 'thirdParty'">
        <path d="M5 9.5h3.2V7.2a2.3 2.3 0 1 1 4.6 0v2.3h3.2a1 1 0 0 1 1 1v3.1h2.3a2.3 2.3 0 1 1 0 4.6h-2.3v3.1a1 1 0 0 1-1 1H5.5a1.2 1.2 0 0 1-1.2-1.2V10.5A1 1 0 0 1 5 9.5z" />
      </g>
      <!-- MCP：节点连接（中心节点 + 两条支线） -->
      <g v-else-if="name === 'mcp'">
        <circle cx="8" cy="8" r="2.4" />
        <circle cx="16" cy="8" r="2.4" />
        <circle cx="12" cy="16.5" r="2.4" />
        <path d="M10.2 9.4 11.2 14.4M13.8 9.4 12.8 14.4" />
      </g>
      <!-- 角色：徽章（盾 + 星） -->
      <g v-else-if="name === 'roles'">
        <path d="M12 4.2 19 6.6v5.2c0 4-2.9 7-7 8.2-4.1-1.2-7-4.2-7-8.2V6.6z" />
        <path d="m12 9.4 1.1 2.2 2.4.35-1.75 1.7.42 2.4L12 14.95l-2.17 1.12.42-2.4L8.5 11.95l2.4-.35z" />
      </g>
      <!-- 技能：闪电 -->
      <g v-else-if="name === 'skills'">
        <path d="M13.5 3.5 6.8 13h4.2l-.9 7.5 6.9-9.6h-4.4z" />
      </g>
      <!-- 资源：文件夹 -->
      <g v-else-if="name === 'resources'">
        <path d="M4 7.2A1.8 1.8 0 0 1 5.8 5.4h3.4l1.8 2.2h7.2A1.8 1.8 0 0 1 20 9.4v8.4a1.8 1.8 0 0 1-1.8 1.8H5.8A1.8 1.8 0 0 1 4 17.8z" />
      </g>
      <!-- Token 用量：柱状图 -->
      <g v-else-if="name === 'token'">
        <path d="M4.5 19.5h15" />
        <path d="M7.5 19.5v-5.2M12 19.5V8.6M16.5 19.5v-8" />
      </g>
      <!-- 数据维护：扳手 -->
      <g v-else-if="name === 'maintenance'">
        <path d="M14.8 4.6a4.6 4.6 0 0 0-5.9 5.9L4.4 15a2 2 0 0 0 2.8 2.8l4.5-4.5a4.6 4.6 0 0 0 5.9-5.9l-2.6 2.6-2.2-.6-.6-2.2z" />
      </g>
      <!-- 高级：滑杆 -->
      <g v-else-if="name === 'advanced'">
        <path d="M5 9h9M18 9h1M5 15h4M13 15h6" />
        <circle cx="16" cy="9" r="2" />
        <circle cx="11" cy="15" r="2" />
      </g>
      <!-- 服务端 / 主机：机架 -->
      <g v-else>
        <rect x="4" y="5" width="16" height="6" rx="2" />
        <rect x="4" y="13" width="16" height="6" rx="2" />
        <path d="M8 8h.01M8 16h.01" />
      </g>
    </svg>
  </span>
</template>

<style scoped>
.mx-sicon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  background: color-mix(in srgb, var(--sicon-hue) 22%, transparent);
  color: var(--sicon-hue);
}

.mx-sicon svg {
  width: 62%;
  height: 62%;
}
</style>
