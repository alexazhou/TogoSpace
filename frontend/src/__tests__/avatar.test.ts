import { beforeEach, describe, expect, it } from 'vitest';
import {
  AVATAR_MAX_INDEX,
  AVATAR_MIN_INDEX,
  __resetAgentAvatarOverrides,
  avatarUrlByIndex,
  getAgentAvatarIndex,
  getAgentAvatarUrl,
  listAvatarUrls,
  normalizeAvatarIndex,
  setAgentAvatarOverride,
  syncAgentAvatarOverrides,
} from '../avatar';

/**
 * 头像是产品硬线：#517 加「显式设置」字段的前后，**存量 Agent 的头像必须一模一样**。
 *
 * 所以这里第一组用例是**黄金值**：期望值不是调用本模块算出来的（那只能证明「自己等于
 * 自己」），而是用另一份独立实现（Python，同样的 FNV-1a + `% 100 + 1`）在基线上算出的
 * 固定数字。任何对哈希规则/取模范围的改动都会让它们变红。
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

describe('avatar: 哈希默认值（不许被 #517 改掉）', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
  });

  it('未设置时按名字哈希分配，与基线黄金值逐条一致', () => {
    for (const [name, expected] of HASH_GOLDEN) {
      expect(getAgentAvatarIndex(name), name).toBe(expected);
    }
  });

  it('空名字仍然退化为 1 号（基线行为）', () => {
    expect(getAgentAvatarIndex('')).toBe(1);
  });

  it('哈希结果只落在 001–100（101–116 不参与分配）', () => {
    for (const [name] of HASH_GOLDEN) {
      const index = getAgentAvatarIndex(name);
      expect(index).toBeGreaterThanOrEqual(1);
      // 上界是 100 而不是 AVATAR_MAX_INDEX(116)：117 是素材上界，不是哈希上界。
      expect(index).toBeLessThanOrEqual(100);
    }
  });

  it('getAgentAvatarUrl 生成补零到 3 位的素材路径', () => {
    expect(getAgentAvatarUrl('Alice')).toBe('/avatars/044.png');
    expect(getAgentAvatarUrl('')).toBe('/avatars/001.png');
  });
});

describe('avatar: normalizeAvatarIndex', () => {
  it('接受合法整数（含上下界）', () => {
    expect(normalizeAvatarIndex(1)).toBe(1);
    expect(normalizeAvatarIndex(AVATAR_MIN_INDEX)).toBe(1);
    expect(normalizeAvatarIndex(AVATAR_MAX_INDEX)).toBe(116);
    expect(normalizeAvatarIndex(57)).toBe(57);
  });

  it('null / undefined / 空串一律视为「未设置」', () => {
    expect(normalizeAvatarIndex(null)).toBeNull();
    expect(normalizeAvatarIndex(undefined)).toBeNull();
    expect(normalizeAvatarIndex('')).toBeNull();
  });

  it('越界与非整数被判非法（null）', () => {
    expect(normalizeAvatarIndex(0)).toBeNull();
    expect(normalizeAvatarIndex(-1)).toBeNull();
    expect(normalizeAvatarIndex(117)).toBeNull();
    expect(normalizeAvatarIndex(1.5)).toBeNull();
    expect(normalizeAvatarIndex('abc')).toBeNull();
    expect(normalizeAvatarIndex(NaN)).toBeNull();
  });

  it('数字字符串按数字处理（后端 JSON 只会给数字，这里兜底）', () => {
    expect(normalizeAvatarIndex('57')).toBe(57);
  });
});

describe('avatar: 显式设置覆盖哈希，且只影响对应 Agent', () => {
  beforeEach(() => {
    __resetAgentAvatarOverrides();
  });

  it('设置后取到设置的编号，其它 Agent 不受影响', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 116);
    expect(getAgentAvatarIndex('Alice')).toBe(116);
    // Bob 没被设置 ⇒ 仍是它的哈希值（黄金值 1，见独立实现）
    expect(getAgentAvatarIndex('Bob')).toBe(1);
    expect(getAgentAvatarIndex('chief_architect')).toBe(83);
    expect(getAgentAvatarIndex('mock_test')).toBe(21);
  });

  it('清除（null）后回到哈希默认值', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 116);
    expect(getAgentAvatarIndex('Alice')).toBe(116);
    setAgentAvatarOverride({ name: 'Alice' }, null);
    expect(getAgentAvatarIndex('Alice')).toBe(44);
  });

  it('非法值写入被忽略（等效未设置），不会渲染出 404 图', () => {
    for (const bad of [0, 117, -3, 2.5, 'x']) {
      setAgentAvatarOverride({ name: 'Alice' }, bad);
      expect(getAgentAvatarIndex('Alice'), String(bad)).toBe(44);
    }
  });

  it('各语言 display_name 也登记，覆盖端上按展示名取图的调用点', () => {
    setAgentAvatarOverride(
      { name: 'architect', i18n: { display_name: { 'zh-CN': '架构师', en: 'Architect' } } },
      116,
    );
    expect(getAgentAvatarIndex('architect')).toBe(116);
    expect(getAgentAvatarIndex('架构师')).toBe(116);
    expect(getAgentAvatarIndex('Architect')).toBe(116);
  });

  it('syncAgentAvatarOverrides 只覆盖本批出现的 Agent，不清别人的值', () => {
    setAgentAvatarOverride({ name: 'Alice' }, 116);
    syncAgentAvatarOverrides([{ name: 'Bob', avatar_index: null }]);
    expect(getAgentAvatarIndex('Alice')).toBe(116);
    // Bob 没存值 ⇒ null ⇒ 回到哈希黄金值（独立实现算出 1）
    expect(getAgentAvatarIndex('Bob')).toBe(1);
  });

  it('syncAgentAvatarOverrides 遇到非法/越界值不写表', () => {
    syncAgentAvatarOverrides([{ name: 'Alice', avatar_index: 999 }]);
    expect(getAgentAvatarIndex('Alice')).toBe(44);
  });
});

describe('avatar: 素材清单', () => {
  it('listAvatarUrls 覆盖 1..116 且 URL 与编号对齐', () => {
    const items = listAvatarUrls();
    expect(items).toHaveLength(116);
    expect(items[0]).toEqual({ index: 1, url: '/avatars/001.png' });
    expect(items[115]).toEqual({ index: 116, url: '/avatars/116.png' });
  });

  it('avatarUrlByIndex 不依赖 normalizeAvatarIndex（调用方负责校验）', () => {
    expect(avatarUrlByIndex(7)).toBe('/avatars/007.png');
  });
});
