<script setup lang="ts">
import { computed, onBeforeUnmount, onBeforeUpdate, ref } from 'vue'
import type { SchemaFinanceContentOut, SchemaFinanceRecordOut } from '@/api'
import { UiButton, UiCallout, UiLoadingState, UiSidePanel } from '@/components/ui'
import { callOperation } from '@/lib/operations'
import {
  canReadDocument,
  contentBlob,
  documentAvailabilityText,
  documentGroups,
  documentName,
  objects,
  refs,
  snapshotRef,
  text,
} from '@/lib/finance'
import type { FinanceRecordScope } from './useFinanceRecordEditor'

const props = defineProps<{
  detail: SchemaFinanceRecordOut
  scope: FinanceRecordScope
  open: boolean
}>()
const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'access-denied', cause: unknown): void
}>()
const base = () => ({
  project_id: props.scope.projectId,
  workspace_ref: props.scope.access.workspace_ref,
  access_generation: props.scope.access.generation,
})
const evidenceSize = ref(0)
const inlineImage = ref(false)
const evidenceURL = ref(''),
  evidenceType = ref(''),
  evidenceName = ref(''),
  evidenceState = ref('')
const selectedAttachment = ref(''),
  selectedOriginalName = ref(''),
  originalReadFailed = ref(false)
const originalGroups = computed(() =>
  documentGroups(props.detail.evidence, props.detail.document_summary).filter(
    (group) => group.kind !== 'unidentified' || group.documents.length > 0,
  ),
)
let active = true,
  evidenceSequence = 0
function clearOriginal() {
  evidenceSequence++
  if (evidenceURL.value) URL.revokeObjectURL(evidenceURL.value)
  evidenceURL.value = ''
  evidenceType.value = ''
  evidenceSize.value = 0
  inlineImage.value = false
  evidenceName.value = ''
  evidenceState.value = ''
  selectedAttachment.value = ''
  selectedOriginalName.value = ''
  originalReadFailed.value = false
}
async function showOriginal(document: Record<string, unknown>) {
  if (
    !active ||
    !props.open ||
    props.scope.authorityCurrent === false ||
    !canReadDocument(document)
  )
    return
  clearOriginal()
  const sequence = evidenceSequence
  const identity = JSON.stringify([
    base(),
    props.scope.recordRef,
    snapshotRef(props.scope.snapshot),
  ])
  const current = () =>
    active &&
    props.open &&
    sequence === evidenceSequence &&
    identity === JSON.stringify([base(), props.scope.recordRef, snapshotRef(props.scope.snapshot)])
  selectedAttachment.value = text(document.attachment_ref)
  selectedOriginalName.value = documentName(document)
  evidenceState.value = `Opening ${selectedOriginalName.value}…`
  try {
    const value = await callOperation<SchemaFinanceContentOut>('finance.evidence.read', {
      ...base(),
      attachment_ref: selectedAttachment.value,
      expected_snapshot: snapshotRef(props.scope.snapshot),
      response_mode: 'raw',
    })
    if (!current()) return
    if (value.state !== 'available' || !value.content_base64) {
      originalReadFailed.value = true
      evidenceState.value =
        value.state === 'too_large'
          ? `${selectedOriginalName.value} cannot be opened here because it exceeds the reader limit. Ask your finance agent to inspect the original in the authorized finance workflow, then refresh.`
          : `${selectedOriginalName.value} cannot be opened. The original is unavailable or the source or access changed. Refresh to inspect current custody.`
      return
    }
    evidenceName.value = value.filename || 'original'
    evidenceType.value = value.content_type || 'application/octet-stream'
    inlineImage.value = !!value.inline_allowed && evidenceType.value.startsWith('image/')
    const blob = contentBlob(value.content_base64, evidenceType.value)
    evidenceSize.value = blob.size
    evidenceURL.value = URL.createObjectURL(blob)
  } catch (cause) {
    if (current()) {
      emit('access-denied', cause)
      originalReadFailed.value = true
      evidenceState.value = `${selectedOriginalName.value} cannot be opened. The original is unavailable or the source or access changed. Refresh to inspect current custody.`
    }
  }
}

let hadAuthority = props.scope.authorityCurrent !== false
onBeforeUpdate(() => {
  const authority = props.scope.authorityCurrent !== false
  if (!authority && hadAuthority) clearOriginal()
  hadAuthority = authority
})
onBeforeUnmount(() => {
  active = false
  clearOriginal()
})
defineExpose({ clear: clearOriginal })
</script>

<template>
  <section
    class="space-y-3 [overflow-wrap:anywhere]"
    aria-label="Original documents"
  >
    <h3 class="t-h3">
      Documents
    </h3>
    <section
      v-for="group in originalGroups"
      :key="group.kind"
      :aria-label="group.label"
      class="space-y-2 border-t border-subtle pt-3"
    >
      <h4 class="font-medium">
        {{ group.label }} · {{ group.status }}
      </h4>
      <ul
        v-if="group.documents.length"
        class="space-y-3"
      >
        <li
          v-for="evidence in group.documents"
          :key="text(evidence.attachment_ref)"
          class="space-y-2 rounded-xl bg-bg-surface-alt p-3"
        >
          <p class="break-words font-medium">
            {{ documentName(evidence) }}
          </p>
          <p class="text-xs text-fg-muted">
            {{ documentAvailabilityText(evidence) }}
          </p>
          <UiButton
            size="sm"
            :disabled="scope.authorityCurrent === false || !canReadDocument(evidence)"
            :aria-label="`${evidence.availability === 'available' ? 'Open original' : 'Verify and open original'} · ${documentName(evidence)}`"
            :data-document-ref="text(evidence.attachment_ref)"
            @click="showOriginal(evidence)"
          >
            {{
              evidence.availability === 'available' ? 'Open original' : 'Verify and open original'
            }}
          </UiButton>
          <template v-if="selectedAttachment === evidence.attachment_ref">
            <UiCallout
              v-if="originalReadFailed"
              variant="warning"
              role="alert"
            >
              {{ evidenceState }}
              <UiButton
                size="sm"
                @click="emit('refresh')"
              >
                Refresh original availability
              </UiButton>
            </UiCallout>
            <UiLoadingState
              v-else-if="!evidenceURL"
              :label="evidenceState"
              shape="detail"
              size="sm"
            />
          </template>
          <details class="text-xs text-fg-muted">
            <summary class="focus-ring cursor-pointer">
              Source details for {{ documentName(evidence) }}
            </summary>
            <p v-if="group.counts">
              {{ group.counts }}
            </p>
            <p v-if="evidence.media_type || typeof evidence.bytes === 'number'">
              {{ text(evidence.media_type)
              }}<template v-if="typeof evidence.bytes === 'number'">
                · {{ evidence.bytes }} bytes
              </template>
            </p>
            <p v-if="evidence.retention_state">
              Retention: {{ text(evidence.retention_state).replaceAll('_', ' ') }}
            </p>
            <p class="break-all">
              Attachment: {{ text(evidence.attachment_ref) }}
            </p>
            <p class="break-all">
              Declared sources: {{ refs(evidence.source_refs).join(', ') || 'Not supplied' }}
            </p>
            <p
              v-for="(context, index) in objects(evidence.source_context)"
              :key="`source-${index}`"
              class="break-all"
            >
              {{ context.historical ? 'Historical source' : 'Current source' }}:
              {{ text(context.source_ref) }} · requested {{ text(context.requested_ref) }} · current
              {{ text(context.current_ref) }}
            </p>
            <p
              v-for="(context, index) in objects(evidence.receipt_context)"
              :key="`receipt-${index}`"
              class="break-all"
            >
              {{ context.historical ? 'Historical receipt record' : 'Current receipt record' }}:
              {{ text(context.receipt_ref) }} · requested {{ text(context.requested_ref) }} ·
              current {{ text(context.current_ref) }}
            </p>
            <p
              v-if="evidence.sha256"
              class="break-all"
            >
              SHA-256: {{ text(evidence.sha256) }}
            </p>
            <p v-if="evidence.state">
              Recorded custody state: {{ text(evidence.state).replaceAll('_', ' ') }}
            </p>
          </details>
        </li>
      </ul>
    </section>
    <p class="text-xs text-fg-muted">
      You can ask your finance agent to attach another document.
    </p>
    <UiSidePanel
      :model-value="!!evidenceURL"
      :title="selectedOriginalName"
      size="lg"
      description="Verified original"
      @update:model-value="clearOriginal"
    >
      <img
        v-if="inlineImage"
        :src="evidenceURL"
        :alt="`Verified original: ${selectedOriginalName}`"
        class="max-w-full"
      >
      <section
        v-else
        aria-label="Verified file details"
        class="space-y-4 [overflow-wrap:anywhere]"
      >
        <div class="space-y-1 rounded-xl bg-bg-surface-alt p-4">
          <h3 class="font-medium">
            {{ selectedOriginalName }}
          </h3>
          <p class="text-sm text-fg-muted">
            {{ evidenceType === 'application/pdf' ? 'PDF' : evidenceType }} ·
            {{ evidenceSize.toLocaleString() }} bytes
          </p>
        </div>
        <p>
          Download the verified original to view its contents. This file cannot be previewed here.
        </p>
      </section>
      <template #footer>
        <UiButton
          variant="ghost"
          @click="clearOriginal"
        >
          Back
        </UiButton>
        <UiButton
          :href="evidenceURL"
          :download="evidenceName"
          variant="primary"
          class="min-w-0"
        >
          Download {{ selectedOriginalName }}
        </UiButton>
      </template>
    </UiSidePanel>
  </section>
</template>
