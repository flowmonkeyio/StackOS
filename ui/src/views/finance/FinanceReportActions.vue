<script setup lang="ts">
import { ref } from 'vue'
import { UiButton, UiDialog, UiRadioGroup } from '@/components/ui'
import type { FinanceFormat } from './useFinanceReport'

const props = defineProps<{ allowed: boolean; busy: boolean; period: string; basis: string }>()
const emit = defineEmits<{ render: [format: FinanceFormat] }>()
const exporting = ref(false)
const format = ref<FinanceFormat>('markdown')
const formats = [
  {
    value: 'markdown',
    label: 'Markdown',
    description: 'Readable report with headings and tables.',
  },
  { value: 'csv', label: 'CSV', description: 'Formula-safe totals for a spreadsheet.' },
  { value: 'json', label: 'JSON', description: 'Structured totals with the report window.' },
]
function prepare() {
  if (!props.allowed || props.busy) return
  exporting.value = false
  emit('render', format.value)
}
</script>

<template>
  <UiButton
    :disabled="!allowed || busy"
    @click="emit('render', 'markdown')"
  >
    View report
  </UiButton>
  <UiButton
    data-test="export-finance"
    icon-left="save"
    variant="primary"
    :loading="busy"
    :disabled="!allowed || busy"
    @click="exporting = true"
  >
    Export
  </UiButton>
  <UiDialog
    v-if="allowed"
    v-model="exporting"
    title="Export report"
    :description="`${period} · ${basis} basis`"
  >
    <UiRadioGroup
      v-model="format"
      name="finance-format"
      aria-label="File format"
      variant="card"
      :options="formats"
    />
    <p class="mt-4 text-sm text-fg-muted">
      Download the private file from Reports once it’s ready.
    </p>
    <template #footer>
      <UiButton
        variant="ghost"
        @click="exporting = false"
      >
        Cancel
      </UiButton>
      <UiButton
        variant="primary"
        :disabled="busy"
        @click="prepare"
      >
        Prepare {{ formats.find((row) => row.value === format)?.label }}
      </UiButton>
    </template>
  </UiDialog>
</template>
