import { describe, expect, it } from 'vitest';
import { buildResourcePath, MAX_RESOURCE_SIZE_MB, validateSelectedFiles } from '../resourceUploadRules';

describe('validateSelectedFiles', () => {
  it('accepts normal files', () => {
    expect(validateSelectedFiles([{ name: 'a.txt', size: 10 }])).toEqual([]);
  });

  it('rejects empty files', () => {
    expect(validateSelectedFiles([{ name: 'empty.txt', size: 0 }])).toEqual([
      { fileName: 'empty.txt', code: 'empty', detail: 'empty.txt' },
    ]);
  });

  it('rejects files above the default 50 MB limit and reports the actual size', () => {
    const tooBig = (MAX_RESOURCE_SIZE_MB + 1) * 1024 * 1024;
    expect(validateSelectedFiles([{ name: 'big.bin', size: tooBig }])).toEqual([
      { fileName: 'big.bin', code: 'too-large', detail: `${MAX_RESOURCE_SIZE_MB + 1}.0 MB` },
    ]);
  });

  it('treats exactly the limit as acceptable (boundary is inclusive)', () => {
    const exactly = MAX_RESOURCE_SIZE_MB * 1024 * 1024;
    expect(validateSelectedFiles([{ name: 'edge.bin', size: exactly }])).toEqual([]);
  });

  it('reports every offending file, in order', () => {
    const issues = validateSelectedFiles([
      { name: 'ok.txt', size: 1 },
      { name: 'zero.txt', size: 0 },
      { name: 'huge.bin', size: (MAX_RESOURCE_SIZE_MB + 2) * 1024 * 1024 },
    ]);
    expect(issues.map((issue) => issue.code)).toEqual(['empty', 'too-large']);
  });
});

describe('buildResourcePath', () => {
  it('returns empty when the user left it blank (backend fills the file name)', () => {
    expect(buildResourcePath('', 'a.txt', false)).toBe('');
    expect(buildResourcePath('   ', 'a.txt', false)).toBe('');
  });

  it('treats a trailing slash as a directory prefix', () => {
    expect(buildResourcePath('/reports/q4/', 'sales.csv', false)).toBe('/reports/q4/sales.csv');
  });

  it('treats a non-slash single-file path as the full path', () => {
    expect(buildResourcePath('/reports/q4/sales.csv', 'sales.csv', false)).toBe('/reports/q4/sales.csv');
    expect(buildResourcePath('/reports/q4/custom', 'sales.csv', false)).toBe('/reports/q4/custom');
  });

  it('always treats the input as a prefix when uploading multiple files', () => {
    expect(buildResourcePath('/reports/q4', 'a.csv', true)).toBe('/reports/q4/a.csv');
    expect(buildResourcePath('/reports/q4/', 'b.csv', true)).toBe('/reports/q4/b.csv');
  });

  it('trims surrounding whitespace', () => {
    expect(buildResourcePath('  /docs/  ', 'a.md', false)).toBe('/docs/a.md');
  });
});
