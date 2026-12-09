// @vitest-environment node

import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiBlob, apiFetch, apiStream, ApiError, clearAuthStore, formatApiError, setAuthStore } from './client'
import { callOperation } from './operations'

afterEach(() => { clearAuthStore(); vi.unstubAllGlobals() })

it.each([409, 412, 422])('retains canonical data errors and request ID through callOperation: %s', async (status) => {
  const body = {
    detail: status === 422 ? 'invalid request' : 'stale precondition',
    code: status === 422 ? -32602 : -32008,
    retryable: false,
    data: status === 412 ? { expected_etag: '1:1', current_etag: '1:2' } : null,
    retry_after: null,
    hint: null,
  }
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json', 'x-request-id': 'h1-proof:1' },
  }))
  vi.stubGlobal('fetch', fetch)
  setAuthStore({ token: null, csrfToken: 'csrf', mode: 'server', clientMode: 'desktop-catalogue' })
  const error = await callOperation('tracker.get', { project_id: 1 }).catch((value: unknown) => value)
  expect(error).toBeInstanceOf(ApiError)
  expect(error).toMatchObject({
    status, body, detail: body.detail, code: body.code, retryable: false,
    data: body.data, retryAfter: null, hint: null, requestId: 'h1-proof:1',
  })
  expect(fetch).toHaveBeenCalledTimes(1)
})

it.each(['http://127.0.0.1:9999/api/v1/projects', '//other.test/private', 'https://example.test/private'])('refuses credentials to another origin: %s', async (target) => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  setAuthStore({ token: 'local-token', csrfToken: 'csrf', mode: 'server' })
  await expect(apiFetch(target)).rejects.toThrow('selected app origin')
  await expect(apiStream(target)).rejects.toThrow('selected app origin')
  await expect(apiBlob(target)).rejects.toThrow('selected app origin')
  expect(fetch).not.toHaveBeenCalled()
})

describe('apiBlob', () => {
  it('sends X-CSRF-Token in desktop-catalogue mode with same-origin and redirect error', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(new Uint8Array([1, 2, 3]), {
      status: 200,
      headers: { 'content-type': 'image/png' },
    }))
    vi.stubGlobal('fetch', fetch)
    setAuthStore({ token: null, csrfToken: 'csrf-desktop', mode: 'server', clientMode: 'desktop-catalogue' })

    const blob = await apiBlob('/api/v1/projects/1/files/artifact/42')
    expect(blob).toBeInstanceOf(Blob)
    expect(blob.type).toBe('image/png')
    expect(new Uint8Array(await blob.arrayBuffer())).toEqual(new Uint8Array([1, 2, 3]))
    expect(fetch).toHaveBeenCalledTimes(1)
    const [url, init] = fetch.mock.calls[0]!
    expect(url).toBe('/api/v1/projects/1/files/artifact/42')
    expect(init.method).toBe('GET')
    expect(init.credentials).toBe('same-origin')
    expect(init.redirect).toBe('error')
    expect(init.headers.get('Accept')).toBe('*/*')
    expect(init.headers.get('X-CSRF-Token')).toBe('csrf-desktop')
    expect(init.headers.get('Authorization')).toBeNull()
  })

  it('uses same-origin cookie without X-CSRF-Token in server browser mode', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(new Uint8Array([4, 5]), {
      status: 200,
      headers: { 'content-type': 'application/pdf' },
    }))
    vi.stubGlobal('fetch', fetch)
    setAuthStore({ token: null, csrfToken: 'csrf-browser', mode: 'server', clientMode: null })

    const blob = await apiBlob('/api/v1/projects/2/files/artifact/9')
    expect(blob.type).toBe('application/pdf')
    const [, init] = fetch.mock.calls[0]!
    expect(init.credentials).toBe('same-origin')
    expect(init.redirect).toBe('error')
    expect(init.headers.get('Accept')).toBe('*/*')
    expect(init.headers.get('X-CSRF-Token')).toBeNull()
    expect(init.headers.get('Authorization')).toBeNull()
  })

  it('sends bearer console auth in standalone mode without X-CSRF-Token', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(new Uint8Array([6]), {
      status: 200,
      headers: { 'content-type': 'image/webp' },
    }))
    vi.stubGlobal('fetch', fetch)
    setAuthStore({ token: 'ui_console_secret', csrfToken: null, mode: 'standalone', clientMode: null })

    const blob = await apiBlob('/api/v1/projects/3/files/artifact/11')
    expect(blob.type).toBe('image/webp')
    const [, init] = fetch.mock.calls[0]!
    expect(init.headers.get('Authorization')).toBe('Bearer ui_console_secret')
    expect(init.headers.get('X-CSRF-Token')).toBeNull()
    expect(init.headers.get('Accept')).toBe('*/*')
  })

  it('works cleanly in Pinia-free callers without a registered auth store', async () => {
    clearAuthStore()
    const fetch = vi.fn().mockResolvedValue(new Response('hello', {
      status: 200,
      headers: { 'content-type': 'text/plain' },
    }))
    vi.stubGlobal('fetch', fetch)

    const blob = await apiBlob('/api/v1/projects/1/files/artifact/1')
    expect(await blob.text()).toBe('hello')
    const [, init] = fetch.mock.calls[0]!
    expect(init.headers.get('Accept')).toBe('*/*')
    expect(init.headers.get('X-CSRF-Token')).toBeNull()
    expect(init.headers.get('Authorization')).toBeNull()
  })

  it('enforces GET-only requests without body before calling fetch', async () => {
    const fetch = vi.fn()
    vi.stubGlobal('fetch', fetch)
    await expect(
      apiBlob('/api/v1/projects/1/files/artifact/1', { method: 'POST' } as never),
    ).rejects.toThrow('GET')
    await expect(
      apiBlob('/api/v1/projects/1/files/artifact/1', { body: 'payload' } as never),
    ).rejects.toThrow('bodies')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('retries once after 401 GET renewal and stops if renewal or retry fails', async () => {
    let csrf = 'csrf-old'
    const onUnauthorized = vi.fn(async (_err: unknown, renewed?: boolean) => {
      if (renewed) return false
      csrf = 'csrf-new'
      return true
    })
    setAuthStore({
      token: null,
      get csrfToken() { return csrf },
      mode: 'server',
      clientMode: 'desktop-catalogue',
      onUnauthorized,
    })
    const fetch = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: 'authentication_failed' } }), {
        status: 401,
        headers: { 'content-type': 'application/json' },
      }))
      .mockResolvedValueOnce(new Response(new Uint8Array([9, 8]), {
        status: 200,
        headers: { 'content-type': 'image/png' },
      }))
    vi.stubGlobal('fetch', fetch)

    const blob = await apiBlob('/api/v1/projects/1/files/artifact/5')
    expect(new Uint8Array(await blob.arrayBuffer())).toEqual(new Uint8Array([9, 8]))
    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(onUnauthorized).toHaveBeenCalledWith(expect.any(ApiError), false)
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(fetch.mock.calls[0]![1].headers.get('X-CSRF-Token')).toBe('csrf-old')
    expect(fetch.mock.calls[1]![1].headers.get('X-CSRF-Token')).toBe('csrf-new')

    // Second 401 after retry does not loop infinitely.
    fetch.mockReset()
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: 'authentication_failed' } }), {
        status: 401,
        headers: { 'content-type': 'application/json', 'x-request-id': 'req-401' },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: 'authentication_failed' } }), {
        status: 401,
        headers: { 'content-type': 'application/json', 'x-request-id': 'req-401-b' },
      }))
    onUnauthorized.mockClear()
    const err = await apiBlob('/api/v1/projects/1/files/artifact/5').catch((value: unknown) => value)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 401, requestId: 'req-401-b' })
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(onUnauthorized).toHaveBeenCalledTimes(2)
  })

  it('does not retry after 401 when aborted during renewal', async () => {
    const controller = new AbortController()
    const onUnauthorized = vi.fn(async () => {
      controller.abort()
      return true
    })
    setAuthStore({ token: null, csrfToken: 'csrf', mode: 'server', clientMode: 'desktop-catalogue', onUnauthorized })
    const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: 'authentication_failed' } }), {
      status: 401,
      headers: { 'content-type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetch)

    await expect(
      apiBlob('/api/v1/projects/1/files/artifact/5', { signal: controller.signal }),
    ).rejects.toThrow()
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('throws structured ApiError on non-OK responses without renewal for non-401', async () => {
    const onUnauthorized = vi.fn()
    setAuthStore({ token: null, csrfToken: 'csrf', mode: 'server', clientMode: 'desktop-catalogue', onUnauthorized })
    const fetch = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify({ detail: { code: 'artifact_not_found' } }), {
      status: 404,
      headers: { 'content-type': 'application/json', 'x-request-id': 'req-404' },
    }))
    vi.stubGlobal('fetch', fetch)

    const err = await apiBlob('/api/v1/projects/1/files/artifact/99').catch((value: unknown) => value)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({ status: 404, requestId: 'req-404' })
    expect(onUnauthorized).not.toHaveBeenCalled()
  })
})

describe('client error formatting', () => {
  it('uses backend error detail and hint from the standard envelope', () => {
    const err = new ApiError('fallback', 422, {
      detail: 'api_key is required to rotate a credential',
      code: -32602,
      retryable: false,
      hint: 'Paste the secret again before saving.',
    })

    expect(err.detail).toBe('api_key is required to rotate a credential')
    expect(formatApiError(err)).toContain('Paste the secret again before saving.')
  })

  it('unwraps FastAPI HTTPException detail envelopes', () => {
    const err = new ApiError('fallback', 422, {
        detail: {
        detail: 'dataforseo credential missing login',
        code: -32602,
      },
    })

    expect(formatApiError(err)).toBe('dataforseo credential missing login')
  })

  it('summarizes budget failure data for operator toasts', () => {
    const err = new ApiError('fallback', 402, {
      detail: 'openai-images budget would exceed cap',
      code: -32012,
      retryable: false,
      data: {
        monthly_budget_usd: 50,
        current_month_spend: 49.25,
        attempted_cost_usd: 1.5,
      },
    })

    expect(formatApiError(err)).toContain('$49.25 spent + $1.50 attempted of $50.00 cap')
  })

  it('includes a structured next action for a blocked Account edit', () => {
    const err = new ApiError('fallback', 409, {
      detail: 'Telegram settings cannot change while the session is connected',
      data: {
        next_action: 'Disconnect the Account, save settings, then connect it again.',
      },
    })

    expect(formatApiError(err)).toContain(
      'Disconnect the Account, save settings, then connect it again.',
    )
  })
})
