<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, ref, useId } from 'vue'
import type { SchemaFinanceCommitOut, SchemaFinanceRecordOut } from '@/api'
import {
  UiButton,
  UiCallout,
  UiConfirmDialog,
  UiDescriptionList,
  UiLoadingState,
  UiSidePanel,
  UiSkeleton,
} from '@/components/ui'
import TabBar from '@/components/TabBar.vue'
import { ApiError } from '@/lib/client'
import { callOperation } from '@/lib/operations'
import { documentSummaryText, formatMoney, object, snapshotRef, text } from '@/lib/finance'
import FinanceRecordDocuments from './FinanceRecordDocuments.vue'
import FinanceRecordForm from './FinanceRecordForm.vue'
import FinanceRecordHistory from './FinanceRecordHistory.vue'
import { useFinanceRecordEditor, type FinanceRecordScope } from './useFinanceRecordEditor'

const props = withDefaults(
  defineProps<
    FinanceRecordScope & {
      modelValue: boolean
      reporting?: Record<string, unknown>
      exponent?: number | null
    }
  >(),
  { authorityCurrent: true, reporting: undefined, exponent: undefined },
)
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'saved', value: SchemaFinanceCommitOut): void
  (e: 'refresh'): void
  (e: 'access-denied', cause: ApiError): void
}>()
const detail = ref<SchemaFinanceRecordOut | null>(null)
const documents = ref<InstanceType<typeof FinanceRecordDocuments> | null>(null)
const loading = ref(false)
const formId = `transaction-${useId()}`
const content = ref<HTMLElement | null>(null)
const section = ref('details')
const pendingDismissal = ref<'close' | 'cancel' | 'refresh' | null>(null)
let active = true,
  loadSequence = 0
const {
  draft,
  changes,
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
} = useFinanceRecordEditor(props, detail, { saved: (value) => emit('saved', value), denied })
const recordTitle = computed(() =>
  preview.value
    ? 'Review before saving'
    : editing.value && props.recordRef
      ? 'Edit transaction'
      : props.recordRef
        ? text(detail.value?.record.merchant) || 'Transaction details'
        : 'New expense or income',
)
const facts = computed(() => [
  {
    label: 'Date',
    value: text(detail.value?.record.business_date) || text(detail.value?.record.date) || 'Undated',
  },
  { label: 'Vendor', value: text(detail.value?.record.merchant) || 'Not supplied' },
  {
    label: 'Category',
    value: text(object(detail.value?.record.category).category_ref) || 'Unclassified',
  },
  {
    label: 'Business purpose',
    value: text(detail.value?.record.business_purpose) || 'Not supplied',
  },
  { label: 'Account', value: text(detail.value?.record.account_ref) || 'Not supplied' },
  { label: 'Project', value: text(detail.value?.record.external_project_ref) || 'Unassigned' },
  {
    label: 'Treatment',
    value: text(detail.value?.reporting?.treatment).replaceAll('_', ' ') || 'Unclassified',
  },
  { label: 'Invoice', value: documentSummaryText(detail.value?.document_summary?.invoice) },
  { label: 'Receipt', value: documentSummaryText(detail.value?.document_summary?.receipt) },
])
async function focusStage() {
  await nextTick()
  const body = content.value?.closest<HTMLElement>('.ui-sidepanel__body')
  if (!body) return
  body.scrollTop = 0
  const target =
    body.querySelector<HTMLElement>(
      '[role=alert], [data-stage], fieldset :is(input,textarea):enabled, [role=tab][aria-selected=true]',
    ) ?? body
  target.focus({ preventScroll: true })
}
function changeSection(key: string) {
  if (key !== 'documents') documents.value?.clear()
  section.value = key
}
function edit() {
  changeSection('details')
  beginEdit()
  void focusStage()
}
async function review() {
  await requestPreview()
  if (editing.value && (preview.value || error.value)) void focusStage()
}
async function confirmSave() {
  await save()
  if (editing.value && error.value) void focusStage()
}
function back() {
  invalidateDraft()
  void focusStage()
}
function dismiss(action: 'close' | 'cancel' | 'refresh', confirmed = false) {
  if (saving.value || uncertain.value) return
  if (!confirmed && editing.value && changed.value) {
    if (previewing.value) suspend()
    pendingDismissal.value = action
    return
  }
  pendingDismissal.value = null
  cancelEdit()
  documents.value?.clear()
  if (action === 'refresh') {
    detail.value = null
    emit('refresh')
  } else if (action === 'close' || !detail.value) emit('update:modelValue', false)
  else void focusStage()
}
let inspectedScope = ''
let hadAuthority = props.authorityCurrent !== false
function synchronizeScope() {
  const authority = props.authorityCurrent !== false
  const regained = authority && !hadAuthority
  if (!authority && hadAuthority) {
    loadSequence++
    loading.value = false
    suspend()
  }
  hadAuthority = authority
  const scope = JSON.stringify([
    props.modelValue,
    props.projectId,
    props.access.workspace_ref,
    props.access.generation,
    props.recordRef,
    props.snapshot.revision,
    props.snapshot.sha256,
  ])
  if (scope === inspectedScope) {
    if (regained && props.modelValue && !detail.value && !editing.value) {
      if (props.recordRef === null) beginEdit()
      else void inspectRecord(props.recordRef)
    }
    return
  }
  pendingDismissal.value = null
  section.value = 'details'
  inspectedScope = scope
  loadSequence++
  cancelEdit()
  documents.value?.clear()
  detail.value = null
  notice.value = ''
  loading.value = false
  if (!props.modelValue) return
  if (props.recordRef === null) beginEdit()
  else void inspectRecord(props.recordRef)
}
synchronizeScope()
onBeforeUpdate(synchronizeScope)

async function inspectRecord(recordRef: string, inspectionEvent?: Event) {
  if (
    !active ||
    !props.modelValue ||
    props.authorityCurrent === false ||
    saving.value ||
    uncertain.value
  )
    return
  const origin = inspectionEvent?.currentTarget
  if (origin instanceof HTMLElement && document.activeElement === origin) {
    // Preserve keyboard position before replacing the focused history control.
    origin.closest('[role="dialog"]')?.querySelector<HTMLElement>('[data-autofocus]')?.focus()
  }
  const sequence = ++loadSequence
  section.value = 'details'
  cancelEdit()
  documents.value?.clear()
  detail.value = null
  notice.value = ''
  loading.value = true
  try {
    const result = await callOperation<{ data: SchemaFinanceRecordOut }>('finance.record.get', {
      ...base(),
      record_ref: recordRef,
      expected_snapshot: snapshotRef(props.snapshot),
      response_mode: 'compact',
    })
    if (!active || sequence !== loadSequence) return
    detail.value = result.data
  } catch (cause) {
    if (active && sequence === loadSequence) {
      denied(cause)
      error.value =
        'Record unavailable or source changed. Refresh project Finance data before editing.'
    }
  } finally {
    if (active && sequence === loadSequence) loading.value = false
  }
}

function denied(cause: unknown) {
  if (!(cause instanceof ApiError)) return
  const code = text(object(cause.data).finance_code)
  if (
    [401, 403, 404].includes(cause.status) ||
    (code && !['stale_snapshot', 'outcome_unknown'].includes(code))
  )
    emit('access-denied', cause)
}

onBeforeUnmount(() => {
  active = false
  loadSequence++
  detail.value = null
})
</script>

<template>
  <UiSidePanel
    :model-value="modelValue"
    :title="recordTitle"
    size="lg"
    :hide-close="saving || uncertain"
    :static-backdrop="saving || uncertain"
    @update:model-value="dismiss('close')"
  >
    <div
      ref="content"
      class="transaction space-y-5 [overflow-wrap:anywhere]"
    >
      <UiLoadingState
        v-if="loading"
        label="Loading transaction…"
      >
        <UiSkeleton
          width="65%"
          :height="36"
        />
        <UiSkeleton
          width="38%"
          :height="30"
        />
        <UiSkeleton :lines="5" />
      </UiLoadingState>
      <p
        v-else-if="authorityCurrent === false"
        class="text-sm text-fg-muted"
        role="status"
      >
        Checking that this transaction is up to date…
      </p>
      <UiCallout
        v-if="notice"
        variant="success"
        role="status"
      >
        {{ notice }}
      </UiCallout>
      <FinanceRecordForm
        v-if="editing"
        :key="inspectedScope"
        v-model="draft"
        :form-id="formId"
        :record-ref="recordRef"
        :allowed="allowed"
        :error="error"
        :saving="saving"
        :uncertain="uncertain"
        :preview="preview"
        :changes="changes"
        @change="invalidateDraft"
        @preview="review"
      />
      <UiCallout
        v-else-if="error"
        variant="danger"
        role="alert"
      >
        {{ error }}
      </UiCallout>
      <template v-else-if="detail">
        <TabBar
          class="transaction-tabs"
          :tabs="[
            { key: 'details', label: 'Details' },
            { key: 'documents', label: 'Documents' },
            { key: 'history', label: 'History' },
          ]"
          :active-key="section"
          aria-label="Transaction sections"
          @change="changeSection"
        />
        <div
          v-show="section === 'details'"
          data-test="transaction-facts"
          class="space-y-4"
        >
          <div class="transaction-amount">
            <p class="text-sm text-fg-muted">
              Amount
            </p>
            <p
              v-if="typeof currentAmount.exponent === 'number'"
              class="tabular-nums text-2xl font-medium"
            >
              {{ formatMoney(currentAmount) }}
            </p>
            <div v-else>
              <p class="text-fg-strong">
                Amount needs confirmation
              </p>
              <p class="text-sm text-fg-muted tabular-nums">
                {{ formatMoney(currentAmount) }}
              </p>
            </div>
          </div>
          <UiDescriptionList :items="facts" />
          <p
            v-if="!canEdit"
            class="text-sm text-fg-muted"
          >
            This record is read-only here. Ask your finance agent if it needs a correction.
          </p>
        </div>
        <div v-show="section === 'documents'">
          <FinanceRecordDocuments
            ref="documents"
            :detail="detail"
            :scope="props"
            :open="modelValue"
            @refresh="emit('refresh')"
            @access-denied="denied"
          />
        </div>
        <div v-show="section === 'history'">
          <FinanceRecordHistory
            :detail="detail"
            :visible="section === 'history'"
            @inspect="inspectRecord"
          />
        </div>
      </template>
    </div>
    <template #footer>
      <template v-if="editing">
        <UiButton
          data-test="cancel-edit"
          variant="ghost"
          :disabled="saving || uncertain"
          @click="preview && !stale ? back() : dismiss('cancel')"
        >
          {{ preview && !stale ? 'Back to edit' : 'Cancel' }}
        </UiButton>
        <UiButton
          v-if="!preview"
          data-test="preview-edit"
          type="submit"
          :form="formId"
          :loading="previewing"
          :disabled="authorityCurrent === false || !canEdit || saving || stale"
          variant="primary"
        >
          Preview changes
        </UiButton>
        <UiButton
          v-else
          data-test="save-edit"
          :loading="saving"
          :disabled="authorityCurrent === false || !canEdit || stale"
          variant="primary"
          @click="confirmSave"
        >
          {{ uncertain ? 'Recheck same save' : 'Save reviewed changes' }}
        </UiButton>
      </template>
      <UiButton
        v-else
        variant="ghost"
        @click="dismiss('close')"
      >
        Close
      </UiButton>
      <UiButton
        v-if="stale || (error && !detail && !editing)"
        @click="dismiss('refresh')"
      >
        Refresh current source
      </UiButton>
      <UiButton
        v-else-if="canEdit && !editing && detail"
        data-test="edit-record"
        variant="primary"
        :disabled="authorityCurrent === false"
        @click="edit"
      >
        Edit transaction
      </UiButton>
    </template>
  </UiSidePanel>
  <UiConfirmDialog
    :model-value="!!pendingDismissal"
    title="Discard unsaved changes?"
    description="Your draft will be lost. The original record will stay as it is."
    cancel-label="Keep editing"
    confirm-label="Discard changes"
    tone="danger"
    @update:model-value="pendingDismissal = null"
    @confirm="pendingDismissal && dismiss(pendingDismissal, true)"
  />
</template>

<style scoped>
.transaction-amount {
  border-radius: 15px;
  padding: 18px;
  background: var(--soft);
}
@media (max-width: 450px) {
  .transaction-tabs :deep([role='tab']) {
    padding-inline: 8px;
    font-size: 13px;
  }
}
</style>
