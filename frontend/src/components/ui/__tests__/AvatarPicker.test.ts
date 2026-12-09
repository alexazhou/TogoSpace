import { beforeEach, describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import AvatarPicker from '../AvatarPicker.vue';
import i18n from '../../../i18n';
import { __resetAgentAvatarOverrides, setAgentAvatarOverride, syncAgentAvatarOverrides } from '../../../avatar';

function mountPicker(props: Record<string, unknown> = {}) {
  return mount(AvatarPicker, {
    props: { modelValue: null, agentName: 'Alice', ...props },
    global: { plugins: [i18n] },
  });
}

describe('AvatarPicker', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
  });

  it('渲染 1..116 全部素材格子', () => {
    const wrapper = mountPicker();
    const items = wrapper.findAll('[data-avatar-index]');
    expect(items).toHaveLength(116);
    expect(items[0].attributes('data-avatar-index')).toBe('1');
    expect(items[115].attributes('data-avatar-index')).toBe('116');
  });

  it('modelValue=null 时显示「未设置」提示，标出哈希默认那张但不算「已选」', async () => {
    const wrapper = mountPicker({ modelValue: null });
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('未设置');
    // 未设置 ≠ 选中任何一张：网格里没有 is-selected
    expect(wrapper.findAll('.avatar-picker__item.is-selected')).toHaveLength(0);
    // 但要把「按名字哈希会是这张」标出来，方便用户对照；Alice 的哈希默认 = 44（黄金值）
    const defaulted = wrapper.findAll('.avatar-picker__item.is-default');
    expect(defaulted).toHaveLength(1);
    expect(defaulted[0].attributes('data-avatar-index')).toBe('44');
    expect(wrapper.find('.avatar-picker__default-btn').classes()).toContain('is-active');
  });

  it('显示当前实际生效的头像图（未设置 = 哈希默认）', () => {
    const wrapper = mountPicker({ modelValue: null });
    expect(wrapper.find('.avatar-picker__current-img').attributes('src')).toBe('/avatars/044.png');
  });

  it('modelValue 是 `builtin:116` 时高亮它，并显示「已选择」文案', () => {
    const wrapper = mountPicker({ modelValue: 'builtin:116' });
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('116');
    const selected = wrapper.findAll('.avatar-picker__item.is-selected');
    expect(selected).toHaveLength(1);
    expect(selected[0].attributes('data-avatar-index')).toBe('116');
    // 已选时不应该再有「默认」虚线标记
    expect(wrapper.findAll('.avatar-picker__item.is-default')).toHaveLength(0);
    expect(wrapper.find('.avatar-picker__default-btn').classes()).not.toContain('is-active');
  });

  it('非规范写法也认（builtin:57 → 高亮 57）', () => {
    const wrapper = mountPicker({ modelValue: 'builtin:57' });
    expect(wrapper.find('.avatar-picker__item.is-selected').attributes('data-avatar-index')).toBe('57');
  });

  it('本版渲染不出来的形态当作「未设置」，回落哈希（不 404）', () => {
    const wrapper = mountPicker({ modelValue: 'user:123' });
    expect(wrapper.find('.avatar-picker__current-text').text()).toContain('未设置');
    expect(wrapper.find('.avatar-picker__current-img').attributes('src')).toBe('/avatars/044.png');
    expect(wrapper.findAll('.avatar-picker__item.is-selected')).toHaveLength(0);
  });

  it('点击某张素材 emit 引用串（`builtin:057`，不是裸编号）', async () => {
    const wrapper = mountPicker({ modelValue: null });
    await wrapper.find('[data-avatar-index="57"]').trigger('click');
    expect(wrapper.emitted('update:modelValue')).toEqual([['builtin:057']]);
  });

  it('点「用默认」emit null（清除设置，不是选第 0 张）', async () => {
    const wrapper = mountPicker({ modelValue: 'builtin:057' });
    await wrapper.find('.avatar-picker__default-btn').trigger('click');
    expect(wrapper.emitted('update:modelValue')).toEqual([[null]]);
  });

  it('disabled 时点击不 emit', async () => {
    const wrapper = mountPicker({ modelValue: null, disabled: true });
    await wrapper.find('[data-avatar-index="57"]').trigger('click');
    await wrapper.find('.avatar-picker__default-btn').trigger('click');
    expect(wrapper.emitted('update:modelValue')).toBeUndefined();
  });

  it('自己不发请求：模块里不 import 任何 api、不弹 toast', async () => {
    // 只做「选」——保存时机由调用方决定。这里用源码静态检查代替运行期断言，
    // 因为「没发请求」是不可观测的否定命题，静态检查更可靠。
    const source = await import('../AvatarPicker.vue?raw').then((mod) => String((mod as { default: string }).default));
    expect(source).not.toMatch(/from '\.\.\/\.\.\/api'/);
    expect(source).not.toMatch(/showGlobal(Success|Error)Toast/);
  });

  it('注册表变化时「默认会是哪张」跟着变（无需重挂载）', async () => {
    const wrapper = mountPicker({ modelValue: null, agentName: 'Alice' });
    expect(wrapper.find('.avatar-picker__current-img').attributes('src')).toBe('/avatars/044.png');

    syncAgentAvatarOverrides([{ name: 'Alice', avatar: 'builtin:003' }]);
    await wrapper.vm.$nextTick();

    // modelValue 仍是 null（未设置），但「默认生效」的那张已经跟着注册表变了
    expect(wrapper.find('.avatar-picker__current-img').attributes('src')).toBe('/avatars/003.png');
    expect(wrapper.find('.avatar-picker__item.is-default').attributes('data-avatar-index')).toBe('3');

    setAgentAvatarOverride({ name: 'Alice' }, null);
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.avatar-picker__current-img').attributes('src')).toBe('/avatars/044.png');
  });
});
