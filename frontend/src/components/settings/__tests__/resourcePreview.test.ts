import { describe, expect, it } from 'vitest';
import { formatBytes, isSourceOnlyKind, resolvePreviewKind, resourceExtension } from '../resourcePreview';

describe('resolvePreviewKind', () => {
  it('never renders SVG as an image, even when the backend returns image/svg+xml', () => {
    expect(resolvePreviewKind('image/svg+xml', '/icons/logo.svg')).toBe('text');
  });

  it('treats .svg as text even when MIME was flattened to text/plain by the backend', () => {
    expect(resolvePreviewKind('text/plain', '/icons/logo.svg')).toBe('text');
  });

  it('treats .svg as text even with a generic octet-stream', () => {
    expect(resolvePreviewKind('application/octet-stream', '/x/logo.SVG')).toBe('text');
  });

  it('dispatches real images to image preview', () => {
    expect(resolvePreviewKind('image/png', '/a/b.png')).toBe('image');
    expect(resolvePreviewKind('image/jpeg', '/a/b.jpg')).toBe('image');
  });

  it('falls back to image by extension when MIME is generic', () => {
    expect(resolvePreviewKind('application/octet-stream', '/a/b.webp')).toBe('image');
  });

  it('dispatches pdf by MIME or extension', () => {
    expect(resolvePreviewKind('application/pdf', '/a/b.pdf')).toBe('pdf');
    expect(resolvePreviewKind('application/octet-stream', '/a/b.pdf')).toBe('pdf');
  });

  it('dispatches text-ish MIME to text', () => {
    expect(resolvePreviewKind('text/markdown', '/a/readme.md')).toBe('text');
    expect(resolvePreviewKind('text/csv', '/a/data.csv')).toBe('text');
    expect(resolvePreviewKind('application/json', '/a/config')).toBe('text');
    expect(resolvePreviewKind('application/ld+json', '/a/x')).toBe('text');
  });

  it('keeps HTML/JS as source text (no rendering path exists)', () => {
    expect(resolvePreviewKind('text/html', '/a/page.html')).toBe('text');
    expect(resolvePreviewKind('application/javascript', '/a/app.js')).toBe('text');
  });

  it('sends unknown binaries to download', () => {
    expect(resolvePreviewKind('application/zip', '/a/bundle.zip')).toBe('download');
    expect(resolvePreviewKind('application/vnd.ms-excel', '/a/t.xlsx')).toBe('download');
    expect(resolvePreviewKind('', '')).toBe('download');
  });

  it('tolerates charset parameters and casing', () => {
    expect(resolvePreviewKind('IMAGE/PNG; charset=binary', '/a/b.png')).toBe('image');
  });
});

describe('isSourceOnlyKind', () => {
  it('flags svg / html / js as source-only', () => {
    expect(isSourceOnlyKind('image/svg+xml', '/a.svg')).toBe(true);
    expect(isSourceOnlyKind('text/plain', '/a.html')).toBe(true);
    expect(isSourceOnlyKind('application/javascript', '/a.js')).toBe(true);
  });

  it('does not flag ordinary text or images', () => {
    expect(isSourceOnlyKind('text/plain', '/a.txt')).toBe(false);
    expect(isSourceOnlyKind('image/png', '/a.png')).toBe(false);
  });
});

describe('resourceExtension', () => {
  it('reads the last segment extension', () => {
    expect(resourceExtension('/reports/q4/sales.CSV')).toBe('csv');
  });

  it('returns empty for dotfiles, missing dots and trailing dots', () => {
    expect(resourceExtension('/a/.hidden')).toBe('');
    expect(resourceExtension('/a/noext')).toBe('');
    expect(resourceExtension('/a/trailing.')).toBe('');
    expect(resourceExtension('')).toBe('');
  });
});

describe('formatBytes', () => {
  it('formats bytes / KB / MB', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1024)).toBe('1.0 KB');
    expect(formatBytes(1024 * 1024 * 1.5)).toBe('1.5 MB');
  });

  it('returns placeholder for invalid input', () => {
    expect(formatBytes(-1)).toBe('-');
    expect(formatBytes(Number.NaN)).toBe('-');
  });
});
