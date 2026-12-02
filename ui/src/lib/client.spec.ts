// @vitest-environment node

import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiFetch, apiStream, ApiError, clearAuthStore, formatApiError, setAuthStore } from './client'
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
  expect(fetch).not.toHaveBeenCalled()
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
