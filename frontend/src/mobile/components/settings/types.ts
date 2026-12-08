/**
 * 设置页共享类型（#512）。
 *
 * 图标名/色调原本在 `SettingsIcon.vue` 里内联声明、`SettingsRow.vue` 再抄一遍联合类型 ——
 * 每加一个分区图标就要改两处、漏一处就是类型错但运行期才炸。抽到这里单一来源。
 */

/** 图标语义名 → 决定画哪个字形（见 `SettingsIcon.vue`）。 */
export type SettingsIconName =
  | 'appearance'
  | 'language'
  | 'team'
  | 'system'
  | 'version'
  | 'account'
  | 'server'
  // #512：对齐 PC 设置分区新增的字形
  | 'models'
  | 'thirdParty'
  | 'mcp'
  | 'roles'
  | 'skills'
  | 'resources'
  | 'token'
  | 'maintenance'
  | 'advanced';

/** 图标色相 → 决定底色与描边颜色（见 `SettingsIcon.vue` 的 `TONES`）。 */
export type SettingsIconTone = 'blue' | 'green' | 'amber' | 'violet' | 'gray';
