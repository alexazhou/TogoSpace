import { describe, expect, it } from 'vitest';
import {
  AVATAR_KIND_BUILTIN,
  AVATAR_MAX_INDEX,
  AVATAR_MIN_INDEX,
  AVATAR_REF_MAX_LEN,
  avatarIndexFromRef,
  avatarUrlByIndex,
  buildBuiltinAvatarRef,
  isValidAvatarIndex,
  normalizeAvatarRef,
  parseAvatarRef,
} from '../avatarRef';

/**
 * 头像引用（`<kind>:<payload>`）的编码形态（#518）。
 *
 * 这一层要同时证明两件看起来矛盾的事：
 *   1. **编码空间能容纳未来形态** —— `parseAvatarRef('user:123')` 解得出来；
 *   2. **当前只放行已实现的形态** —— `normalizeAvatarRef('user:123')` 归 null，
 *      因为写进一个前端渲染不出来的形态等于写坏数据。
 */
describe('avatarRef: 编码形态', () => {
  it('解析任意 kind（证明编码空间可扩展）', () => {
    expect(parseAvatarRef('builtin:044')).toEqual({ kind: 'builtin', payload: '044' });
    expect(parseAvatarRef('user:123')).toEqual({ kind: 'user', payload: '123' });
    expect(parseAvatarRef('url:https://example.com/a.png')).toEqual({
      kind: 'url',
      payload: 'https://example.com/a.png',
    });
  });

  it('不匹配编码形态 / 非字符串 / 空 → 解析失败', () => {
    for (const bad of [null, undefined, '', '   ', 'builtin', 'builtin:', ':044', 'Builtin:044', 57, 44.5, {}, []]) {
      expect(parseAvatarRef(bad), String(bad)).toBeNull();
    }
  });

  it('超长串不解析（防御性上限）', () => {
    const long = `builtin:${'0'.repeat(AVATAR_REF_MAX_LEN)}`;
    expect(parseAvatarRef(long)).toBeNull();
  });

  it('kind 未实现 → 归一为「未设置」（null）', () => {
    expect(normalizeAvatarRef('user:123')).toBeNull();
    expect(normalizeAvatarRef('url:https://example.com/a.png')).toBeNull();
  });

  it('kind=builtin 且编号合法 → 规范化成补零 3 位', () => {
    expect(normalizeAvatarRef('builtin:044')).toBe('builtin:044');
    expect(normalizeAvatarRef('builtin:44')).toBe('builtin:044');
    expect(normalizeAvatarRef('builtin:1')).toBe('builtin:001');
    expect(normalizeAvatarRef('builtin:116')).toBe('builtin:116');
  });

  it('编号越界 / 非十进制 → null', () => {
    for (const bad of ['builtin:0', 'builtin:117', 'builtin:-1', 'builtin:1.5', 'builtin:abc', 'builtin:٠٤٤', 'builtin:0000']) {
      expect(normalizeAvatarRef(bad), bad).toBeNull();
    }
  });

  it('null / 空串 / 非字符串 → 未设置', () => {
    for (const bad of [null, undefined, '', '   ', 57, true, {}]) {
      expect(normalizeAvatarRef(bad), String(bad)).toBeNull();
    }
  });

  it('buildBuiltinAvatarRef 与 normalizeAvatarRef 互为逆', () => {
    for (let index = AVATAR_MIN_INDEX; index <= AVATAR_MAX_INDEX; index += 1) {
      const ref = buildBuiltinAvatarRef(index);
      expect(normalizeAvatarRef(ref)).toBe(ref);
      expect(avatarIndexFromRef(ref)).toBe(index);
    }
  });

  it('avatarIndexFromRef：非 builtin / 非法 → null', () => {
    expect(avatarIndexFromRef('user:123')).toBeNull();
    expect(avatarIndexFromRef('builtin:117')).toBeNull();
    expect(avatarIndexFromRef(null)).toBeNull();
  });

  it('isValidAvatarIndex：含边界，非整数/越界为 false', () => {
    expect(isValidAvatarIndex(AVATAR_MIN_INDEX)).toBe(true);
    expect(isValidAvatarIndex(AVATAR_MAX_INDEX)).toBe(true);
    expect(isValidAvatarIndex(AVATAR_MIN_INDEX - 1)).toBe(false);
    expect(isValidAvatarIndex(AVATAR_MAX_INDEX + 1)).toBe(false);
    expect(isValidAvatarIndex(1.5)).toBe(false);
    expect(isValidAvatarIndex(Number.NaN)).toBe(false);
  });

  it('素材 URL 与编号对齐（补零 3 位）', () => {
    expect(avatarUrlByIndex(7)).toBe('/avatars/007.png');
    expect(avatarUrlByIndex(116)).toBe('/avatars/116.png');
  });

  it('kind 常量与字面量一致（避免两处各自改名）', () => {
    expect(AVATAR_KIND_BUILTIN).toBe('builtin');
  });
});
