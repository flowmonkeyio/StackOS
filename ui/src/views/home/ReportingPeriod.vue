<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue'
import { UiButton, UiDialog, UiFormField, UiInput, UiSegmentedControl, UiSelect } from '@/components/ui'
import type { AgentStatsFilters } from '@/lib/agentActivity'
import { validUsageRange } from './useAgentStats'
import { periodOptions, periodStart, periodValue } from './usageViewModel'

const props = defineProps<{
  filters: AgentStatsFilters
  visibility?: string
  scopes: { key: string; label: string }[]
}>()
const emit = defineEmits<{ apply: [dates: Partial<AgentStatsFilters>, visibility: string] }>()
const form = ref<HTMLFormElement>()
const id = useId()
const editing = ref(false)
const draft = ref({ ...props.filters })
const scope = ref('')
const period = ref('')
const revision = ref(0)
const valid = computed(() => validUsageRange(draft.value))
function open() {
  draft.value = { ...props.filters }
  scope.value = props.visibility ?? ''
  period.value = periodValue(props.filters.start_date, props.filters.end_date)
  editing.value = true
}
function select(value: string | number | null) {
  period.value = String(value)
  const start = periodStart(draft.value.end_date, period.value)
  if (start) {
    draft.value.start_date = start
    revision.value++
  } else void nextTick(() => form.value?.querySelector('input')?.focus())
}
function apply() {
  if (!valid.value || !editing.value || !form.value?.reportValidity()) return
  editing.value = false
  emit('apply', { start_date: draft.value.start_date, end_date: draft.value.end_date }, scope.value)
}
defineExpose({ open })
</script>

<template>
  <UiDialog
    v-model="editing"
    title="Reporting period"
    size="sm"
  >
    <form
      :id="id"
      ref="form"
      class="grid gap-3"
      @submit.prevent="apply"
    >
      <div
        v-if="visibility"
        class="grid gap-2"
      >
        <span>Projects</span>
        <UiSegmentedControl
          :model-value="scope"
          :options="scopes"
          label="Projects"
          @update:model-value="scope = String($event)"
        />
      </div>
      <UiFormField label="Period">
        <UiSelect
          :model-value="period"
          :options="periodOptions(draft.end_date)"
          @update:model-value="select"
        />
      </UiFormField>
      <div
        :key="revision"
        class="dates"
      >
        <UiFormField
          label="From"
          help="MM/DD/YYYY"
        >
          <UiInput
            type="date"
            :model-value="draft.start_date"
            required
            @change="draft.start_date = String($event ?? ''); period = 'custom'"
          />
        </UiFormField>
        <UiFormField
          label="Through"
          help="MM/DD/YYYY"
        >
          <UiInput
            type="date"
            :model-value="draft.end_date"
            required
            @change="draft.end_date = String($event ?? ''); period = 'custom'"
          />
        </UiFormField>
      </div>
      <p
        :role="valid ? undefined : 'alert'"
        class="text-xs"
        :class="valid ? 'text-fg-muted' : 'text-danger-fg'"
      >
        Choose an ordered date range of up to 366 days.
      </p>
      <p class="text-sm text-fg-muted">
        Dates apply to Usage and delivery activity. Tasks and allowances stay current.
      </p>
    </form>
    <template #footer>
      <UiButton
        variant="ghost"
        @click="editing = false"
      >
        Cancel
      </UiButton>
      <UiButton
        type="submit"
        :form="id"
        variant="primary"
        :disabled="!valid"
      >
        Apply dates
      </UiButton>
    </template>
  </UiDialog>
</template>

<style scoped>
.dates { display: grid; gap: 10px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 158px), 1fr)); }
</style>
