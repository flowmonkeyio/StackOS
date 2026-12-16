<script setup lang="ts">
import type { SchemaFinancePreviewOut } from '@/api'
import {
  UiCallout,
  UiDescriptionList,
  UiFormField,
  UiInput,
  UiSelect,
  UiTextarea,
} from '@/components/ui'
import { formatMoney, object, text } from '@/lib/finance'
import type { FinanceRecordDraft } from './useFinanceRecordEditor'

defineProps<{
  recordRef: string | null
  allowed: string[]
  formId: string
  error: string
  saving: boolean
  uncertain: boolean
  preview: SchemaFinancePreviewOut | null
}>()
const draft = defineModel<FinanceRecordDraft>({ required: true })
const emit = defineEmits<{
  (e: 'change' | 'preview'): void
}>()
</script>

<template>
  <form
    :id="formId"
    class="space-y-4 [overflow-wrap:anywhere]"
    @submit.prevent="emit('preview')"
  >
    <UiCallout
      v-if="error"
      variant="danger"
      role="alert"
      tabindex="-1"
    >
      {{ error }}
    </UiCallout>
    <fieldset
      v-if="!preview"
      :disabled="saving || uncertain"
      class="space-y-4"
    >
      <div class="grid grid-cols-1 gap-4 min-[360px]:grid-cols-2">
        <UiFormField
          v-if="allowed.includes('date') || allowed.includes('business_date')"
          label="Date"
          required
        >
          <UiInput
            v-model="draft.date"
            data-test="date"
            type="date"
            min="0001-01-01"
            max="9999-12-31"
            :disabled="saving || uncertain"
            @input="emit('change')"
            @update:model-value="emit('change')"
          />
        </UiFormField>
        <UiFormField
          v-if="allowed.includes('merchant')"
          label="Vendor"
        >
          <UiInput
            v-model="draft.merchant"
            @update:model-value="emit('change')"
          />
        </UiFormField>
        <UiFormField
          v-if="allowed.includes('amount')"
          label="Amount"
          :help="
            recordRef === null
              ? 'Enter the amount in the selected currency.'
              : 'Leave unchanged to keep the recorded amount.'
          "
        >
          <UiInput
            v-model="draft.amount"
            inputmode="decimal"
            data-test="amount"
            placeholder="0.00"
            @update:model-value="emit('change')"
          />
        </UiFormField>
        <UiFormField
          v-if="allowed.includes('amount')"
          label="Currency"
        >
          <UiInput
            v-model="draft.currency"
            maxlength="3"
            @update:model-value="emit('change')"
          />
        </UiFormField>
      </div>
      <details class="space-y-3">
        <summary class="focus-ring cursor-pointer text-sm">
          Additional fields
        </summary>
        <div class="mt-3 grid grid-cols-1 min-[420px]:grid-cols-2 gap-4">
          <UiFormField
            v-if="allowed.includes('amount')"
            label="Currency decimal places"
            :help="
              draft.precision
                ? 'Explicit precision for this entry; currencies remain separate.'
                : 'Source precision unavailable. Confirm it to change the amount.'
            "
          >
            <UiInput
              v-model="draft.precision"
              inputmode="numeric"
              maxlength="1"
              @update:model-value="emit('change')"
            />
          </UiFormField>
          <UiFormField
            v-if="allowed.includes('category')"
            label="Category"
            help="Use an existing category. Leave blank if unknown."
          >
            <UiInput
              v-model="draft.category"
              @update:model-value="emit('change')"
            />
          </UiFormField>
          <UiFormField
            v-if="allowed.includes('account_ref')"
            label="Account"
          >
            <UiInput
              v-model="draft.account"
              @update:model-value="emit('change')"
            />
          </UiFormField>
          <UiFormField
            v-if="allowed.includes('external_project_ref')"
            label="Project"
            help="Leave shared or company-wide costs unassigned."
          >
            <UiInput
              v-model="draft.project"
              @update:model-value="emit('change')"
            />
          </UiFormField>
        </div>
      </details>
      <UiFormField
        v-if="allowed.includes('business_purpose')"
        label="Business purpose"
      >
        <UiTextarea
          v-model="draft.purpose"
          @update:model-value="emit('change')"
        />
      </UiFormField>
      <details class="space-y-3">
        <summary class="focus-ring cursor-pointer text-sm">
          Supporting sources
        </summary>
        <UiFormField
          class="mt-3"
          label="Source references"
          help="Existing supporting evidence, one reference per line."
        >
          <UiTextarea
            v-model="draft.sources"
            @update:model-value="emit('change')"
          />
        </UiFormField>
      </details>
      <UiFormField
        v-if="recordRef === null"
        label="Supporting note"
        help="Explain how you know this amount if there is no supporting document."
      >
        <UiTextarea
          v-model="draft.attestation"
          @update:model-value="emit('change')"
        />
      </UiFormField>
      <details
        v-if="allowed.includes('reporting')"
        class="space-y-3"
      >
        <summary class="focus-ring cursor-pointer text-sm">
          Reporting options
        </summary>
        <UiFormField
          label="Treatment"
          help="Blank leaves the entry outside recognized totals. Sign alone does not establish treatment."
        >
          <UiSelect
            v-model="draft.treatment"
            :options="[
              { value: '', label: 'Unclassified' },
              { value: 'expense', label: 'Expense' },
              { value: 'revenue', label: 'Income' },
              { value: 'fee', label: 'Fee' },
              { value: 'expense_refund', label: 'Expense refund' },
              { value: 'revenue_refund', label: 'Income refund' },
              { value: 'transfer', label: 'Transfer' },
              { value: 'reserve', label: 'Reserve' },
              { value: 'tax_payment', label: 'Tax payment' },
              { value: 'owner_movement', label: 'Owner movement' },
            ]"
            @update:model-value="emit('change')"
          />
        </UiFormField>
        <UiFormField
          label="Transaction identity"
          help="Reuse an existing economic event reference only for the same transaction."
        >
          <UiInput
            v-model="draft.event"
            @update:model-value="emit('change')"
          />
        </UiFormField>
        <UiFormField
          label="Component identity"
          help="Distinguish principal, fees and refunds without counting a representation twice."
        >
          <UiInput
            v-model="draft.component"
            @update:model-value="emit('change')"
          />
        </UiFormField>
      </details>
      <UiFormField
        label="Reason"
        required
      >
        <UiTextarea
          v-model="draft.reason"
          data-test="reason"
          placeholder="Why should this entry be added or changed?"
          @update:model-value="emit('change')"
        />
      </UiFormField>
    </fieldset>
    <section
      v-if="preview"
      class="space-y-4"
      aria-label="Change preview"
    >
      <p
        data-stage
        tabindex="-1"
        class="text-sm text-fg-muted"
      >
        Check each change against your sources before saving.
      </p>
      <UiDescriptionList
        :items="
          Object.entries(object(preview.diff.fields)).map(([key, value]) => ({
            label: key.replaceAll('_', ' '),
            value:
              key === 'amount'
                ? formatMoney({
                  ...object(value),
                  exponent: /^\d$/.test(draft.precision) ? Number(draft.precision) : null,
                })
                : typeof value === 'string'
                  ? value
                  : key === 'reporting'
                    ? text(object(value).treatment)
                    : text(object(value).category_ref) || text(object(value).state),
          }))
        "
      />
      <div class="rounded-xl bg-bg-subtle p-4 space-y-1">
        <h3 class="text-sm font-medium">
          Reason
        </h3>
        <p class="text-sm whitespace-pre-wrap">
          {{ draft.reason }}
        </p>
      </div>
    </section>
  </form>
</template>
