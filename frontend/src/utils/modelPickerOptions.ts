import type { AvailableModelOption, ModelSlotOption } from '../types';
import { MODEL_SLOT_LABELS } from '../types';

/**
 * 「模型」下拉的一个选项。
 *
 * `group` 用来在菜单里分组（跟随系统 / 系统槽位 / 各供应商），槽位与具体模型因此不会混成一列。
 * `group` 省略时按平铺项渲染（`CustomSelect` 的向后兼容路径）。
 */
export type ModelPickerOption = {
  value: string;
  label: string;
  group?: string;
  /** 当前值已不可用（供应商/模型被删除或禁用），仅用于展示提示。 */
  unavailable?: boolean;
};

export type ModelPickerTranslate = (key: string, params?: Record<string, string>) => string;

/**
 * 组装模型下拉选项。
 *
 * 取值格式与后端 `llmService.resolve_model` 一致：
 * - `''`（空串）= 跟随系统默认；
 * - `<slot>@system` = 系统槽位（primary / lite / advanced / vision）；
 * - `<model>@<provider>` = 供应商的具体模型。
 *
 * 回显（#482 最容易漏的一条）：`currentValue` 不在可选项里时**不能静默变成空**——原样补一条
 * 带「已不可用」的选项，让用户看见当前真实配置。
 */
export function buildModelPickerOptions(args: {
  slots: ModelSlotOption[];
  availableModels: AvailableModelOption[];
  currentValue: string;
  t: ModelPickerTranslate;
}): ModelPickerOption[] {
  const { slots, availableModels, currentValue, t } = args;
  const options: ModelPickerOption[] = [
    { value: '', label: t('common.auto'), group: t('agent.modelGroupAuto') },
  ];

  for (const slot of slots) {
    options.push({
      value: `${slot.key}@system`,
      label: MODEL_SLOT_LABELS[slot.key] ?? slot.key,
      group: t('agent.modelGroupSlots'),
    });
  }

  const seen = new Set(options.map((option) => option.value));
  const grouped = new Map<string, ModelPickerOption[]>();

  for (const item of availableModels ?? []) {
    const provider = (item?.provider ?? '').trim();
    const model = (item?.model ?? '').trim();
    if (!provider || !model) {
      continue;
    }

    const value = `${model}@${provider}`;
    if (seen.has(value)) {
      continue;
    }
    seen.add(value);

    const bucket = grouped.get(provider) ?? [];
    bucket.push({
      value,
      label: model,
      group: t('agent.modelGroupProvider', { provider }),
    });
    grouped.set(provider, bucket);
  }

  for (const bucket of grouped.values()) {
    options.push(...bucket);
  }

  const current = (currentValue ?? '').trim();
  if (current && !seen.has(current)) {
    options.push({
      value: current,
      label: `${current}（${t('agent.modelUnavailable')}）`,
      group: t('agent.modelGroupUnavailable'),
      unavailable: true,
    });
  }

  return options;
}
