<script setup lang="ts">
import { computed } from 'vue'
import type { SchemaFinanceProjectionOut } from '@/api'
import DataTable from '@/components/DataTable.vue'
import type { DataTableColumn, DataTableSortDir } from '@/components/types'
import { UiButton, UiEmptyState, UiSectionHeader } from '@/components/ui'
import {
  documentSummaryText,
  formatMoney,
  object,
  text,
  type FinanceQuery,
} from '@/lib/finance'
import { financeRecordLabel } from './reportingReadiness'

type DisplayRow = SchemaFinanceProjectionOut['rows'][number] & {
  id: string
  invoice_status: string
  receipt_status: string
}

const props = defineProps<{
  active: boolean
  projection: SchemaFinanceProjectionOut
  query: FinanceQuery
  includedRefs: string[]
  recordRef: string | null
  currentAuthority: boolean
  canCorrect: boolean
}>()

const emit = defineEmits<{
  inspect: [recordRef: string, row?: Record<string, unknown>]
  create: []
  queryChange: [nextQuery: FinanceQuery]
}>()

const rows = computed<DisplayRow[]>(() =>
  (props.projection.rows ?? []).map((row) => ({
    ...row,
    id: text(row.record_ref),
    invoice_status: documentSummaryText(object(row.document_summary).invoice),
    receipt_status: documentSummaryText(object(row.document_summary).receipt),
  })),
)

const columns: DataTableColumn<DisplayRow>[] = [
  {
    key: 'date',
    label: 'Date',
    sortable: true,
    cellClass: 'whitespace-nowrap',
    format: (value) => text(value) || 'Undated',
  },
  {
    key: 'counterparty',
    label: 'Vendor or customer',
    format: (value) => text(value) || 'Not supplied',
  },
  { key: 'kind', label: 'Type', cellClass: 'whitespace-nowrap' },
  {
    key: 'amount',
    label: 'Amount',
    sortable: true,
    cellClass: 'whitespace-nowrap',
    format: formatMoney,
  },
  { key: 'invoice_status', label: 'Invoice', cellClass: 'whitespace-nowrap' },
  { key: 'receipt_status', label: 'Receipt', cellClass: 'whitespace-nowrap' },
  { key: 'needs_review', label: 'Review', format: (value) => (value ? 'Needs review' : '—') },
]

const pageRange = computed(() => {
  const total = Number(props.projection.page.total ?? 0)
  const offset = Number(props.projection.page.offset ?? 0)
  return `${total ? offset + 1 : 0}–${Math.min(offset + rows.value.length, total)} of ${total} ${total === 1 ? 'record' : 'records'}`
})

function handleSort(key: string, dir: DataTableSortDir) {
  emit('queryChange', {
    ...props.query,
    sort: (key === 'amount' ? 'amount' : 'date') as FinanceQuery['sort'],
    descending: dir === 'desc',
    offset: 0,
  })
}

function previousPage() {
  emit('queryChange', {
    ...props.query,
    offset: Math.max(0, (props.query.offset || 0) - (props.query.limit || 50)),
  })
}

function nextPage() {
  emit('queryChange', {
    ...props.query,
    offset: (props.query.offset || 0) + (props.query.limit || 50),
  })
}
</script>

<template>
  <details
    v-if="active && projection.undated_or_period_only.length"
    class="text-sm"
  >
    <summary class="focus-ring cursor-pointer font-medium">
      {{ projection.undated_or_period_only.length }} records need a date
    </summary>
    <p class="my-2 text-fg-muted">
      Add a date to include these records in period totals.
    </p>
    <UiButton
      v-for="refValue in projection.undated_or_period_only"
      :key="refValue"
      size="sm"
      variant="ghost"
      @click="emit('inspect', refValue)"
    >
      {{ financeRecordLabel(projection, refValue) }}
    </UiButton>
  </details>
  <section
    v-if="includedRefs.length"
    class="space-y-2"
  >
    <h3 class="t-h3">
      Included records
    </h3>
    <UiButton
      v-for="refValue in includedRefs"
      :key="refValue"
      size="sm"
      variant="ghost"
      @click="
        emit(
          'inspect',
          refValue,
          projection.rows.find((row) => row.record_ref === refValue),
        )
      "
    >
      {{ financeRecordLabel(projection, refValue) }}
    </UiButton>
  </section>
  <section
    v-if="active"
    class="space-y-3"
  >
    <UiSectionHeader
      title="Expenses & income"
      :description="`${projection.page.total} ${Number(projection.page.total) === 1 ? 'record' : 'records'}`"
    >
      <template #actions>
        <UiButton
          variant="primary"
          :disabled="!currentAuthority || !canCorrect"
          @click="emit('create')"
        >
          New expense or income
        </UiButton>
      </template>
    </UiSectionHeader>
    <UiEmptyState
      v-if="!rows.length"
      icon="file"
      title="No expenses or income in this selection"
      description="Try another period or add your first expense or income."
    />
    <DataTable
      v-else
      :items="rows"
      :columns="columns"
      interactive
      aria-label="Finance records"
      max-height="440px"
      :selected-id="recordRef"
      :sort-key="query.sort"
      :sort-dir="query.descending ? 'desc' : 'asc'"
      @row-click="emit('inspect', text($event.record_ref), $event)"
      @sort="handleSort"
    />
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
      <div class="flex gap-2">
        <UiButton
          :disabled="!currentAuthority || !query.offset"
          @click="previousPage"
        >
          Previous page
        </UiButton>
        <UiButton
          :disabled="!currentAuthority || !projection.page.has_more"
          @click="nextPage"
        >
          Next page
        </UiButton>
      </div>
    </div>
  </section>
</template>
