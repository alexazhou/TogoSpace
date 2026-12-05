import { describe, expect, it } from 'vitest';
import { buildModelPickerOptions } from '../modelPickerOptions';
import type { ModelSlotOption } from '../../types';

const t = (key: string, params?: Record<string, string>): string => {
  const table: Record<string, string> = {
    'common.auto': '自动',
    'agent.modelGroupAuto': '跟随系统',
    'agent.modelGroupSlots': '系统槽位',
    'agent.modelGroupProvider': '供应商 · {provider}',
    'agent.modelGroupUnavailable': '当前配置（已不可用）',
    'agent.modelUnavailable': '已不可用',
  };
  const template = table[key] ?? key;
  return template.replace(/\{(\w+)\}/g, (_, name: string) => params?.[name] ?? `{${name}}`);
};

const slots: ModelSlotOption[] = [
  { key: 'primary', value: 'gpt-4o@openai' },
  { key: 'lite', value: '' },
  { key: 'advanced', value: '' },
  { key: 'vision', value: '' },
];

const availableModels = [
  { provider: 'openai', model: 'gpt-4o' },
  { provider: 'openai', model: 'gpt-4o-mini' },
  { provider: 'deepseek', model: 'deepseek-chat' },
];

function build(currentValue = '') {
  return buildModelPickerOptions({ slots, availableModels, currentValue, t });
}

describe('#482 模型下拉选项：槽位与具体模型并存', () => {
  it('「自动」与 4 个槽位都在，且槽位自成一组', () => {
    const options = build();

    expect(options[0]).toMatchObject({ value: '', label: '自动', group: '跟随系统' });
    const slotOptions = options.filter((option) => option.group === '系统槽位');
    expect(slotOptions.map((option) => option.value)).toEqual([
      'primary@system',
      'lite@system',
      'advanced@system',
      'vision@system',
    ]);
    expect(slotOptions.map((option) => option.label)).toEqual([
      '主模型',
      '轻量模型',
      '高级模型',
      '视觉模型',
    ]);
  });

  it('供应商的具体模型按供应商分组，取值是 `模型@供应商`', () => {
    const options = build();
    const concrete = options.filter((option) => option.group?.startsWith('供应商 · '));

    expect(concrete.map((option) => option.value)).toEqual([
      'gpt-4o@openai',
      'gpt-4o-mini@openai',
      'deepseek-chat@deepseek',
    ]);
    expect(concrete[0].group).toBe('供应商 · openai');
    expect(concrete[0].label).toBe('gpt-4o');
    expect(concrete[2].group).toBe('供应商 · deepseek');
  });

  it('槽位与具体模型分组不同（视觉上能分辨），且不会重复', () => {
    const groups = new Set(build().map((option) => option.group));
    expect(groups.has('跟随系统')).toBe(true);
    expect(groups.has('系统槽位')).toBe(true);
    expect(groups.has('供应商 · openai')).toBe(true);

    const values = build().map((option) => option.value);
    expect(new Set(values).size).toBe(values.length);
  });

  it('供应商清单里有与槽位同名的取值时不重复插入', () => {
    const options = buildModelPickerOptions({
      slots,
      availableModels: [...availableModels, { provider: 'system', model: 'primary' }],
      currentValue: '',
      t,
    });

    expect(options.filter((option) => option.value === 'primary@system')).toHaveLength(1);
  });
});

describe('#482 回显：三种取值都要显示正确', () => {
  it('空串（自动）不多插额外项', () => {
    const options = build('');
    expect(options.filter((option) => option.unavailable)).toHaveLength(0);
  });

  it('`primary@system` 回显为「主模型」', () => {
    const options = build('primary@system');
    const selected = options.find((option) => option.value === 'primary@system');

    expect(selected?.label).toBe('主模型');
    expect(options.filter((option) => option.unavailable)).toHaveLength(0);
  });

  it('`gpt-4o@openai` 回显为对应模型（带供应商分组），不会被当成「自动」', () => {
    const options = build('gpt-4o@openai');
    const selected = options.find((option) => option.value === 'gpt-4o@openai');

    expect(selected?.label).toBe('gpt-4o');
    expect(selected?.group).toBe('供应商 · openai');
    expect(selected?.unavailable).toBeUndefined();
  });

  it('失效值原样保留并标「已不可用」，不静默变空', () => {
    const options = build('gpt-5@removed-provider');
    const fallback = options[options.length - 1];

    expect(fallback.value).toBe('gpt-5@removed-provider');
    expect(fallback.label).toBe('gpt-5@removed-provider（已不可用）');
    expect(fallback.group).toBe('当前配置（已不可用）');
    expect(fallback.unavailable).toBe(true);
  });
});
