<script setup lang="ts">
import { computed, onBeforeUpdate, ref } from 'vue'
import { UiButton, UiFilterBar, UiFormField, UiInput, UiDialog, UiSelect } from '@/components/ui'
import { comparisonWindow, timeframe, type FinanceQuery } from '@/lib/finance'
import FinanceFilterEditor, {
  type FinanceFilterField,
  type FinanceFilterOptions,
} from './FinanceFilterEditor.vue'

const props = withDefaults(
  defineProps<{
    query: FinanceQuery
    disabled?: boolean
    showSearch?: boolean
    filterOptions?: FinanceFilterOptions | null
  }>(),
  { showSearch: true, filterOptions: null },
)
const emit = defineEmits<{ (e: 'apply', query: FinanceQuery): void }>()
const bar = ref<InstanceType<typeof UiFilterBar> | null>(null)
const periodOpen = ref(false),
  filterOpen = ref(false),
  reportOpen = ref(false)
const editing = ref<FinanceFilterField | null>(null)
const editorVersion = ref(0)
const search = ref(props.query.q || '')
const dates = ref({ start: props.query.start, end: props.query.end })
const periodRevision = ref(0)
const compare = ref(comparisonMode(props.query))
const periodError = ref('')
const periods = [
  { value: 'year', label: 'This year' },
  { value: 'week', label: 'This week' },
  { value: 'month', label: 'This month' },
  { value: 'quarter', label: 'This quarter' },
  { value: 'last-month', label: 'Last month' },
  { value: 'year-to-date', label: 'Year to date' },
  { value: 'all', label: 'All time' },
  { value: 'custom', label: 'Custom dates' },
]
const fields = computed<{ key: FinanceFilterField; label: string }[]>(() => [
  { key: 'kind', label: 'Record type' },
  { key: 'currency', label: 'Currency' },
  { key: 'needs_review', label: 'Needs review' },
  { key: 'q', label: 'Find records' },
  ...(props.filterOptions?.accounts.some((option) => option.label?.trim())
    ? [{ key: 'account_ref' as const, label: 'Account' }]
    : []),
  ...(props.filterOptions?.counterparties.some((option) => option.label?.trim())
    ? [{ key: 'counterparty_ref' as const, label: 'Counterparty' }]
    : []),
])
const kindLabels: Record<string, string> = {
  expense: 'Expenses',
  income: 'Income',
  bill: 'Bills',
  receipt: 'Receipts',
}
const chips = computed(() => [
  ...(props.query.q ? [{ key: 'q', label: `Search: ${props.query.q}` }] : []),
  ...(props.query.kind && props.query.kind !== 'all'
    ? [{ key: 'kind', label: `Type: ${kindLabels[props.query.kind] || props.query.kind}` }]
    : []),
  ...(props.query.currency
    ? [{ key: 'currency', label: `Currency: ${props.query.currency}` }]
    : []),
  ...(props.query.needs_review ? [{ key: 'needs_review', label: 'Needs review' }] : []),
  ...(['account_ref', 'category_ref', 'counterparty_ref', 'external_project_ref'] as const)
    .filter((key) => props.query[key])
    .map((key) => ({ key, label: referenceLabel(key) })),
])
function referenceLabel(
  key: 'account_ref' | 'category_ref' | 'counterparty_ref' | 'external_project_ref',
): string {
  const label =
    key === 'account_ref'
      ? props.filterOptions?.accounts.find(
          (option) =>
            option.value === props.query[key] || option.aliases.includes(props.query[key] || ''),
        )?.label
      : key === 'counterparty_ref'
        ? props.filterOptions?.counterparties.find((option) => option.value === props.query[key])
            ?.label
        : null
  return label?.trim()
    ? `${key === 'account_ref' ? 'Account' : 'Counterparty'}: ${label}`
    : {
        account_ref: 'Selected account',
        category_ref: 'Selected category',
        counterparty_ref: 'Selected counterparty',
        external_project_ref: 'Selected external project',
      }[key]
}
function presetFor(range: { start: string; end: string }): string {
  return (
    periods.find(
      (period) =>
        period.value !== 'custom' &&
        Object.entries(timeframe(period.value)).every(
          ([key, value]) => range[key as keyof typeof range] === value,
        ),
    )?.value || 'custom'
  )
}
const custom = ref(false)
const preset = computed(() => (custom.value ? 'custom' : presetFor(dates.value)))
const comparing = computed(() => {
  if (compare.value === 'none') return null
  try {
    return comparisonWindow(dates.value.start, dates.value.end, compare.value)
  } catch {
    return null
  }
})
const periodLabel = computed(() => {
  const selected = presetFor(props.query)
  if (selected !== 'custom') return periods.find((period) => period.value === selected)!.label
  const format = (date: string) => {
    const parsed = new Date(`${date}T12:00:00Z`)
    return Number.isFinite(parsed.getTime())
      ? new Intl.DateTimeFormat('en', {
          month: 'short',
          day: 'numeric',
          year: 'numeric',
          timeZone: 'UTC',
        }).format(parsed)
      : 'Choose dates'
  }
  return `${format(props.query.start)} – ${format(props.query.end)}`
})
function comparisonMode(query: FinanceQuery): string {
  if (!query.comparison) return 'none'
  for (const mode of ['period', 'year']) {
    try {
      const range = comparisonWindow(query.start, query.end, mode)
      if (range?.start === query.comparison.start && range?.end === query.comparison.end)
        return mode
    } catch {
      /* Invalid incoming dates remain correctable in the period editor. */
    }
  }
  return 'none'
}
function closeOthers(): void {
  bar.value?.closeEditor()
  periodOpen.value = false
  filterOpen.value = false
  reportOpen.value = false
}
function openFilters() {
  closeOthers()
  editing.value = null
  filterOpen.value = true
}
function openReportOptions() {
  closeOthers()
  editorVersion.value++
  reportOpen.value = true
}
function openPeriod(): void {
  closeOthers()
  dates.value = { start: props.query.start, end: props.query.end }
  compare.value = comparisonMode(props.query)
  periodError.value = ''
  custom.value = false
  periodOpen.value = true
}
function setPreset(value: string | number | null): void {
  custom.value = value === 'custom'
  if (custom.value) return
  // An explicit preset replaces both edits, even if it shares an endpoint.
  periodRevision.value++
  periodError.value = ''
  dates.value = timeframe(String(value))
  if (value === 'all') compare.value = 'none'
}
function applyPeriod(): void {
  if (props.disabled) return
  periodError.value = ''
  try {
    for (const value of [dates.value.start, dates.value.end]) {
      const date = new Date(`${value}T12:00:00Z`)
      if (
        !/^\d{4}-\d{2}-\d{2}$/.test(value) ||
        value < '0001-01-01' ||
        value > '9999-12-31' ||
        !Number.isFinite(date.getTime()) ||
        date.toISOString().slice(0, 10) !== value
      )
        throw new Error('Choose valid dates.')
    }
    if (dates.value.start > dates.value.end) throw new Error('Start must precede end.')
    applyChanges({
      ...dates.value,
      comparison:
        preset.value === 'all'
          ? null
          : comparisonWindow(dates.value.start, dates.value.end, compare.value),
    })
  } catch (error) {
    periodError.value = error instanceof Error ? error.message : 'Choose valid dates.'
  }
}
function applyChanges(changes: Partial<FinanceQuery>): void {
  if (props.disabled) return
  emit('apply', { ...props.query, ...changes, offset: 0 })
  closeOthers()
}
function startEditor(key: string): void {
  periodOpen.value = false
  filterOpen.value = false
  reportOpen.value = false
  editing.value = key as FinanceFilterField
  editorVersion.value += 1
}
function selectField(field: FinanceFilterField): void {
  editing.value = field
  editorVersion.value += 1
}
function remove(key: string): void {
  if (key === 'kind') applyChanges({ kind: 'all' as FinanceQuery['kind'] })
  else if (key === 'needs_review') applyChanges({ needs_review: false })
  else if (key === 'external_project_ref')
    applyChanges({ external_project_ref: null, scope: 'business' as FinanceQuery['scope'] })
  else applyChanges({ [key]: null })
}
function clear(): void {
  // Clearing population filters preserves the chosen dates, comparison and reporting options.
  applyChanges({
    q: null,
    kind: 'all' as FinanceQuery['kind'],
    currency: null,
    needs_review: false,
    account_ref: null,
    category_ref: null,
    counterparty_ref: null,
    external_project_ref: null,
    scope: 'business' as FinanceQuery['scope'],
  })
  search.value = ''
}
let appliedQuery = JSON.stringify(props.query)
onBeforeUpdate(() => {
  const next = JSON.stringify(props.query)
  if (next !== appliedQuery) {
    appliedQuery = next
    search.value = props.query.q || ''
    closeOthers()
  }
})

defineExpose({ openPeriod })
</script>

<template>
  <div class="finance-filters">
    <div class="finance-toolbar">
      <form
        v-if="showSearch"
        class="finance-search flex items-center gap-1.5"
        aria-label="Search Finance records"
        @submit.prevent="applyChanges({ q: search.trim() || null })"
      >
        <UiFormField
          label="Find records"
          hide-label
          class="min-w-0 flex-1"
        >
          <UiInput
            v-model="search"
            type="search"
            placeholder="Find invoice, vendor or source"
            :disabled="disabled"
            data-test="finance-search"
          />
        </UiFormField>
        <UiButton
          type="submit"
          icon-only
          icon-left="arrow-right"
          aria-label="Search"
          :disabled="disabled"
        >
          <span class="sr-only">Search</span>
        </UiButton>
      </form>
      <UiButton
        icon-left="calendar"
        icon-right="chevron-down"
        class="finance-period"
        :title="periodLabel"
        :disabled="disabled"
        :aria-expanded="periodOpen"
        data-test="finance-period"
        @click="openPeriod"
      >
        {{ periodLabel }}
      </UiButton>
      <UiButton
        icon-left="filter"
        :disabled="disabled"
        :aria-expanded="filterOpen"
        @click="openFilters"
      >
        Filters
      </UiButton>
      <UiButton
        icon-left="settings"
        :disabled="disabled"
        :aria-expanded="reportOpen"
        @click="openReportOptions"
      >
        Report options
      </UiButton>
      <span class="finance-caption text-sm text-fg-muted">{{ query.recognition_basis }} · {{ query.date_basis }} · {{ query.timezone }}</span>
    </div>
    <UiFilterBar
      v-if="chips.length"
      ref="bar"
      no-search
      class="finance-filter-bar"
      aria-label="Finance filters"
      :editable-active="chips"
      chip-editor-label="Edit Finance filter"
      :disabled="disabled"
      @edit="startEditor"
      @remove="remove"
    >
      <template #editor>
        <FinanceFilterEditor
          v-if="editing"
          :key="`${editing}-${editorVersion}`"
          :field="editing"
          :query="query"
          :disabled="disabled"
          :filter-options="filterOptions"
          @apply="applyChanges"
        />
      </template>
      <template #right>
        <UiButton
          variant="ghost"
          size="sm"
          :disabled="disabled"
          title="Keep period and report options"
          @click="clear"
        >
          Clear filters
        </UiButton>
      </template>
    </UiFilterBar>
    <UiDialog
      v-model="periodOpen"
      title="Period and comparison"
      size="md"
    >
      <form
        class="grid gap-4"
        aria-label="Finance period"
        @submit.prevent="applyPeriod"
      >
        <UiFormField label="Period">
          <UiSelect
            :model-value="preset"
            :options="periods"
            :disabled="disabled"
            @update:model-value="setPreset"
          />
        </UiFormField>
        <div
          :key="periodRevision"
          class="period-dates grid min-[490px]:grid-cols-2 items-start gap-x-3"
        >
          <UiFormField
            label="From"
            :error="periodError"
          >
            <UiInput
              v-model="dates.start"
              type="date"
              min="0001-01-01"
              max="9999-12-31"
              :disabled="disabled"
              data-test="filter-start"
            />
          </UiFormField>
          <UiFormField label="Through">
            <UiInput
              v-model="dates.end"
              type="date"
              min="0001-01-01"
              max="9999-12-31"
              :disabled="disabled"
              data-test="filter-end"
            />
          </UiFormField>
        </div>
        <UiFormField label="Compare with">
          <UiSelect
            v-model="compare"
            :disabled="disabled || preset === 'all'"
            :options="[
              { value: 'none', label: 'No comparison' },
              { value: 'period', label: 'Previous period' },
              { value: 'year', label: 'Previous year' },
            ]"
          />
        </UiFormField>
        <p
          v-if="comparing"
          class="text-sm text-fg-muted"
        >
          Compare with {{ comparing.start }} – {{ comparing.end }}.
          <template v-if="comparing.clamped">
            The previous year ends this month on February 28.
          </template>
        </p>
        <div class="flex flex-wrap justify-end gap-2">
          <UiButton
            variant="ghost"
            @click="periodOpen = false"
          >
            Cancel
          </UiButton>
          <UiButton
            variant="primary"
            type="submit"
            :disabled="disabled"
            data-test="apply-finance-period"
          >
            Apply period
          </UiButton>
        </div>
      </form>
    </UiDialog>
    <UiDialog
      v-model="filterOpen"
      title="Filter records"
      size="md"
    >
      <template v-if="editing">
        <UiButton
          size="sm"
          variant="ghost"
          icon-left="chevron-left"
          @click="editing = null"
        >
          Filter by
        </UiButton>
        <FinanceFilterEditor
          :key="`${editing}-${editorVersion}`"
          :field="editing"
          :query="query"
          :disabled="disabled"
          :filter-options="filterOptions"
          @apply="applyChanges"
        />
      </template>
      <div
        v-else
        class="grid p-1"
      >
        <p class="px-2 py-1 text-xs text-fg-muted">
          Filter by
        </p>
        <UiButton
          v-for="field in fields"
          :key="field.key"
          variant="ghost"
          size="sm"
          align="start"
          @click="selectField(field.key)"
        >
          {{ field.label }}
        </UiButton>
      </div>

      <template #footer>
        <UiButton
          variant="ghost"
          @click="filterOpen = false"
        >
          Cancel
        </UiButton>
      </template>
    </UiDialog>
    <UiDialog
      v-model="reportOpen"
      title="Report options"
      size="md"
    >
      <FinanceFilterEditor
        :key="editorVersion"
        field="report"
        :query="query"
        :disabled="disabled"
        @apply="applyChanges"
        @close="reportOpen = false"
      />
    </UiDialog>
  </div>
</template>

<style scoped>
.finance-filters {
  container-type: inline-size;
  display: grid;
  gap: 10px;
  min-width: 0;
  grid-template-columns: minmax(0, 1fr);
}
.period-dates :deep(.ui-form-field__body) {
  min-height: 62px;
}
.finance-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.finance-toolbar > :deep(.ui-button:not(:hover)) {
  background: var(--panel);
}
.finance-caption {
  margin-left: auto;
  overflow-wrap: anywhere;
}
.finance-caption::first-letter {
  text-transform: uppercase;
}
.finance-period {
  max-width: min(100%, 310px);
}
.finance-period :deep(.ui-button__label) {
  overflow: hidden;
  text-overflow: ellipsis;
}
.finance-search {
  min-width: min(100%, 235px);
  flex: 1;
  max-width: 330px;
}
@container (max-width: 880px) {
  .finance-caption {
    margin-left: 0;
  }
  .finance-search {
    max-width: none;
  }
}
@container (max-width: 565px) {
  .finance-search,
  .finance-caption {
    flex-basis: 100%;
  }
  .finance-toolbar {
    gap: 7px;
  }
  .finance-toolbar > :deep(.ui-button) {
    padding-inline: 9px;
    font-size: 13px;
  }
}
</style>
