import { ref, type Ref } from 'vue'
import type { SchemaFinanceContentOut, SchemaFinanceProjectionOut } from '@/api'
import { callOperation } from '@/lib/operations'
import { contentBlob, contentText, snapshotRef } from '@/lib/finance'

export type FinanceFormat = 'markdown' | 'csv' | 'json'

export function useFinanceReport(
  projection: Ref<SchemaFinanceProjectionOut | null>,
  reportAllowed: Readonly<Ref<boolean>>,
  base: () => Record<string, unknown>,
  rejectAuthority: (cause: unknown) => boolean,
) {
  let reportSequence = 0
  function suspendReport() {
    reportSequence++
    reportLoading.value = false
  }
  const report = ref<SchemaFinanceContentOut | null>(null),
    reportURL = ref(''),
    reportText = ref(''),
    reportLoading = ref(false)
  const reportError = ref('')
  const reportFormat = ref<FinanceFormat>('markdown')
  function releaseReport() {
    reportSequence++
    if (reportURL.value) URL.revokeObjectURL(reportURL.value)
    reportURL.value = ''
    report.value = null
    reportText.value = ''
    reportLoading.value = false
    reportError.value = ''
  }
  async function loadReport(format: FinanceFormat) {
    if (!projection.value || !reportAllowed.value || reportLoading.value) return
    if (reportFormat.value !== format) releaseReport()
    reportFormat.value = format
    reportSequence++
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
      if (sequence !== reportSequence || identity !== JSON.stringify(base())) return
      if (
        value.state !== 'current' ||
        !value.content_base64 ||
        (value.snapshot &&
          JSON.stringify(snapshotRef(value.snapshot)) !==
            JSON.stringify(snapshotRef(projection.value.snapshot)))
      ) {
        releaseReport()
        reportError.value = 'This report is unavailable. Refresh Finance and try again.'
        return
      }
      const blob = contentBlob(value.content_base64, value.content_type || 'text/plain')
      const rendered = contentText(value.content_base64)
      const nextURL = URL.createObjectURL(blob)
      if (reportURL.value) URL.revokeObjectURL(reportURL.value)
      report.value = value
      reportURL.value = nextURL
      reportText.value = rendered
    } catch (cause) {
      if (sequence === reportSequence && identity === JSON.stringify(base())) {
        if (rejectAuthority(cause)) return
        reportError.value = 'Could not prepare the report. Refresh Finance and try again.'
      }
    } finally {
      if (sequence === reportSequence) reportLoading.value = false
    }
  }

  return {
    report,
    reportURL,
    reportText,
    reportLoading,
    reportError,
    reportFormat,
    suspendReport,
    releaseReport,
    loadReport,
  }
}
