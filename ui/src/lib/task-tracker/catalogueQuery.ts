import type { LocationQuery } from 'vue-router'

export interface CatalogueWorkQuery {
  detail: string
  ticket: string
}

/**
 * Desktop Catalogue Work admits ONLY {}, { detail }, or { detail, ticket }.
 * Values must be single non-empty strings, never ticket without detail,
 * no arrays or extra keys, and no #hash.
 */
export function parseCatalogueWorkQuery(
  query: LocationQuery | Record<string, unknown>,
  hash = '',
): CatalogueWorkQuery | null {
  if (hash) return null
  const keys = Object.keys(query)
  if (keys.length === 0) return { detail: '', ticket: '' }
  if (keys.some((key) => key !== 'detail' && key !== 'ticket')) return null
  const rawDetail = query.detail
  if (typeof rawDetail !== 'string' || !rawDetail.trim()) return null
  if (keys.length === 1) return { detail: rawDetail, ticket: '' }
  const rawTicket = query.ticket
  if (typeof rawTicket !== 'string' || !rawTicket.trim()) return null
  return { detail: rawDetail, ticket: rawTicket }
}
