import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  clearGlobalRequestError,
  globalRequestErrors,
  showTokenDialog,
} from '../../appUiState';
import { clearToken, setToken } from '../../authStore';
import {
  deleteResource,
  fetchResourceContent,
  listResources,
  parseResourceList,
  uploadResource,
} from '../resources';
import { parseContentDispositionFileName, requestFormData, requestJson } from '../client';

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('resources api', () => {
  beforeEach(() => {
    clearGlobalRequestError();
    clearToken();
    showTokenDialog.value = false;
    vi.restoreAllMocks();
  });

  describe('parseResourceList', () => {
    const row = {
      id: 7,
      team_id: 1,
      creator_id: -1,
      resource_path: '/reports/q4/sales.csv',
      mime_type: 'text/csv',
      size_bytes: 12,
      sha256: 'abc',
      description: '',
      created_at: '2026-12-02 02:00:00',
      updated_at: '2026-12-02 02:00:00',
    };

    it('accepts a bare array (no total, full page ⇒ hasMore)', () => {
      const result = parseResourceList([row], 1, 0);
      expect(result.items).toHaveLength(1);
      expect(result.total).toBeNull();
      expect(result.hasMore).toBe(true);
    });

    it('accepts a bare array shorter than the page (no total ⇒ no more)', () => {
      const result = parseResourceList([row], 50, 0);
      expect(result.hasMore).toBe(false);
    });

    it('reads { resources, total } and derives hasMore from total', () => {
      const result = parseResourceList({ resources: [row], total: 3 }, 1, 1);
      expect(result.total).toBe(3);
      expect(result.hasMore).toBe(true);
    });

    it('prefers pagination.has_more over the page heuristic', () => {
      const result = parseResourceList({ resources: [row], pagination: { has_more: false } }, 1, 0);
      expect(result.hasMore).toBe(false);
    });

    it('drops entries without numeric id / resource_path instead of inventing rows', () => {
      const result = parseResourceList([row, { id: 'x' }, { resource_path: '/a' }, null], 50, 0);
      expect(result.items).toHaveLength(1);
    });

    it('returns empty result for unexpected payloads', () => {
      expect(parseResourceList(null, 50, 0)).toMatchObject({ items: [], total: null, hasMore: false });
      expect(parseResourceList('oops', 50, 0)).toMatchObject({ items: [], hasMore: false });
    });
  });

  it('listResources sends contract query names and offset', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ resources: [], total: 0 }));
    vi.stubGlobal('fetch', fetchMock);

    await listResources(9, {
      prefix: '/reports',
      mimeType: 'image/',
      creatorId: -1,
      keyword: 'sales',
      limit: 20,
      offset: 40,
    });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const parsed = new URL(url, 'http://localhost');
    expect(parsed.pathname).toBe('/teams/9/resources/list.json');
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      prefix: '/reports',
      mime_type: 'image/',
      creator_id: '-1',
      keyword: 'sales',
      limit: '20',
      offset: '40',
    });
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok');
  });

  it('listResources omits empty filters', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ resources: [] }));
    vi.stubGlobal('fetch', fetchMock);

    await listResources(1, { prefix: '   ', keyword: '' });

    const [url] = fetchMock.mock.calls[0] as [string];
    const parsed = new URL(url, 'http://localhost');
    expect(parsed.searchParams.has('prefix')).toBe(false);
    expect(parsed.searchParams.has('keyword')).toBe(false);
    expect(parsed.searchParams.get('limit')).toBe('50');
    expect(parsed.searchParams.get('offset')).toBe('0');
  });

  it('uploadResource posts multipart without a hand-written Content-Type', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({
      id: 1,
      team_id: 2,
      creator_id: -1,
      resource_path: '/a.txt',
      mime_type: 'text/plain',
      size_bytes: 3,
      sha256: 'x',
      description: '',
      created_at: '',
      updated_at: '',
    }));
    vi.stubGlobal('fetch', fetchMock);

    const file = new File(['abc'], 'a.txt', { type: 'text/plain' });
    const created = await uploadResource(2, { file, resourcePath: '/dir/', description: 'note' });

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/teams/2/resources/upload.json');
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);

    const headers = init.headers as Record<string, string>;
    // 关键：multipart 的 boundary 必须由浏览器生成，前端不得手写 Content-Type。
    expect(headers['Content-Type']).toBeUndefined();
    expect(headers.Authorization).toBe('Bearer tok');

    const form = init.body as FormData;
    expect((form.get('file') as File).name).toBe('a.txt');
    expect(form.get('resource_path')).toBe('/dir/');
    expect(form.get('description')).toBe('note');
    expect(created.id).toBe(1);
  });

  it('uploadResource omits blank resource_path / description', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 1 }));
    vi.stubGlobal('fetch', fetchMock);

    await uploadResource(1, { file: new File(['a'], 'a.txt'), resourcePath: '  ', description: '' });

    const form = (fetchMock.mock.calls[0] as [string, RequestInit])[1].body as FormData;
    expect(form.has('resource_path')).toBe(false);
    expect(form.has('description')).toBe(false);
  });

  it('fetchResourceContent returns blob + RFC 5987 file name with auth header', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(new Response(new Blob(['hello'], { type: 'image/png' }), {
      status: 200,
      headers: {
        'content-type': 'image/png',
        'content-disposition': "attachment; filename=\"fallback.png\"; filename*=UTF-8''%E6%8A%A5%E5%91%8A.png",
      },
    }));
    vi.stubGlobal('fetch', fetchMock);

    const result = await fetchResourceContent(3, 42);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/teams/3/resources/42/content');
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer tok');
    expect(result.contentType).toBe('image/png');
    expect(result.fileName).toBe('报告.png');
    expect(await result.blob.text()).toBe('hello');
  });

  it('surfaces 401 token dialog instead of a generic failure', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(new Response(
      JSON.stringify({ error_code: 'auth_invalid', error_desc: 'bad token' }),
      { status: 401, headers: { 'content-type': 'application/json' } },
    ));
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchResourceContent(1, 2)).rejects.toThrow('Auth required');
    expect(showTokenDialog.value).toBe(true);
    // 鉴权错误不应被二次误报成「连不上后端」
    expect(globalRequestErrors.value).toHaveLength(0);
  });

  it('deleteResource posts to delete.json', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await deleteResource(5, 8);

    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/teams/5/resources/8/delete.json');
    expect(init.method).toBe('POST');
  });
});

describe('parseContentDispositionFileName', () => {
  it('prefers filename* (RFC 5987)', () => {
    expect(parseContentDispositionFileName("attachment; filename=\"a.txt\"; filename*=UTF-8''%E4%B8%AD.txt"))
      .toBe('中.txt');
  });

  it('falls back to quoted filename', () => {
    expect(parseContentDispositionFileName('attachment; filename="report.pdf"')).toBe('report.pdf');
  });

  it('falls back to bare filename', () => {
    expect(parseContentDispositionFileName('attachment; filename=report.pdf')).toBe('report.pdf');
  });

  it('returns empty string when absent or unparsable', () => {
    expect(parseContentDispositionFileName(null)).toBe('');
    expect(parseContentDispositionFileName('attachment')).toBe('');
  });
});

describe('buildHeaders（经公开 API 覆盖取头边界）', () => {
  beforeEach(() => {
    clearGlobalRequestError();
    clearToken();
    showTokenDialog.value = false;
    vi.restoreAllMocks();
  });

  it('merges a Headers instance without losing Authorization', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await requestJson('/teams/list.json', { headers: new Headers({ 'X-Trace': 'abc' }) });

    const headers = (fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Record<string, string>;
    expect(headers['X-Trace']).toBe('abc');
    expect(headers.Authorization).toBe('Bearer tok');
    expect(headers['Content-Type']).toBe('application/json');
  });

  it('merges array-of-pairs headers', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await requestJson('/teams/list.json', { headers: [['X-A', '1'], ['X-B', '2']] });

    const headers = (fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Record<string, string>;
    expect(headers).toMatchObject({ 'X-A': '1', 'X-B': '2', Authorization: 'Bearer tok' });
  });

  it('skips Authorization for the auth-exempt path even when a token exists', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await requestJson('/system/status.json');

    const headers = (fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Record<string, string>;
    expect(headers.Authorization).toBeUndefined();
  });

  it('omits Authorization when there is no token', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    await requestJson('/teams/list.json');

    const headers = (fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Record<string, string>;
    expect(headers.Authorization).toBeUndefined();
    expect(headers['Content-Type']).toBe('application/json');
  });

  it('never invents a Content-Type for multipart, but keeps a caller-supplied one', async () => {
    setToken('tok');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    const form = new FormData();
    form.append('file', new File(['a'], 'a.txt'));
    await requestFormData('/teams/1/resources/upload.json', form, { headers: { 'X-Trace': 'abc' } });

    const headers = (fetchMock.mock.calls[0] as [string, RequestInit])[1].headers as Record<string, string>;
    expect(headers['Content-Type']).toBeUndefined();
    expect(headers['X-Trace']).toBe('abc');
    expect(headers.Authorization).toBe('Bearer tok');
  });
});

describe('parseContentDispositionFileName 边界', () => {
  it('returns the raw value when the RFC 5987 payload has invalid percent-encoding', () => {
    expect(parseContentDispositionFileName("attachment; filename*=UTF-8''bad%zz.txt")).toBe('bad%zz.txt');
  });

  it('keeps semicolons inside a quoted filename', () => {
    expect(parseContentDispositionFileName('attachment; filename="a;b.pdf"')).toBe('a;b.pdf');
  });

  it('ignores trailing parameters after the quoted filename', () => {
    expect(parseContentDispositionFileName('attachment; filename="report.pdf"; size=10')).toBe('report.pdf');
  });

  it('splits charset parameters in the extended form', () => {
    expect(parseContentDispositionFileName("attachment; filename*=UTF-8''%E4%B8%AD.txt; size=3")).toBe('中.txt');
  });

  it('returns empty for a value-less filename parameter', () => {
    expect(parseContentDispositionFileName('attachment; filename=')).toBe('');
  });
});
