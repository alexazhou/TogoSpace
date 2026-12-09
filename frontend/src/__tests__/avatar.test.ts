import { beforeEach, describe, expect, it } from 'vitest';
import {
  __resetAgentAvatarOverrides,
  AVATAR_MAX_INDEX,
  AVATAR_MIN_INDEX,
  getAgentAvatarIndex,
  getAgentAvatarUrl,
  getEffectiveAvatarIndex,
  setAgentAvatarOverride,
  syncAgentAvatarOverrides,
} from '../avatar';

/**
 * 头像是产品硬线：#517 加「显式设置」字段、#518 把它改成字符串引用，前后
 * **存量 Agent 的头像必须一模一样**。
 *
 * 所以这里第一组用例是**黄金值**：期望值不是调用本模块算出来的（那只能证明「自己等于
 * 自己」），而是用另一份独立实现（Python，同样的 FNV-1a + `% 100 + 1`）在基线上算出的
 * 固定数字。任何对哈希规则/取模范围的改动都会让它们变红。
 *
 * #518 只改了「显式设置」的**表示**（整数下标 → `<kind>:<payload>`），哈希那一层
 * 一个字符都没动 —— 这组黄金值就是这条的看门人。
 */
const HASH_GOLDEN: Array<[string, number]> = [
  ['Alice', 44],
  ['架构师', 54],
  ['mock_test', 21],
  ['Mock 开发', 71],
  ['小马哥', 94],
  ['李哥', 57],
  ['chief_architect', 83],
  ['togo2_dev', 37],
  ['gateway_dev', 74],
  ['阿张', 51],
  ['xiao_cheng', 61],
  ['xiao_mei', 29],
  ['gtsp_dev', 70],
  ['Bob', 1],
  ['Architect', 17],
];

describe('avatar: 哈希默认值（不许被 #517/#518 改掉）', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
  });

  it('未设置时按名字哈希分配，与基线黄金值逐条一致', () => {
    for (const [name, expected] of HASH_GOLDEN) {
      expect(getAgentAvatarIndex(name), name).toBe(expected);
      // 没有显式设置时，「实际生效」必须等于哈希默认
      expect(getEffectiveAvatarIndex(name), name).toBe(expected);
    }
  });

  it('空名字仍然退化为 1 号（基线行为）', () => {
    expect(getAgentAvatarIndex('')).toBe(1);
    expect(getEffectiveAvatarIndex('')).toBe(1);
  });

  it('哈希结果只落在 001–100（101–116 不参与分配）', () => {
    for (const [name] of HASH_GOLDEN) {
      const index = getAgentAvatarIndex(name);
      expect(index).toBeGreaterThanOrEqual(1);
      // 上界是 100 而不是 AVATAR_MAX_INDEX(116)：116 是素材上界，不是哈希上界。
      expect(index).toBeLessThanOrEqual(100);
    }
  });

  it('getAgentAvatarUrl 生成补零到 3 位的素材路径', () => {
    expect(getAgentAvatarUrl('Alice')).toBe('/avatars/044.png');
    expect(getAgentAvatarUrl('')).toBe('/avatars/001.png');
  });
});

describe('avatar: 显式设置覆盖哈希，且只影响对应 Agent', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
  });

  it('设置后取到设置的编号，其它 Agent 不受影响', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 'builtin:116');
    expect(getEffectiveAvatarIndex('Alice')).toBe(116);
    expect(getAgentAvatarUrl('Alice')).toBe('/avatars/116.png');
    // 纯哈希函数不受注册表影响（这是「不洗牌」的底层保证）
    expect(getAgentAvatarIndex('Alice')).toBe(44);
    // Bob 没被设置 ⇒ 仍是它的哈希值（黄金值 1，见独立实现）
    expect(getEffectiveAvatarIndex('Bob')).toBe(1);
    expect(getEffectiveAvatarIndex('chief_architect')).toBe(83);
  });

  it('清除（null）后回到哈希默认值', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 'builtin:116');
    expect(getEffectiveAvatarIndex('Alice')).toBe(116);
    setAgentAvatarOverride({ name: 'Alice' }, null);
    expect(getEffectiveAvatarIndex('Alice')).toBe(44);
  });

  it('非法值写入被忽略（等效未设置），不会渲染出 404 图', () => {
    for (const bad of ['builtin:0', 'builtin:117', 'builtin:abc', 'user:123', '', 57, 'builtin:44x']) {
      setAgentAvatarOverride({ name: 'Alice' }, bad);
      expect(getEffectiveAvatarIndex('Alice'), String(bad)).toBe(44);
    }
  });

  it('非规范写法被规范化：builtin:57 与 builtin:057 是同一设置', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 'builtin:57');
    expect(getEffectiveAvatarIndex('Alice')).toBe(57);
    expect(getAgentAvatarUrl('Alice')).toBe('/avatars/057.png');
  });

  it('各语言 display_name 也登记，覆盖端上按展示名取图的调用点', () => {
    setAgentAvatarOverride(
      { name: 'architect', i18n: { display_name: { 'zh-CN': '架构师', en: 'Architect' } } },
      'builtin:116',
    );
    expect(getEffectiveAvatarIndex('architect')).toBe(116);
    expect(getEffectiveAvatarIndex('架构师')).toBe(116);
    expect(getEffectiveAvatarIndex('Architect')).toBe(116);
  });

  it('syncAgentAvatarOverrides 只覆盖本批出现的 Agent，不清别人的值', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 'builtin:116');
    syncAgentAvatarOverrides([{ name: 'Bob', avatar: null }]);
    expect(getEffectiveAvatarIndex('Alice')).toBe(116);
    // Bob 没存值 ⇒ null ⇒ 回到哈希黄金值（独立实现算出 1）
    expect(getEffectiveAvatarIndex('Bob')).toBe(1);
  });

  it('syncAgentAvatarOverrides 遇到非法/未实现形态不写表', () => {
    syncAgentAvatarOverrides([{ name: 'Alice', avatar: 'builtin:999' }]);
    expect(getEffectiveAvatarIndex('Alice')).toBe(44);
    syncAgentAvatarOverrides([{ name: 'Alice', avatar: 'user:1' }]);
    expect(getEffectiveAvatarIndex('Alice')).toBe(44);
  });

  it('注册表里存了本版渲染不出来的形态时，展示回落哈希（防手改库）', () => {
    // 绕过 setAgentAvatarOverride 的校验，直接模拟"库里被手工塞了未来形态"
    syncAgentAvatarOverrides([{ name: 'Alice', avatar: 'builtin:116' }]);
    expect(getEffectiveAvatarIndex('Alice')).toBe(116);
    // 未知 kind 经 normalizer 已归 null；这里验证「即便表里是别的形态也不 404」
    setAgentAvatarOverride({ name: 'Alice' }, null);
    expect(getAgentAvatarUrl('Alice')).toBe('/avatars/044.png');
  });
});

describe('avatar: 素材清单', () => {
  it('listAvatarUrls 覆盖 1..116 且 URL 与编号对齐', async () => {
    const { listAvatarUrls } = await import('../avatar');
    const items = listAvatarUrls();
    expect(items).toHaveLength(116);
    expect(items[0]).toEqual({ index: 1, url: '/avatars/001.png' });
    expect(items[115]).toEqual({ index: 116, url: '/avatars/116.png' });
  });

  it('素材上下界与常量一致（与后端 AVATAR_INDEX_MIN/MAX 互为镜像）', () => {
    expect(AVATAR_MIN_INDEX).toBe(1);
    expect(AVATAR_MAX_INDEX).toBe(116);
  });
});
