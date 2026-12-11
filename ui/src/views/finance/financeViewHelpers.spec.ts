import { describe, expect, it } from 'vitest'
import type { SchemaFinanceAccessOut, SchemaFinanceContentOut } from '@/api'
import { ApiError } from '@/lib/client'
import {
  accessIdentityChanged,
  analysisStatusText,
  approvedReportingDefaultQuery,
  buildFinanceQueryArgs,
  canonicalJson,
  financeStatusMessage,
  initialFinanceQuery,
  isFinanceAuthorityRejection,
  isValidStatusForProject,
} from './financeViewHelpers'

describe('financeViewHelpers', () => {
  it('builds a deterministic canonical JSON string regardless of object key order', () => {
    expect(canonicalJson({ b: 2, a: { d: 4, c: 3 } })).toBe(
      canonicalJson({ a: { c: 3, d: 4 }, b: 2 }),
    )
    expect(canonicalJson([2, 1])).toBe('[2,1]')
  })

  it('produces initialFinanceQuery with default cash/transaction/UTC/business filters', () => {
    const query = initialFinanceQuery()
    expect(query).toMatchObject({
      recognition_basis: 'cash',
      date_basis: 'transaction',
      timezone: 'UTC',
      kind: 'all',
      scope: 'business',
      sort: 'date',
      descending: false,
      offset: 0,
      limit: 50,
    })
  })

  it('strips blank optional filters and drops external_project_ref in business scope', () => {
    const query = {
      ...initialFinanceQuery(),
      currency: '',
      q: '',
      external_project_ref: 'client:a',
      category_ref: 'cat:cloud',
    }
    const args = buildFinanceQueryArgs(query, { project_id: 7 })
    expect(args).toMatchObject({ project_id: 7, category_ref: 'cat:cloud', response_mode: 'compact' })
    expect('currency' in args).toBe(false)
    expect('q' in args).toBe(false)
    expect('external_project_ref' in args).toBe(false)
  })

  it('maps Finance readiness and storage failure codes without falling through prototype keys', () => {
    expect(financeStatusMessage('storage_owner_mismatch')).toContain('belong to another project')
    expect(financeStatusMessage('migration_required')).toContain('one-time migration or repair')
    expect(financeStatusMessage('not_configured')).toContain('data is missing')
    expect(financeStatusMessage('corrupt_workspace')).toContain('needs repair')
    expect(financeStatusMessage('root_changed')).toContain('could not be safely verified')
    expect(financeStatusMessage('writer_busy')).toContain('data is busy')
    expect(financeStatusMessage('toString')).toContain('data is unavailable')
  })

  it('formats analysis status text for pending submissions, run states, and fallbacks', () => {
    expect(analysisStatusText({ inFlight: true }, null, null)).toBe(
      'Submitting original analysis request…',
    )
    expect(analysisStatusText({ inFlight: false }, null, null)).toBe(
      'Analysis request submission is unverified',
    )
    expect(
      analysisStatusText(undefined, { state: 'run-started' } as SchemaFinanceContentOut, {
        run_plan_id: 5,
      }),
    ).toBe('Review in progress')
    expect(
      analysisStatusText(undefined, { state: 'run-started' } as SchemaFinanceContentOut, {}),
    ).toBe('Preparing review')
    expect(
      analysisStatusText(undefined, { state: 'current' } as SchemaFinanceContentOut, null),
    ).toBe('Review complete')
    expect(analysisStatusText(undefined, null, { id: 1 })).toBe('Checking review status')
    expect(analysisStatusText(undefined, null, null)).toBe('No review requested')
  })

  it('distinguishes authority/source failures from recoverable validation or busy errors', () => {
    expect(isFinanceAuthorityRejection(new Error('offline'))).toBe(false)
    expect(
      isFinanceAuthorityRejection(
        new ApiError('invalid', 422, { detail: 'invalid', data: { finance_code: 'invalid_query' } }),
      ),
    ).toBe(false)
    expect(
      isFinanceAuthorityRejection(
        new ApiError('busy', 409, { detail: 'busy', data: { finance_code: 'writer_busy' } }),
      ),
    ).toBe(false)
    expect(
      isFinanceAuthorityRejection(
        new ApiError('changed', 409, { detail: 'changed', data: { finance_code: 'root_changed' } }),
      ),
    ).toBe(true)
    expect(isFinanceAuthorityRejection(new ApiError('denied', 403, { detail: 'denied' }))).toBe(
      true,
    )
  })

  it('validates project status rows, access identity changes, and approved reporting defaults', () => {
    const access = {
      project_id: 1,
      workspace_ref: 'finance:project:1',
      generation: 1,
      backend_key: 'local-json',
    } as SchemaFinanceAccessOut
    expect(
      isValidStatusForProject({ project_id: 1, readiness: 'ready', access: [access] }, 1),
    ).toBe(true)
    expect(
      isValidStatusForProject({ project_id: 2, readiness: 'ready', access: [access] }, 1),
    ).toBe(false)
    expect(accessIdentityChanged(null, access)).toBe(false)
    expect(accessIdentityChanged(access, { ...access })).toBe(false)
    expect(accessIdentityChanged(access, { ...access, generation: 2 })).toBe(true)

    const base = initialFinanceQuery()
    expect(
      approvedReportingDefaultQuery(base, { recognition_basis: 'accrual', date_basis: 'issue' }),
    ).toMatchObject({ recognition_basis: 'accrual', date_basis: 'issue', offset: 0 })
    expect(
      approvedReportingDefaultQuery(base, {
        recognition_basis: 'cash',
        date_basis: 'transaction',
      }),
    ).toBeNull()
  })
})
