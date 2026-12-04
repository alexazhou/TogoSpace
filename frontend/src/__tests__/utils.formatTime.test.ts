import { describe, expect, it } from 'vitest';
import { formatBackendDateTime, formatRoomListTime, formatTime } from '../utils';

describe('formatTime', () => {
  it('renders the date together with the 24-hour clock', () => {
    expect(formatTime('2026-10-28 02:07:41.123456')).toBe('2026/10/28 02:07:41');
  });

  it('does not zero-pad month and day', () => {
    expect(formatTime('2026-01-05 09:03:00.000000')).toBe('2026/1/5 09:03:00');
  });

  it('stays 24-hour for afternoon timestamps', () => {
    // 跟随 locale 的 toLocaleTimeString 会输出 06:07:41 PM
    expect(formatTime('2026-10-28 18:07:41.000000')).toBe('2026/10/28 18:07:41');
  });

  it('returns an empty string for unparsable input', () => {
    expect(formatTime('')).toBe('');
    expect(formatTime('not-a-date')).toBe('');
  });

  it('matches formatBackendDateTime so the chat and the task timeline agree', () => {
    const raw = '2026-10-28 02:07:41.123456';
    expect(formatTime(raw)).toBe(formatBackendDateTime(raw));
  });
});

describe('formatRoomListTime', () => {
  const now = new Date(2026, 11, 4, 23, 20, 0);

  it('formats same-day timestamps as HH:mm', () => {
    expect(formatRoomListTime('2026-12-04 19:07:00.000000', now)).toBe('19:07');
  });

  it('formats yesterday timestamps with yesterday prefix and HH:mm', () => {
    expect(formatRoomListTime('2026-12-03 11:30:00.000000', now)).toMatch(/(昨天|Yesterday) 11:30/);
  });

  it('formats earlier same-year dates as M/D', () => {
    expect(formatRoomListTime('2026-10-08 09:15:00.000000', now)).toBe('10/8');
  });

  it('formats previous-year dates as YYYY/M/D', () => {
    expect(formatRoomListTime('2025-11-30 09:15:00.000000', now)).toBe('2025/11/30');
  });
});
