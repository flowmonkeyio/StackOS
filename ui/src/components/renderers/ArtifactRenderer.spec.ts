import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import type { SchemaArtifactOut } from '@/api'
import { ApiError } from '@/lib/client'
import ArtifactRenderer from './ArtifactRenderer.vue'

const clientMocks = vi.hoisted(() => ({ apiBlob: vi.fn() }))
vi.mock('@/lib/client', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/lib/client')>(),
  apiBlob: clientMocks.apiBlob,
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej })
  return { promise, resolve, reject }
}

const artifact = (uri: string, overrides: Partial<SchemaArtifactOut> = {}): SchemaArtifactOut => ({
  id: 1, project_id: 1, plugin_id: null, plugin_slug: null, kind: 'image',
  name: 'Saved image', uri, mime_type: 'image/png', size_bytes: 0,
  resource_record_id: null, status: 'superseded', superseded_by_artifact_id: 2,
  created_at: '2026-01-01', updated_at: '2026-01-02', metadata_json: null,
  provenance_json: null, ...overrides,
})

describe('ArtifactRenderer reference capabilities', () => {
  it('offers an explicit safe open reference and opt-in image preview without claiming availability', async () => {
    const w = mount(ArtifactRenderer, { props: { artifact: artifact('https://example.com/image.png') } })
    expect(w.find('a').attributes('href')).toBe('https://example.com/image.png')
    expect(w.find('a').attributes('rel')).toContain('noreferrer')
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).toContain('superseded')
    await w.get('button').trigger('click')
    expect(w.get('img').attributes('referrerpolicy')).toBe('no-referrer')
    await w.get('img').trigger('error')
    expect(w.text()).toContain('Preview unavailable')
  })

  it.each([
    { id: 2 },
    { project_id: 2 },
    { uri: 'https://example.com/replacement.png' },
  ])('resets preview consent and failure when the reference identity changes: %s', async (change) => {
    const original = artifact('https://example.com/image.png')
    const w = mount(ArtifactRenderer, { props: { artifact: original } })
    await w.get('button').trigger('click')
    await w.setProps({ artifact: { ...original, name: 'Updated description' } })
    expect(w.find('img').exists()).toBe(true)

    await w.setProps({ artifact: { ...original, ...change } })
    expect(w.find('img').exists()).toBe(false)
    await w.get('button').trigger('click')
    await w.get('img').trigger('error')
    expect(w.text()).toContain('Preview unavailable')

    await w.setProps({ artifact: original })
    expect(w.text()).not.toContain('Preview unavailable')
    expect(w.find('img').exists()).toBe(false)
    await w.get('button').trigger('click')
    expect(w.get('img').attributes('src')).toBe(original.uri)
  })

  it.each(['javascript:alert(1)', 'file:///private/secret.png', 's3://bucket/file', '', 'https://user:pass@example.com/x', 'https://example.com/?token=secret'])('retains metadata without unsafe actions for %s', (uri) => {
    const w = mount(ArtifactRenderer, { props: { artifact: artifact(uri) } })
    expect(w.find('a').exists()).toBe(false)
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).toContain('Reference unavailable')
    expect(w.text()).not.toContain('token=secret')
  })

  it('keeps Finance originals private even when the stored URI is HTTPS', () => {
    const w = mount(ArtifactRenderer, { props: { artifact: artifact('https://example.com/original.png', { plugin_slug: 'finance' }) } })
    expect(w.find('a').exists()).toBe(false)
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).not.toContain('https://example.com/original.png')
    expect(w.text()).toContain('Finance')
  })

  it.each([
    'ftp://review-user:review-password@example.invalid/file',
    's3://review-user:review-password@example.invalid/file',
    ' https://review-user:review-password@example.invalid/file',
    '//review-user:review-password@example.invalid/file',
    '\tftp://review-user:review-password@example.invalid/file\r\n',
    'ht\ttps://review-user:review-password@example.invalid/file',
    '\\\\review-user:review-password@example.invalid/file',
    ' ftp://review-user:review-password@',
    '///review-user:review-password@example.invalid/file',
    'https://example.invalid/image.png?sig=review-signature&sp=r&se=2099-01-01',
    'https://example.invalid/image.png?SIG=review-signature',
    'https://example.invalid/image.png?path=?&s%69g=review-signature',
    's3://example.invalid/file?X-Amz-Signature=review-signature',
  ])('withholds credentials and signed capabilities in actions and Details: %s', (uri) => {
    const row = artifact(uri)
    const w = mount(ArtifactRenderer, { props: { artifact: row } })
    expect(w.find('a').exists()).toBe(false)
    expect(w.findAll('button').some((button) => button.text().includes('Preview'))).toBe(false)
    expect(w.find('img').exists()).toBe(false)
    expect(w.get('details').text()).not.toContain('review-password')
    expect(w.get('details').text()).not.toContain('review-signature')
    expect(w.get('details').text()).toContain('[redacted reference]')
    expect(row.uri).toBe(uri)
  })

  it.each(['ftp://example.invalid/file', 's3://example.invalid/file', 'file:///private/example.png', '//example.invalid/file', ' https://example.invalid/file'])('preserves harmless unsupported reference metadata: %s', (uri) => {
    const w = mount(ArtifactRenderer, { props: { artifact: artifact(uri) } })
    expect(w.find('a').exists()).toBe(false)
    expect(w.get('details').text()).toContain(uri)
  })
})

describe('ArtifactRenderer managed CSRF Blob downloads and previews', () => {
  let nextObjectId = 0
  const originalCreateObjectURL = URL.createObjectURL
  const originalRevokeObjectURL = URL.revokeObjectURL
  const createObjectURL = vi.fn<(obj: Blob | MediaSource) => string>()
  const revokeObjectURL = vi.fn<(url: string) => void>()

  beforeEach(() => {
    nextObjectId = 0
    clientMocks.apiBlob.mockReset()
    createObjectURL.mockReset().mockImplementation(() => `blob:stackos-test/${++nextObjectId}`)
    revokeObjectURL.mockReset()
    Object.defineProperty(URL, 'createObjectURL', { value: createObjectURL, configurable: true, writable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: revokeObjectURL, configurable: true, writable: true })
  })

  afterEach(() => {
    vi.useRealTimers()
    Object.defineProperty(URL, 'createObjectURL', { value: originalCreateObjectURL, configurable: true, writable: true })
    Object.defineProperty(URL, 'revokeObjectURL', { value: originalRevokeObjectURL, configurable: true, writable: true })
    vi.restoreAllMocks()
  })

  it('renders a button download (never plain <a href>) and blocks preview for SVG/HTML/non-raster artifacts', async () => {
    for (const mimeType of ['image/svg+xml', 'text/html', 'application/pdf']) {
      const w = mount(ArtifactRenderer, {
        props: {
          artifact: artifact('/generated-assets/projects/1/uploads/doc.svg', {
            id: 7,
            project_id: 1,
            mime_type: mimeType,
            name: 'vector.svg',
          }),
        },
      })
      expect(w.find('a').exists()).toBe(false)
      expect(w.find('[data-download-artifact]').element.tagName).toBe('BUTTON')
      expect(w.find('[data-preview-artifact]').exists()).toBe(false)
      expect(w.find('img').exists()).toBe(false)
      expect(clientMocks.apiBlob).not.toHaveBeenCalled()
      w.unmount()
    }
  })

  it('defers managed Blob download revocation across flushPromises and prop switches until 60s elapse', async () => {
    vi.useFakeTimers()
    const payload = new Blob(['pdf-bytes'], { type: 'application/pdf' })
    clientMocks.apiBlob.mockResolvedValueOnce(payload)
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    const w = mount(ArtifactRenderer, {
      props: {
        artifact: artifact('/generated-assets/projects/3/uploads/abc.pdf', {
          id: 19,
          project_id: 3,
          mime_type: 'application/pdf',
          name: 'Q4 Report.pdf',
        }),
      },
    })
    expect(w.find('a').exists()).toBe(false)
    await w.get('[data-download-artifact]').trigger('click')
    await flushPromises()

    expect(clientMocks.apiBlob).toHaveBeenCalledTimes(1)
    expect(clientMocks.apiBlob).toHaveBeenCalledWith(
      '/api/v1/projects/3/files/artifact/19',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    expect(createObjectURL).toHaveBeenCalledWith(payload)
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(document.body.querySelectorAll('a[download]')).toHaveLength(0)
    expect(w.find('[role="alert"]').exists()).toBe(false)
    // (1) NOT revoked immediately after click + flushPromises().
    expect(revokeObjectURL).not.toHaveBeenCalled()

    // (2) NOT revoked when switching artifact props (Artifact A -> B).
    await w.setProps({
      artifact: artifact('/generated-assets/projects/3/uploads/other.pdf', {
        id: 20,
        project_id: 3,
        mime_type: 'application/pdf',
        name: 'Other Report.pdf',
      }),
    })
    await flushPromises()
    expect(revokeObjectURL).not.toHaveBeenCalled()

    // (3) Revoked once the 60s timeout elapses, and not double-revoked on unmount.
    vi.advanceTimersByTime(60_000)
    expect(revokeObjectURL).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:stackos-test/1')

    w.unmount()
    expect(revokeObjectURL).toHaveBeenCalledTimes(1)
  })

  it('clears and revokes all pending deferred download timers on unmount', async () => {
    vi.useFakeTimers()
    const firstPayload = new Blob(['first-pdf'], { type: 'application/pdf' })
    const secondPayload = new Blob(['second-pdf'], { type: 'application/pdf' })
    clientMocks.apiBlob
      .mockResolvedValueOnce(firstPayload)
      .mockResolvedValueOnce(secondPayload)
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const clearTimeoutSpy = vi.spyOn(window, 'clearTimeout')

    const w = mount(ArtifactRenderer, {
      props: {
        artifact: artifact('/generated-assets/projects/3/uploads/a.pdf', {
          id: 21,
          project_id: 3,
          mime_type: 'application/pdf',
          name: 'A.pdf',
        }),
      },
    })
    await w.get('[data-download-artifact]').trigger('click')
    await flushPromises()

    await w.setProps({
      artifact: artifact('/generated-assets/projects/3/uploads/b.pdf', {
        id: 22,
        project_id: 3,
        mime_type: 'application/pdf',
        name: 'B.pdf',
      }),
    })
    await w.get('[data-download-artifact]').trigger('click')
    await flushPromises()

    expect(createObjectURL).toHaveBeenCalledTimes(2)
    expect(revokeObjectURL).not.toHaveBeenCalled()

    // (4) Unmounting clears pending timers and revokes every remaining object URL once.
    w.unmount()
    expect(clearTimeoutSpy).toHaveBeenCalledTimes(2)
    expect(revokeObjectURL).toHaveBeenCalledTimes(2)
    expect(revokeObjectURL).toHaveBeenNthCalledWith(1, 'blob:stackos-test/1')
    expect(revokeObjectURL).toHaveBeenNthCalledWith(2, 'blob:stackos-test/2')

    vi.advanceTimersByTime(60_000)
    expect(revokeObjectURL).toHaveBeenCalledTimes(2)
  })

  it('removes the temporary download anchor in finally and revokes the URL if link.click throws', async () => {
    vi.useFakeTimers()
    clientMocks.apiBlob.mockResolvedValueOnce(new Blob(['pdf-bytes'], { type: 'application/pdf' }))
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('click blocked')
    })

    const w = mount(ArtifactRenderer, {
      props: {
        artifact: artifact('/generated-assets/projects/3/uploads/blocked.pdf', {
          id: 23,
          project_id: 3,
          mime_type: 'application/pdf',
          name: 'Blocked.pdf',
        }),
      },
    })
    await w.get('[data-download-artifact]').trigger('click')
    await flushPromises()

    expect(document.body.querySelectorAll('a[download]')).toHaveLength(0)
    expect(revokeObjectURL).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:stackos-test/1')
    expect(w.get('[role="alert"]').text()).toContain('Download unavailable')
    w.unmount()
  })

  it('reports download failure cleanly without crashing and allows retry', async () => {
    clientMocks.apiBlob.mockRejectedValueOnce(new ApiError('Not found', 404, { detail: { code: 'artifact_not_found' } }))
    const w = mount(ArtifactRenderer, {
      props: {
        artifact: artifact('/generated-assets/projects/1/uploads/missing.bin', {
          id: 5,
          project_id: 1,
          mime_type: 'application/octet-stream',
        }),
      },
    })
    await w.get('[data-download-artifact]').trigger('click')
    await flushPromises()
    expect(w.get('[role="alert"]').text()).toContain('File unavailable')
    expect(createObjectURL).not.toHaveBeenCalled()
    w.unmount()
  })

  it('previews managed raster images opt-in via apiBlob and revokes Blob URL when hidden', async () => {
    const pngBlob = new Blob([new Uint8Array([137, 80, 78, 71])], { type: 'image/png' })
    clientMocks.apiBlob.mockResolvedValueOnce(pngBlob)

    const w = mount(ArtifactRenderer, {
      props: {
        artifact: artifact('/generated-assets/projects/2/uploads/shot.png', {
          id: 8,
          project_id: 2,
          mime_type: 'image/png',
        }),
      },
    })
    expect(w.find('a').exists()).toBe(false)
    expect(w.find('img').exists()).toBe(false)
    expect(clientMocks.apiBlob).not.toHaveBeenCalled()

    await w.get('[data-preview-artifact]').trigger('click')
    await flushPromises()

    expect(clientMocks.apiBlob).toHaveBeenCalledWith(
      '/api/v1/projects/2/files/artifact/8',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    )
    const img = w.get('img')
    expect(img.attributes('src')).toBe('blob:stackos-test/1')
    expect(img.attributes('referrerpolicy')).toBe('no-referrer')

    await w.get('[data-preview-artifact]').trigger('click')
    expect(w.find('img').exists()).toBe(false)
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:stackos-test/1')
    w.unmount()
  })

  it.each(['image/svg+xml', 'text/html', 'application/octet-stream'])('refuses inline preview when returned Blob MIME is unsafe: %s', async (returnedType) => {
    clientMocks.apiBlob.mockResolvedValueOnce(new Blob(['<svg></svg>'], { type: returnedType }))
    const w = mount(ArtifactRenderer, {
      props: {
        artifact: artifact('/generated-assets/projects/2/uploads/spoofed.png', {
          id: 9,
          project_id: 2,
          mime_type: 'image/png',
        }),
      },
    })
    await w.get('[data-preview-artifact]').trigger('click')
    await flushPromises()

    expect(createObjectURL).not.toHaveBeenCalled()
    expect(w.find('img').exists()).toBe(false)
    expect(w.text()).toContain('Preview unavailable')
    w.unmount()
  })

  it('aborts in-flight preview and download and ignores stale responses on referenceIdentity change', async () => {
    const previewDeferred = deferred<Blob>()
    const downloadDeferred = deferred<Blob>()
    const signals: AbortSignal[] = []
    clientMocks.apiBlob
      .mockImplementationOnce((_path: string, init?: { signal?: AbortSignal }) => {
        if (init?.signal) signals.push(init.signal)
        return previewDeferred.promise
      })
      .mockImplementationOnce((_path: string, init?: { signal?: AbortSignal }) => {
        if (init?.signal) signals.push(init.signal)
        return downloadDeferred.promise
      })

    const original = artifact('/generated-assets/projects/1/uploads/a.png', { id: 1, project_id: 1, mime_type: 'image/png' })
    const w = mount(ArtifactRenderer, { props: { artifact: original } })
    await w.get('[data-preview-artifact]').trigger('click')
    await w.get('[data-download-artifact]').trigger('click')
    expect(signals).toHaveLength(2)
    expect(signals.every((signal) => !signal.aborted)).toBe(true)

    // Changing artifact identity triggers onBeforeUpdate cleanup and aborts both requests.
    await w.setProps({
      artifact: artifact('/generated-assets/projects/1/uploads/b.png', { id: 2, project_id: 1, mime_type: 'image/png' }),
    })
    expect(signals.every((signal) => signal.aborted)).toBe(true)

    // Late resolutions from the previous artifact must be ignored completely.
    previewDeferred.resolve(new Blob(['stale-preview'], { type: 'image/png' }))
    downloadDeferred.resolve(new Blob(['stale-download'], { type: 'image/png' }))
    await flushPromises()

    expect(createObjectURL).not.toHaveBeenCalled()
    expect(w.find('img').exists()).toBe(false)
    expect(w.find('[role="alert"]').exists()).toBe(false)
    w.unmount()
  })

  it('aborts in-flight requests and revokes active Blob URL on unmount', async () => {
    // 1. Active Blob URL is revoked on unmount.
    clientMocks.apiBlob.mockResolvedValueOnce(new Blob(['png'], { type: 'image/png' }))
    const loaded = mount(ArtifactRenderer, {
      props: { artifact: artifact('/generated-assets/projects/1/uploads/live.png', { id: 10, project_id: 1 }) },
    })
    await loaded.get('[data-preview-artifact]').trigger('click')
    await flushPromises()
    expect(loaded.get('img').attributes('src')).toBe('blob:stackos-test/1')
    loaded.unmount()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:stackos-test/1')

    // 2. In-flight preview is aborted and ignored when unmounted before completion.
    const pending = deferred<Blob>()
    let capturedSignal: AbortSignal | undefined
    clientMocks.apiBlob.mockImplementationOnce((_path: string, init?: { signal?: AbortSignal }) => {
      capturedSignal = init?.signal
      return pending.promise
    })
    const inflight = mount(ArtifactRenderer, {
      props: { artifact: artifact('/generated-assets/projects/1/uploads/pending.png', { id: 11, project_id: 1 }) },
    })
    await inflight.get('[data-preview-artifact]').trigger('click')
    expect(capturedSignal?.aborted).toBe(false)
    inflight.unmount()
    expect(capturedSignal?.aborted).toBe(true)

    pending.resolve(new Blob(['late'], { type: 'image/png' }))
    await flushPromises()
    expect(createObjectURL).toHaveBeenCalledTimes(1)
  })

  it('keeps Download file and Preview image accessible labels stable while loading (pattern:5)', async () => {
    const pendingDownload = deferred<Blob>()
    const pendingPreview = deferred<Blob>()
    clientMocks.apiBlob
      .mockImplementationOnce(() => pendingDownload.promise)
      .mockImplementationOnce(() => pendingPreview.promise)
    const wrapper = mount(ArtifactRenderer, {
      props: { artifact: artifact('/generated-assets/projects/1/uploads/stable.png', { id: 12, project_id: 1 }) },
    })

    const downloadBtn = wrapper.get('[data-download-artifact]')
    const previewBtn = wrapper.get('[data-preview-artifact]')
    expect(downloadBtn.text()).toBe('Download file')
    expect(previewBtn.text()).toBe('Preview image')

    await downloadBtn.trigger('click')
    expect(downloadBtn.text()).toBe('Download file')
    expect(downloadBtn.attributes('aria-busy')).toBe('true')

    await previewBtn.trigger('click')
    expect(previewBtn.text()).toBe('Preview image')
    expect(previewBtn.attributes('aria-busy')).toBe('true')

    pendingDownload.reject(new Error('cancelled'))
    pendingPreview.reject(new Error('cancelled'))
    await flushPromises()
    wrapper.unmount()
  })

  it('uses apiBlob without useAuthStore, raw fetch, or Vue watchers', () => {
    const sourcePath = join(dirname(fileURLToPath(import.meta.url)), 'ArtifactRenderer.vue')
    const source = readFileSync(sourcePath, 'utf8')
    expect(source).toContain('apiBlob')
    expect(source).not.toContain('useAuthStore')
    expect(source).not.toMatch(/\bfetch\s*\(/)
    expect(source).not.toMatch(/\b(?:watch|watchEffect|watchPostEffect|watchSyncEffect)\s*\(/)
  })
})
