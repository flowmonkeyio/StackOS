// @vitest-environment node

import { describe, expect, it } from 'vitest'

import type { SchemaArtifactOut } from '@/api'
import { artifactReference } from './librarySources'

function makeArtifact(overrides: Partial<SchemaArtifactOut> = {}): SchemaArtifactOut {
  return {
    id: 42,
    project_id: 7,
    plugin_id: null,
    plugin_slug: null,
    kind: 'image',
    name: 'Output image',
    uri: '/generated-assets/projects/7/uploads/output.png',
    mime_type: 'image/png',
    size_bytes: 128,
    resource_record_id: null,
    status: 'approved',
    superseded_by_artifact_id: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    metadata_json: null,
    provenance_json: null,
    ...overrides,
  }
}

describe('artifactReference', () => {
  it.each([
    'image/png',
    'image/jpeg',
    'image/gif',
    'image/webp',
    'image/avif',
  ])('resolves managed /generated-assets URIs with raster preview for %s', (mimeType) => {
    const ref = artifactReference(makeArtifact({ mime_type: mimeType }))
    expect(ref).toEqual({
      href: '/api/v1/projects/7/files/artifact/42',
      preview: true,
      managed: true,
      reason: 'Managed artifact stored by StackOS.',
      display_uri: '/generated-assets/projects/7/uploads/output.png',
    })
  })

  it.each([
    'image/svg+xml',
    'text/html',
    'application/xhtml+xml',
    'application/pdf',
    'text/plain',
    'application/octet-stream',
    '',
    null,
  ])('keeps managed download enabled while disabling preview for non-raster MIME %s', (mimeType) => {
    const ref = artifactReference(makeArtifact({
      uri: '/generated-assets/uploads/report.file',
      mime_type: mimeType,
    }))
    expect(ref.href).toBe('/api/v1/projects/7/files/artifact/42')
    expect(ref.managed).toBe(true)
    expect(ref.preview).toBe(false)
    expect(ref.display_uri).toBe('/generated-assets/uploads/report.file')
  })

  it.each([
    { project_id: null },
    { project_id: 0 },
    { project_id: -1 },
    { project_id: 1.5 },
    { project_id: Number.NaN },
    { project_id: Number.MAX_SAFE_INTEGER + 1 },
    { id: 0 },
    { id: -5 },
    { id: 2.5 },
    { id: Number.NaN },
    { id: Number.MAX_SAFE_INTEGER + 1 },
  ])('rejects invalid project_id or id for managed artifacts: %s', (overrides) => {
    const ref = artifactReference(makeArtifact(overrides as Partial<SchemaArtifactOut>))
    expect(ref.href).toBeNull()
    expect(ref.managed).toBe(false)
    expect(ref.preview).toBe(false)
  })

  it('keeps finance artifacts private even when stored under /generated-assets/', () => {
    const ref = artifactReference(makeArtifact({
      plugin_slug: 'finance',
      uri: '/generated-assets/projects/7/receipt.png',
      mime_type: 'image/png',
    }))
    expect(ref).toEqual({
      href: null,
      preview: false,
      managed: false,
      reason: 'Finance files remain available through Finance.',
      display_uri: '[private reference]',
    })
  })

  it.each([
    '/generated-assets/',
    '/generated-assets/..',
    '/generated-assets/projects/7/../secret.png',
    '/generated-assets/projects/7/./img.png',
    '/generated-assets/projects//7/img.png',
    '/generated-assets/projects/7/img.png/',
    '/generated-assets/projects/7/%2e%2e/secret.png',
    '/generated-assets/projects/7/file%20name.png',
    '/generated-assets/projects\\7\\img.png',
    '/generated-assets/projects/7/img.png?foo=bar',
    '/generated-assets/projects/7/img.png#frag',
    '/generated-assets/imap-transfers/msg.eml',
    '/generated-assets/IMAP-TRANSFERS/msg.eml',
    '/generated-assets/stripe-invoice-transfers/inv.pdf',
    '/generated-assets/projects/7/img name.png',
    '/generated-assets/projects/7/img.png\nInjected',
    '/generated-assets/projects/7/img.png\x00',
  ])('rejects traversal, percent-encoding, staging, query, and control chars: %s', (uri) => {
    const ref = artifactReference(makeArtifact({ uri }))
    expect(ref.href).toBeNull()
    expect(ref.managed).toBe(false)
    expect(ref.preview).toBe(false)
    expect(ref.display_uri).not.toMatch(/[\n\r\0]/)
  })

  it.each([
    '/generated-assets/projects/7/img.png?token=secret',
    '/generated-assets/projects/7/img.png?sig=signed',
    '/generated-assets/projects/7/Bearer secret_token.png',
    '/generated-assets/projects/7/password=hunter2.png',
  ])('rejects and redacts sensitive managed URI patterns: %s', (uri) => {
    const ref = artifactReference(makeArtifact({ uri }))
    expect(ref.href).toBeNull()
    expect(ref.managed).toBe(false)
    expect(ref.preview).toBe(false)
    expect(ref.display_uri).toBe('[redacted reference]')
  })

  it('preserves external HTTP(S) behavior with managed: false and raster-only preview', () => {
    const raster = artifactReference(makeArtifact({
      uri: 'https://example.com/photo.webp',
      mime_type: 'image/webp',
    }))
    expect(raster).toEqual({
      href: 'https://example.com/photo.webp',
      preview: true,
      managed: false,
      reason: 'External reference; availability has not been checked.',
      display_uri: 'https://example.com/photo.webp',
    })

    const svg = artifactReference(makeArtifact({
      uri: 'https://example.com/vector.svg',
      mime_type: 'image/svg+xml',
    }))
    expect(svg.href).toBe('https://example.com/vector.svg')
    expect(svg.managed).toBe(false)
    expect(svg.preview).toBe(false)
  })
})
