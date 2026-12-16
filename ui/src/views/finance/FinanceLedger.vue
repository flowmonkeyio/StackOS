<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SchemaFinanceProjectionOut } from '@/api'
import DataTable from '@/components/DataTable.vue'
import type { DataTableColumn } from '@/components/types'
import { UiBadge, UiButton, UiEmptyState } from '@/components/ui'
import { documentSummaryText, formatMoney, object, text, type FinanceQuery } from '@/lib/finance'
import { financeRecordLabel } from './reportingReadiness'

const props = defineProps<{
  projection: SchemaFinanceProjectionOut
  query: FinanceQuery
  currentAuthority: boolean
  recordRef: string | null
  readOnly: boolean
}>()
const emit = defineEmits<{
  inspect: [ref: string, row?: Record<string, unknown>]
  apply: [query: FinanceQuery]
  period: []
}>()
type DisplayRow = SchemaFinanceProjectionOut['rows'][number] & {
  id: string
  invoice_status: string
  receipt_status: string
}
const rows = computed<DisplayRow[]>(() =>
  (props.projection.rows ?? []).map((row) => ({
    ...row,
    id: text(row.record_ref),
    invoice_status: documentSummaryText(object(row.document_summary).invoice),
    receipt_status: documentSummaryText(object(row.document_summary).receipt),
  })),
)
const columns: DataTableColumn<(typeof rows.value)[number]>[] = [
  {
    key: 'date',
    label: 'Date',
    sortable: true,
    cellClass: 'md:whitespace-nowrap',
    format: (value) => text(value) || 'Undated',
  },
  {
    key: 'counterparty',
    label: 'Vendor or customer',
    format: (value) => text(value) || 'Not supplied',
  },
  { key: 'kind', label: 'Type', cellClass: 'md:whitespace-nowrap' },
  {
    key: 'amount',
    label: 'Amount',
    sortable: true,
    cellClass: 'md:whitespace-nowrap',
    format: formatMoney,
  },
  { key: 'invoice_status', label: 'Invoice', cellClass: 'md:whitespace-nowrap' },
  { key: 'receipt_status', label: 'Receipt', cellClass: 'md:whitespace-nowrap' },
  { key: 'needs_review', label: 'Review', format: (value) => (value ? 'Needs review' : '—') },
]
const pageRange = computed(() => {
  const total = Number(props.projection.page.total)
  if (!Number.isSafeInteger(total)) return 'Record count unavailable'
  const offset = Number(props.projection.page.offset ?? 0)
  if (!rows.value.length) return `0 shown of ${total} records`
  return `${total ? offset + 1 : 0}–${Math.min(offset + rows.value.length, total)} of ${total} ${total === 1 ? 'record' : 'records'}`
})

const ledger = ref<HTMLElement | null>(null)
function tableFrame() {
  return ledger.value?.querySelector('table')?.parentElement
}
function scrollPosition() {
  const frame = tableFrame()
  return frame ? { scrollTop: frame.scrollTop, scrollLeft: frame.scrollLeft } : undefined
}
function focusRecord(
  recordRef: string | null,
  changed: string[],
  position?: ReturnType<typeof scrollPosition>,
) {
  const frame = tableFrame()
  if (frame && position) Object.assign(frame, position)

  // A correction replaces the original ID. The verified receipt may also
  // reference decisions and sources, so only select an unambiguous ledger row.
  const replacements = rows.value.filter((row) => changed.includes(row.id))
  const target = rows.value.some((row) => row.id === recordRef)
    ? recordRef
    : replacements.length === 1
      ? replacements[0]?.id
      : null
  if (target) {
    for (const cell of ledger.value?.querySelectorAll<HTMLElement>('[data-record]') ?? []) {
      if (cell.dataset.record !== target) continue
      const opener = cell.closest<HTMLElement>('tr[tabindex], article[tabindex]')
      if (!opener) continue
      opener.focus({ preventScroll: true })
      if (document.activeElement === opener) return
    }
  }
  ledger.value?.querySelector('h2')?.focus({ preventScroll: true })
}
defineExpose({ focusRecord, scrollPosition })
</script>

<template>
  <section
    ref="ledger"
    class="ledger min-w-0 space-y-4"
  >
    <header class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-2">
        <h2
          class="t-h2"
          tabindex="-1"
        >
          Expenses &amp; income
        </h2>
        <UiBadge v-if="typeof projection.page.total === 'number'">
          {{ projection.page.total }} {{ projection.page.total === 1 ? 'record' : 'records' }}
        </UiBadge>
      </div>
      <span class="text-sm text-fg-muted tabular-nums">{{ query.start }} – {{ query.end }}</span>
    </header>
    <p
      v-if="readOnly"
      class="text-fg-muted"
    >
      Inspection only. Ask your finance agent for corrections.
    </p>
    <details
      v-if="projection.undated_or_period_only.length"
      class="rounded-xl bg-bg-surface-alt px-4 py-3"
    >
      <summary class="focus-ring cursor-pointer font-medium text-warning-fg">
        {{ projection.undated_or_period_only.length }}
        {{ projection.undated_or_period_only.length === 1 ? 'record needs' : 'records need' }} a
        date
      </summary>
      <p class="my-2 text-sm text-fg-muted">
        Add a date to include these records in period totals.
      </p>
      <div class="flex flex-wrap gap-1">
        <UiButton
          v-for="refValue in projection.undated_or_period_only"
          :key="refValue"
          :disabled="!currentAuthority"
          size="sm"
          variant="ghost"
          @click="emit('inspect', refValue)"
        >
          {{ financeRecordLabel(projection, refValue) }}
        </UiButton>
      </div>
    </details>
    <UiEmptyState
      v-if="!rows.length"
      icon="file"
      title="No expenses or income in this selection"
      :description="
        query.offset
          ? 'Return to an earlier page to see the remaining records.'
          : 'Check the filters or choose a different period.'
      "
    >
      <template #actions>
        <UiButton
          :disabled="!currentAuthority"
          @click="emit('period')"
        >
          Choose period
        </UiButton>
      </template>
    </UiEmptyState>
    <DataTable
      v-if="rows.length"
      :items="rows"
      :columns="columns"
      :interactive="currentAuthority"
      aria-label="Finance records"
      max-height="440px"
      :selected-id="recordRef"
      :sort-key="query.sort"
      :sort-dir="query.descending ? 'desc' : 'asc'"
      @row-click="emit('inspect', text($event.record_ref), $event)"
      @sort="
        (key, dir) =>
          emit('apply', {
            ...query,
            sort: (key === 'amount' ? 'amount' : 'date') as FinanceQuery['sort'],
            descending: dir === 'desc',
            offset: 0,
          })
      "
    >
      <template #cell:counterparty="{ row }">
        <span
          class="ledger-party"
          :data-record="row.id"
        >
          <span
            v-if="text(row.counterparty)"
            class="ledger-mark"
            aria-hidden="true"
          >{{
            Array.from(text(row.counterparty))[0]?.toUpperCase()
          }}</span>
          <span>{{ text(row.counterparty) || 'Not supplied' }}</span>
        </span>
      </template>
      <template #cell:amount="{ row }">
        <strong class="font-medium tabular-nums">{{ formatMoney(row.amount) }}</strong>
      </template>
      <template #cell:needs_review="{ row }">
        <UiBadge
          v-if="row.needs_review"
          tone="warning"
        >
          Needs review
        </UiBadge>
        <span v-else>—</span>
      </template>
    </DataTable>
    <div
      v-if="Number(projection.page.total) > 0 || query.offset"
      class="flex flex-wrap items-center justify-between gap-2"
    >
      <p
        class="text-sm text-fg-muted"
        role="status"
      >
        {{ pageRange }}
      </p>
      <div class="flex flex-wrap gap-2">
        <UiButton
          size="sm"
          :disabled="!currentAuthority || !query.offset"
          @click="
            emit('apply', {
              ...query,
              offset: Math.max(0, (query.offset || 0) - (query.limit || 50)),
            })
          "
        >
          Previous page
        </UiButton><UiButton
          size="sm"
          :disabled="!currentAuthority || !projection.page.has_more"
          @click="emit('apply', { ...query, offset: (query.offset || 0) + (query.limit || 50) })"
        >
          Next page
        </UiButton>
      </div>
    </div>
  </section>
</template>

<style scoped>
.ledger {
  background: var(--panel);
  border-radius: var(--radius);
  padding: var(--inset);
  container-type: inline-size;
  overflow-wrap: anywhere;
}
.ledger :deep(.cs-datatable-wrapper > div:first-child) {
  border: 1px solid var(--line);
  border-radius: 14px;
}
.ledger :deep(.cs-datatable-wrapper article) {
  padding-inline: 6px;
  border-top: 1px solid var(--line);
  border-radius: 0;
}
.ledger :deep(table) {
  font-variant-numeric: tabular-nums;
}
.ledger :deep(th),
.ledger :deep(td) {
  padding: 13px 14px;
  font-size: 14px;
}
.ledger :deep(td:nth-child(4)),
.ledger :deep(th:nth-child(4)) {
  text-align: right;
}
.ledger-party {
  display: inline-flex;
  gap: 9px;
  align-items: center;
  white-space: normal;
  min-width: 9ch;
}
.ledger-mark {
  display: grid;
  place-items: center;
  flex: none;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  font-weight: 550;
  color: var(--text);
  background: var(--hover);
}
@container (max-width: 940px) {
  .ledger :deep(th),
  .ledger :deep(td) {
    padding-inline: 9px;
    font-size: 13px;
  }
  .ledger-mark {
    display: none;
  }
}
</style>
