import type { SchemaFinanceRecordOut } from '@/api'
import { formatMoney, object, refs, text } from '@/lib/finance'

export type FinanceRecordChange = {
  id: string
  field: string
  current: string
  proposed: string
}

const labels: Record<string, string> = {
  date: 'Date',
  merchant: 'Vendor',
  business_purpose: 'Business purpose',
  account_ref: 'Account',
  external_project_ref: 'Project',
  category: 'Category',
  amount: 'Amount',
  treatment: 'Treatment',
  economic_event_ref: 'Transaction identity',
  component_ref: 'Component identity',
  recognition_basis: 'Recognition basis',
  date_basis: 'Date basis',
  currency_exponent: 'Reporting decimal places',
  source_refs: 'Reporting sources',
  policy_ref: 'Policy',
  related_event_ref: 'Related event',
  counterparty_ref: 'Counterparty reference',
  counterparty_label: 'Counterparty',
}

function show(value: unknown): string {
  if (Array.isArray(value)) return refs(value).join('\n') || '—'
  if (typeof value === 'number') return String(value)
  return text(value) || '—'
}

// Preview.diff contains only action, target and fields. Inspect the complete held
// commit intent for the proposed facts and evidence, including the attestation.
export function financeRecordChanges(
  detail: SchemaFinanceRecordOut | null,
  intent: Record<string, unknown> | null,
): FinanceRecordChange[] {
  if (!intent) return []
  const record = detail?.record ?? {}
  const rows: FinanceRecordChange[] = []
  function add(field: string, current: unknown, proposed: unknown) {
    rows.push({ id: field, field, current: show(current), proposed: show(proposed) })
  }
  for (const [key, value] of Object.entries(object(intent.fields))) {
    if (key === 'amount') {
      const amount = detail?.amount ?? { ...object(record.amount), exponent: null }
      add('Amount', formatMoney(amount), formatMoney(value))
      add('Decimal places', amount.exponent ?? 'Unconfirmed', object(value).exponent)
    } else if (key === 'category') {
      const category = (row: unknown) => text(object(row).category_ref) || text(object(row).state)
      add('Category', category(record.category), category(value))
    } else if (key === 'reporting') {
      for (const [name, proposed] of Object.entries(object(value)))
        add(labels[name] || name.replaceAll('_', ' '), detail?.reporting?.[name], proposed)
    } else {
      const current = key === 'date' ? record.business_date || record.date : record[key]
      add(labels[key] || key.replaceAll('_', ' '), current, value)
    }
  }
  add('Source references', detail?.source_refs, intent.source_refs)
  if (intent.attestation) add('Supporting note', null, intent.attestation)
  add('Reason', null, intent.reason)
  return rows
}
