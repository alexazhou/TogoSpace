import { describe, expect, it } from 'vitest';
import { cleanRoomPreview, splitRoomPreview } from '../utils/roomPreview';

/**
 * #492 标准 2「摘要 Markdown 清洗」的判据。
 * 只测纯函数（不挂组件）：清洗规则在这里，组件只负责显示。
 */
const fallback = { empty: '暂无消息', symbolOnly: '无文字内容' };

describe('mobile 列表摘要清洗', () => {
  it('拆出发送人：`Alex: 内容` → sender=Alex / body=内容', () => {
    expect(splitRoomPreview('Alex: hello')).toEqual({ sender: 'Alex', body: 'hello' });
  });

  it('没有分隔符时整串当正文，不把整句误当发送人', () => {
    expect(splitRoomPreview('hello world')).toEqual({ sender: '', body: 'hello world' });
  });

  it('清洗掉 **加粗** 与反引号原文符号（标准 2 的核心）', () => {
    const text = cleanRoomPreview('Alex: **已修复** `build` 脚本', fallback);
    expect(text).toBe('Alex: 已修复 build 脚本');
    expect(text).not.toContain('**');
    expect(text).not.toContain('`');
  });

  it('清洗列表符、标题符、链接语法，但保留可读文字', () => {
    expect(cleanRoomPreview('Alex: - 第一项 - 第二项', fallback)).toBe('Alex: 第一项 - 第二项');
    expect(cleanRoomPreview('Alex: ## 标题', fallback)).toBe('Alex: 标题');
    expect(cleanRoomPreview('Alex: 见 [文档](https://x.y)', fallback)).toBe('Alex: 见 文档');
  });

  it('清洗后为空（只有符号）时给兜底文案，不出现空行', () => {
    expect(cleanRoomPreview('Alex: **', fallback)).toBe('Alex: 无文字内容');
    expect(cleanRoomPreview('Alex: ![](/a.png)', fallback)).toBe('Alex: 无文字内容');
  });

  it('preview 本身为空 → 用「暂无消息」而不是「无文字内容」', () => {
    expect(cleanRoomPreview('', fallback)).toBe('暂无消息');
    expect(cleanRoomPreview(null, fallback)).toBe('暂无消息');
    expect(cleanRoomPreview(undefined, fallback)).toBe('暂无消息');
  });

  it('不成对的 ** 也清掉（markdown 不会处理它，会原样漏出来）', () => {
    expect(cleanRoomPreview('Alex: 前缀 ** 后缀', fallback)).toBe('Alex: 前缀 后缀');
    expect(cleanRoomPreview('Alex: ~~删掉~~ 与 ``code``', fallback)).toBe('Alex: 删掉 与 code');
  });

  it('单个 * 和单个 _ 不动（2*3、foo_bar 是正文不是标记）', () => {
    expect(cleanRoomPreview('Alex: 2*3=6', fallback)).toBe('Alex: 2*3=6');
    expect(cleanRoomPreview('Alex: foo_bar', fallback)).toBe('Alex: foo_bar');
  });

  it('keepSender=false 时去掉「发送者: 」前缀（私聊行用，头像已表明是谁）', () => {
    expect(cleanRoomPreview('小马哥: 方案 A 收到', fallback, { keepSender: false })).toBe('方案 A 收到');
    expect(cleanRoomPreview('小马哥: 方案 A 收到', fallback, { keepSender: true })).toBe('小马哥: 方案 A 收到');
    // 默认保留（群聊行不传该选项）
    expect(cleanRoomPreview('小马哥: 方案 A 收到', fallback)).toBe('小马哥: 方案 A 收到');
  });

  it('多行正文压成一行（列表行是单行布局）', () => {
    expect(cleanRoomPreview('Alex: 第一行\n第二行', fallback)).toBe('Alex: 第一行 第二行');
  });
});
