import { computed, onBeforeUnmount, ref, type Ref } from 'vue'
import type {
  SchemaFinanceAccessOut,
  SchemaFinanceCommitOut,
  SchemaFinanceEditIntent,
  SchemaFinancePreviewOut,
  SchemaFinanceRecordOut,
  SchemaFinanceSnapshotOut,
} from '@/api'
import { financeRecordChanges } from './financeRecordChanges'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import {
  decimalToMinor,
  minorToDecimal,
  newIntentId,
  object,
  refs,
  snapshotRef,
  text,
} from '@/lib/finance'

export interface FinanceRecordScope {
  projectId: number
  access: SchemaFinanceAccessOut
  authorityCurrent?: boolean
  snapshot: SchemaFinanceSnapshotOut
  recordRef: string | null
}
function emptyDraft() {
  return {
    date: '',
    amount: '',
    currency: 'USD',
    precision: '2',
    merchant: '',
    purpose: '',
    category: '',
    project: '',
    account: '',
    treatment: '',
    event: '',
    component: '',
    sources: '',
    attestation: '',
    reason: '',
  }
}

export type FinanceRecordDraft = ReturnType<typeof emptyDraft>

const previewRemedies: Record<string, string> = {
  source_required: 'Add a supporting source reference before previewing this correction.',
  unknown_source:
    'Check the source references under Supporting sources. Use current records from this project.',
  invalid_candidate:
    'Check the transaction details and supporting sources. The proposed entry could not be validated.',
  missing_creation_facts: 'Enter the date, amount and category details for this transaction.',
  invalid_reason: 'Review the reason for this entry.',
  invalid_fields: 'Check the proposed details and try again.',
  invalid_money: 'Check the amount, three-letter currency code and decimal places.',
  invalid_project_ref: 'Enter a valid project reference in Additional fields.',
  unsupported_reporting:
    'Check the reporting treatment, transaction and component identities, and source references.',
  unsupported_field: 'Check the editable details for this record.',
}
const rejectedSaves = new Map([
  ['writer_busy', 'Another change is being saved. Preview again when it finishes.'],
  [
    'commit_failed',
    'The save failed before the record changed. Check your draft and preview it again.',
  ],
  [
    'intent_conflict',
    'This request was used for a different change. Check your draft and preview it again.',
  ],
])
function errorCode(cause: unknown) {
  return cause instanceof ApiError ? text(object(cause.data).finance_code) : ''
}
function staleSource(code: string) {
  return ['stale_snapshot', 'stale_target', 'stale_preview'].includes(code)
}

export function useFinanceRecordEditor(
  props: FinanceRecordScope,
  detail: Ref<SchemaFinanceRecordOut | null>,
  handlers: { saved: (value: SchemaFinanceCommitOut) => void; denied: (cause: unknown) => void },
) {
  const editing = ref(false),
    previewing = ref(false),
    saving = ref(false)
  const error = ref(''),
    notice = ref(''),
    stale = ref(false),
    uncertain = ref(false)
  const preview = ref<SchemaFinancePreviewOut | null>(null)
  const heldIntent = ref<Record<string, unknown> | null>(null)
  const draft = ref(emptyDraft())
  const originalDraft = ref('')
  const changed = ref(false)
  let active = true,
    editSequence = 0
  const allowed = computed(() =>
    props.recordRef === null
      ? [
          'date',
          'amount',
          'category',
          'business_purpose',
          'external_project_ref',
          'reporting',
          'account_ref',
        ]
      : (detail.value?.editable_fields ?? []),
  )
  const canEdit = computed(
    () =>
      props.access.modes.includes('correct') &&
      allowed.value.length > 0 &&
      (props.recordRef === null ||
        ['receipts', 'bookkeeping'].includes(detail.value?.collection ?? '')),
  )
  const base = () => ({
    project_id: props.projectId,
    workspace_ref: props.access.workspace_ref,
    access_generation: props.access.generation,
  })
  const currentAmount = computed(
    () => detail.value?.amount ?? { ...object(detail.value?.record.amount), exponent: null },
  )
  function cancelEdit() {
    editSequence++
    editing.value = false
    changed.value = false
    previewing.value = false
    preview.value = null
    heldIntent.value = null
    error.value = ''
    uncertain.value = false
    stale.value = false
    draft.value = emptyDraft()
  }
  function beginEdit() {
    if (!canEdit.value || props.authorityCurrent === false) return
    editSequence++
    notice.value = ''
    error.value = ''
    stale.value = false
    uncertain.value = false
    const record = detail.value?.record ?? {},
      money = object(currentAmount.value),
      reporting = object(detail.value?.reporting)
    const exponent = props.recordRef === null ? 2 : money.exponent
    const minor = text(money.minor) || text(money.amount_minor)
    draft.value = {
      date: text(record.business_date) || text(record.date),
      amount: typeof exponent === 'number' && minor ? minorToDecimal(minor, exponent) : '',
      currency: text(money.currency) || 'USD',
      precision: typeof exponent === 'number' ? String(exponent) : '',
      merchant: text(record.merchant),
      purpose: text(record.business_purpose),
      category: text(object(record.category).category_ref),
      project: text(record.external_project_ref),
      account: text(record.account_ref),
      treatment: text(reporting.treatment),
      event: text(reporting.economic_event_ref),
      component: text(reporting.component_ref),
      sources: (detail.value?.source_refs ?? []).join('\n'),
      attestation: '',
      reason: '',
    }
    changed.value = false
    originalDraft.value = JSON.stringify(draft.value)
    preview.value = null
    heldIntent.value = null
    editing.value = true
  }
  function invalidateDraft() {
    if (saving.value || uncertain.value) return
    changed.value = true
    if (!stale.value) error.value = ''
    revokePreview()
  }
  function revokePreview() {
    editSequence++
    preview.value = null
    heldIntent.value = null
    previewing.value = false
    uncertain.value = false
  }
  function buildIntent(): Record<string, unknown> {
    const d = draft.value,
      initial = JSON.parse(originalDraft.value) as typeof d
    const fields: Partial<SchemaFinanceEditIntent['fields']> = {}
    const creating = props.recordRef === null
    const precisionOnly =
      !creating &&
      d.precision !== initial.precision &&
      d.amount === initial.amount &&
      d.currency === initial.currency
    const has = (key: string) => allowed.value.includes(key)
    if ((has('date') || has('business_date')) && (creating || d.date !== initial.date))
      fields.date = d.date
    if (
      has('amount') &&
      (creating ||
        d.amount !== initial.amount ||
        d.currency !== initial.currency ||
        d.precision !== initial.precision)
    ) {
      const exponent = /^[0-6]$/.test(d.precision) ? Number(d.precision) : null
      if (exponent === null)
        throw new Error('Confirm currency precision before changing an amount.')
      const money = object(currentAmount.value)
      fields.amount = {
        minor: precisionOnly
          ? text(money.minor) || text(money.amount_minor)
          : decimalToMinor(d.amount, exponent),
        currency: d.currency.toUpperCase(),
        exponent,
      }
    }
    if (has('merchant') && d.merchant !== initial.merchant) fields.merchant = d.merchant
    if (
      has('business_purpose') &&
      (creating ? Boolean(d.purpose.trim()) : d.purpose !== initial.purpose)
    )
      fields.business_purpose = d.purpose
    if (has('category') && (creating || d.category !== initial.category))
      fields.category = d.category
        ? { state: 'reviewed', category_ref: d.category }
        : { state: 'unresolved' }
    if (has('external_project_ref') && d.project !== initial.project) {
      if (!d.project.trim())
        throw new Error(
          'Removing an existing project assignment requires an explicit external correction workflow.',
        )
      fields.external_project_ref = d.project
    }
    if (has('account_ref') && (creating || d.account !== initial.account) && d.account)
      fields.account_ref = d.account
    const sources = d.sources
      .split(/[\n,]/)
      .map((s) => s.trim())
      .filter(Boolean)
    const classificationChanged =
      d.treatment !== initial.treatment ||
      d.event !== initial.event ||
      d.component !== initial.component
    if (has('reporting') && d.treatment && (!precisionOnly || classificationChanged)) {
      if (!sources.length || !d.event || !d.component || !/^\d$/.test(d.precision))
        throw new Error(
          'Classification needs supporting sources, transaction/component identity and confirmed currency precision.',
        )
      const reporting = object(detail.value?.reporting),
        reportingSources = refs(reporting.source_refs)
      fields.reporting = {
        ...reporting,
        economic_event_ref: d.event,
        component_ref: d.component,
        treatment: d.treatment,
        recognition_basis: text(reporting.recognition_basis) || 'cash',
        date_basis: text(reporting.date_basis) || 'transaction',
        currency_exponent: Number(d.precision),
        source_refs:
          d.sources === initial.sources && reportingSources.length ? reportingSources : sources,
      }
    }
    if (!Object.keys(fields).length) throw new Error('Change a supported fact before previewing.')
    if (!d.reason.trim()) throw new Error('Explain the source correction or entry.')
    return {
      ...base(),
      request_id: newIntentId(),
      expected_snapshot: snapshotRef(props.snapshot),
      action: creating
        ? 'create-bookkeeping'
        : detail.value?.collection === 'receipts'
          ? 'correct-receipt-facts'
          : 'correct-bookkeeping',
      ...(creating ? {} : { record_ref: detail.value?.current_ref }),
      fields,
      source_refs: sources,
      ...(d.attestation ? { attestation: d.attestation } : {}),
      reason: d.reason,
    }
  }
  async function requestPreview() {
    if (
      !editing.value ||
      !canEdit.value ||
      props.authorityCurrent === false ||
      previewing.value ||
      saving.value ||
      uncertain.value ||
      stale.value ||
      preview.value
    )
      return
    error.value = ''
    preview.value = null
    heldIntent.value = null
    let intent: Record<string, unknown>
    try {
      intent = buildIntent()
    } catch (e) {
      error.value = e instanceof Error ? e.message : 'Check the supplied facts.'
      return
    }
    const sequence = ++editSequence
    previewing.value = true
    try {
      const result = await callOperation<{ data: SchemaFinancePreviewOut }>(
        'finance.record.preview',
        { ...intent, response_mode: 'compact' },
      )
      if (!active || sequence !== editSequence || !editing.value || !props.authorityCurrent) return
      if (
        result.data.source_snapshot.revision !== props.snapshot.revision ||
        result.data.source_snapshot.sha256 !== props.snapshot.sha256
      ) {
        stale.value = true
        error.value = 'The source changed. Refresh current data before previewing again.'
        return
      }
      if (result.data.state !== 'valid' || !result.data.preview_digest)
        throw new Error('Preview unavailable.')
      preview.value = result.data
      heldIntent.value = intent
    } catch (cause) {
      if (active && sequence === editSequence) {
        const code = errorCode(cause)
        const remedy =
          code === 'source_required' && !props.recordRef
            ? 'Add a source reference or enter a supporting note of up to 2,000 characters.'
            : previewRemedies[code]
        stale.value = staleSource(code)
        if (
          (!remedy && !stale.value) ||
          (cause instanceof ApiError && [401, 403, 404].includes(cause.status))
        )
          handlers.denied(cause)
        error.value = stale.value
          ? 'The source changed. Refresh current data before previewing again.'
          : remedy || 'Preview failed. Check the details and supporting sources and try again.'
      }
    } finally {
      if (active && sequence === editSequence) previewing.value = false
    }
  }
  async function save() {
    if (
      !canEdit.value ||
      props.authorityCurrent === false ||
      !preview.value ||
      !heldIntent.value ||
      stale.value ||
      saving.value
    )
      return
    const sequence = editSequence
    const intent = heldIntent.value,
      digest = preview.value.preview_digest
    saving.value = true
    error.value = ''
    try {
      const result = await callOperation<{ data: SchemaFinanceCommitOut }>(
        'finance.record.commit',
        {
          ...intent,
          preview_digest: digest,
          idempotency_key: intent.request_id,
          response_mode: 'compact',
        },
      )
      if (!active || sequence !== editSequence) return
      if (result.data.request_id !== intent.request_id || result.data.reread_result !== 'verified')
        throw new Error('Save confirmation unavailable.')
      cancelEdit()
      notice.value = 'Changes saved.'
      handlers.saved(result.data)
    } catch (e) {
      if (!active || sequence !== editSequence) return
      const code = errorCode(e)
      const rejection = rejectedSaves.get(code)
      // A refused retry cannot establish the outcome of an earlier interrupted save.
      if (!uncertain.value && rejection && e instanceof ApiError && e.status === 409) {
        revokePreview()
        error.value = rejection
        return
      }
      if (
        e instanceof ApiError &&
        ([401, 403, 404].includes(e.status) ||
          (code && !staleSource(code) && code !== 'outcome_unknown' && !rejection))
      )
        handlers.denied(e)
      // An HTTP failure alone cannot establish whether the write was applied.
      stale.value = !uncertain.value && staleSource(code)
      uncertain.value = !stale.value
      error.value = uncertain.value
        ? 'Save outcome is uncertain. Recheck this same save before making another entry.'
        : 'Save blocked or source changed. Refresh and review current facts before another save.'
    } finally {
      if (active) saving.value = false
    }
  }

  function suspend() {
    if (!saving.value && !uncertain.value) revokePreview()
  }
  onBeforeUnmount(() => {
    active = false
    editSequence++
    heldIntent.value = null
  })
  return {
    draft,
    changes: computed(() => financeRecordChanges(detail.value, heldIntent.value)),
    changed,
    editing,
    previewing,
    saving,
    error,
    notice,
    stale,
    uncertain,
    preview,
    allowed,
    canEdit,
    currentAmount,
    base,
    cancelEdit,
    beginEdit,
    invalidateDraft,
    requestPreview,
    save,
    suspend,
  }
}
