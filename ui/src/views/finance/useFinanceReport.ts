import { ref, type ComputedRef, type Ref } from 'vue'
import type {
  SchemaFinanceAccessOut,
  SchemaFinanceContentOut,
  SchemaFinanceProjectionOut,
} from '@/api'
import { callOperation } from '@/lib/operations'
import { contentBlob, contentText, snapshotRef } from '@/lib/finance'

export interface UseFinanceReportOptions {
  access: Ref<SchemaFinanceAccessOut | null>
  projection: Ref<SchemaFinanceProjectionOut | null>
  reportAllowed: ComputedRef<boolean>
  base: () => Record<string, unknown>
  isActive: () => boolean
  rejectAuthority: (cause: unknown) => boolean
}

export function useFinanceReport(options: UseFinanceReportOptions) {
  const { access, projection, reportAllowed, base, isActive, rejectAuthority } = options
  const report = ref<SchemaFinanceContentOut | null>(null)
  const reportURL = ref('')
  const reportText = ref('')
  const reportLoading = ref(false)
  const reportError = ref('')
  let reportSequence = 0

  function releaseReport() {
    reportSequence++
    if (reportURL.value) URL.revokeObjectURL(reportURL.value)
    reportURL.value = ''
    report.value = null
    reportText.value = ''
    reportLoading.value = false
    reportError.value = ''
  }

  function cancelReport() {
    reportSequence++
    reportLoading.value = false
  }

  async function loadReport(format: 'markdown' | 'csv' | 'json') {
    if (!access.value || !projection.value || !reportAllowed.value) return
    releaseReport()
    const sequence = reportSequence,
      identity = JSON.stringify(base())
    reportLoading.value = true
    reportError.value = ''
    try {
      const value = await callOperation<SchemaFinanceContentOut>('finance.report.render', {
        ...projection.value.query,
        ...base(),
        format,
        report_kind: 'period',
        expected_snapshot: snapshotRef(projection.value.snapshot),
        response_mode: 'raw',
      })
      if (!isActive() || sequence !== reportSequence || identity !== JSON.stringify(base())) return
      report.value = value
      if (value.state !== 'current' || !value.content_base64) {
        reportError.value = 'This report is unavailable. Refresh Finance and try again.'
        return
      }
      const blob = contentBlob(value.content_base64, value.content_type || 'text/plain')
      reportURL.value = URL.createObjectURL(blob)
      reportText.value = contentText(value.content_base64)
    } catch (cause) {
      if (isActive() && sequence === reportSequence && identity === JSON.stringify(base())) {
        if (rejectAuthority(cause)) return
        reportError.value = 'Could not prepare the report. Refresh Finance and try again.'
      }
    } finally {
      if (isActive() && sequence === reportSequence) reportLoading.value = false
    }
  }

  return {
    report,
    reportURL,
    reportText,
    reportLoading,
    reportError,
    releaseReport,
    cancelReport,
    loadReport,
  }
}
