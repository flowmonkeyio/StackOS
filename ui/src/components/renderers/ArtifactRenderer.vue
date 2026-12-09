<script setup lang="ts">
import { computed, onBeforeUnmount, onBeforeUpdate, ref } from 'vue'

import type { SchemaArtifactOut } from '@/api'
import { UiBadge, UiButton, UiCard, UiDescriptionList } from '@/components/ui'
import { ApiError, apiBlob, formatApiError } from '@/lib/client'
import { formatDateTime, sanitizeForDisplay } from '@/lib/stackos/json'
import { artifactReference, SAFE_RASTER_PREVIEW_MIMES, toLibrarySource } from '@/lib/librarySources'
import SourceDetailRenderer from './SourceDetailRenderer.vue'

const props = defineProps<{
  artifact: SchemaArtifactOut
  embedded?: boolean
}>()

const pluginSlug = computed(() => props.artifact.plugin_slug)
const source = computed(() => toLibrarySource('artifact', props.artifact))
const reference = computed(() => artifactReference(props.artifact))
const previewing = ref(false)
const previewLoading = ref(false)
const previewFailed = ref(false)
const previewBlobUrl = ref<string | null>(null)
const downloading = ref(false)
const downloadError = ref<string | null>(null)
const title = computed(() => String(sanitizeForDisplay(props.artifact.name || `Artifact #${props.artifact.id}`)))
const previewSrc = computed(() => (reference.value.managed ? previewBlobUrl.value : reference.value.href))

const referenceIdentity = () =>
  JSON.stringify([
    props.artifact.id,
    props.artifact.project_id,
    props.artifact.uri,
    props.artifact.mime_type ?? null,
    props.artifact.plugin_slug ?? null,
  ])

const DOWNLOAD_REVOKE_DELAY_MS = 60_000
const pendingDownloadRevocations = new Map<string, number>()

let renderedReference = referenceIdentity()
let identityGeneration = 0
let previewGeneration = 0
let downloadGeneration = 0
let previewController: AbortController | null = null
let downloadController: AbortController | null = null

function scheduleDownloadRevoke(objectUrl: string): void {
  const existing = pendingDownloadRevocations.get(objectUrl)
  if (existing !== undefined) window.clearTimeout(existing)
  const timerId = window.setTimeout(() => {
    pendingDownloadRevocations.delete(objectUrl)
    URL.revokeObjectURL(objectUrl)
  }, DOWNLOAD_REVOKE_DELAY_MS)
  pendingDownloadRevocations.set(objectUrl, timerId)
}

function clearPendingDownloadRevocations(): void {
  for (const [objectUrl, timerId] of pendingDownloadRevocations) {
    window.clearTimeout(timerId)
    URL.revokeObjectURL(objectUrl)
  }
  pendingDownloadRevocations.clear()
}

function revokePreviewUrl(): void {
  if (previewBlobUrl.value) {
    URL.revokeObjectURL(previewBlobUrl.value)
    previewBlobUrl.value = null
  }
}

function resetReferenceState(): void {
  identityGeneration += 1
  previewGeneration += 1
  downloadGeneration += 1
  previewController?.abort()
  previewController = null
  downloadController?.abort()
  downloadController = null
  revokePreviewUrl()
  previewing.value = false
  previewLoading.value = false
  previewFailed.value = false
  downloading.value = false
  downloadError.value = null
}

function downloadFilename(artifact: SchemaArtifactOut): string {
  const rawName = (artifact.name ?? '').trim()
  const uriBase = (artifact.uri ?? '').split('/').pop() ?? ''
  const candidate = rawName || uriBase || `artifact-${artifact.id}`
  const safe = [...candidate.replace(/[/\\]/g, '_')]
    .filter((char) => char.charCodeAt(0) >= 32 && char.charCodeAt(0) !== 127)
    .join('')
    .trim()
  if (!safe || safe === '.' || safe === '..') return `artifact-${artifact.id}`
  return safe.slice(0, 200)
}

function describeDownloadError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 401) return 'Sign in again to download this file.'
    if (err.status === 403) return 'You do not have permission to download this file.'
    if (err.status === 404) return 'File unavailable or no longer stored.'
    if (err.status === 413) return 'File exceeds the desktop download size limit.'
    return formatApiError(err, 'Download unavailable. The saved reference is retained in Details.')
  }
  return 'Download unavailable. The saved reference is retained in Details.'
}

async function downloadManaged(): Promise<void> {
  const href = reference.value.href
  if (!reference.value.managed || !href || downloading.value) return
  downloadGeneration += 1
  const idGen = identityGeneration
  const dlGen = downloadGeneration
  const filename = downloadFilename(props.artifact)
  downloadController?.abort()
  const controller = new AbortController()
  downloadController = controller
  downloading.value = true
  downloadError.value = null
  try {
    const blob = await apiBlob(href, { signal: controller.signal })
    if (idGen !== identityGeneration || dlGen !== downloadGeneration) return
    const objectUrl = URL.createObjectURL(blob)
    let link: HTMLAnchorElement | null = null
    let scheduled = false
    try {
      link = document.createElement('a')
      link.href = objectUrl
      link.download = filename
      link.rel = 'noopener noreferrer'
      link.style.display = 'none'
      document.body.appendChild(link)
      link.click()
      scheduleDownloadRevoke(objectUrl)
      scheduled = true
    } finally {
      link?.remove()
      if (!scheduled) URL.revokeObjectURL(objectUrl)
    }
  } catch (err) {
    if (idGen !== identityGeneration || dlGen !== downloadGeneration) return
    downloadError.value = describeDownloadError(err)
  } finally {
    if (downloadController === controller) downloadController = null
    if (idGen === identityGeneration && dlGen === downloadGeneration) downloading.value = false
  }
}

async function togglePreview(): Promise<void> {
  if (!reference.value.managed) {
    previewing.value = !previewing.value
    return
  }
  if (previewing.value || previewLoading.value) {
    previewGeneration += 1
    previewController?.abort()
    previewController = null
    revokePreviewUrl()
    previewing.value = false
    previewLoading.value = false
    return
  }
  const href = reference.value.href
  if (!href || !reference.value.preview) return
  previewGeneration += 1
  const idGen = identityGeneration
  const prevGen = previewGeneration
  previewController?.abort()
  const controller = new AbortController()
  previewController = controller
  previewFailed.value = false
  previewLoading.value = true
  previewing.value = true
  try {
    const blob = await apiBlob(href, { signal: controller.signal })
    if (idGen !== identityGeneration || prevGen !== previewGeneration) return
    const blobMime = (blob.type || '').split(';')[0]?.trim().toLowerCase() ?? ''
    if (!SAFE_RASTER_PREVIEW_MIMES.has(blobMime)) {
      revokePreviewUrl()
      previewFailed.value = true
      previewing.value = false
      return
    }
    revokePreviewUrl()
    previewBlobUrl.value = URL.createObjectURL(blob)
  } catch {
    if (idGen !== identityGeneration || prevGen !== previewGeneration) return
    revokePreviewUrl()
    previewFailed.value = true
    previewing.value = false
  } finally {
    if (previewController === controller) previewController = null
    if (idGen === identityGeneration && prevGen === previewGeneration) previewLoading.value = false
  }
}

function onPreviewError(): void {
  revokePreviewUrl()
  previewFailed.value = true
  previewing.value = false
}

onBeforeUpdate(() => {
  const next = referenceIdentity()
  if (next === renderedReference) return
  renderedReference = next
  resetReferenceState()
})

onBeforeUnmount(() => {
  resetReferenceState()
  clearPendingDownloadRevocations()
})
</script>

<template>
  <UiCard
    section
    :variant="embedded ? 'plain' : 'default'"
    :padded="!embedded"
    :aria-label="`${artifact.kind} artifact`"
  >
    <template #header>
      <div class="flex min-w-0 w-full items-start gap-3">
        <div class="min-w-0 flex-1 space-y-2">
          <div class="min-w-0">
            <h3
              class="break-words text-fg-strong"
              :class="embedded ? 'line-clamp-3 text-xl font-semibold leading-snug' : 't-h3'"
              :title="title"
            >
              {{ title }}
            </h3>
            <p
              v-if="artifact.mime_type"
              class="mt-0.5 font-mono text-2xs text-fg-subtle"
            >
              {{ artifact.mime_type }}
            </p>
          </div>
          <div class="flex min-w-0 max-w-full flex-wrap items-center gap-1.5">
            <UiBadge
              v-if="pluginSlug"
              tone="accent"
              truncate
              :title="pluginSlug"
            >
              {{ pluginSlug }}
            </UiBadge>
            <UiBadge
              truncate
              :title="artifact.kind"
            >
              {{ artifact.kind }}
            </UiBadge>
          </div>
        </div>
        <slot name="actions" />
      </div>
    </template>

    <div :class="embedded ? 'flex flex-col gap-3' : 'space-y-3'">
      <p class="text-xs text-fg-muted">
        {{ reference.reason }}
      </p>
      <div
        v-if="reference.href"
        class="flex flex-wrap items-center gap-3"
        :class="embedded && 'order-2'"
      >
        <UiButton
          v-if="reference.managed"
          :loading="downloading"
          :disabled="downloading"
          data-download-artifact
          @click="downloadManaged"
        >
          {{ downloading ? 'Downloading…' : 'Download file' }}
        </UiButton>
        <a
          v-else
          :href="reference.href"
          target="_blank"
          rel="noopener noreferrer"
          class="focus-ring text-sm text-fg-link"
        >Open reference</a>
        <UiButton
          v-if="reference.preview && !previewFailed"
          :loading="previewLoading"
          data-preview-artifact
          @click="togglePreview"
        >
          {{ previewLoading ? 'Loading preview…' : previewing ? 'Hide preview' : 'Preview image' }}
        </UiButton>
      </div>
      <p
        v-if="downloadError"
        role="alert"
        class="text-sm text-danger-fg"
        :class="embedded && 'order-2'"
      >
        {{ downloadError }}
      </p>
      <img
        v-if="previewing && !previewFailed && previewSrc && reference.preview"
        :src="previewSrc"
        :alt="title"
        referrerpolicy="no-referrer"
        class="max-h-80 max-w-full rounded-lg object-contain"
        :class="embedded && 'order-1'"
        @error="onPreviewError"
      >
      <p
        v-if="previewFailed"
        class="text-sm text-fg-muted"
        :class="embedded && 'order-1'"
      >
        Preview unavailable. The saved reference is retained in Details.
      </p>
      <SourceDetailRenderer
        :source="source"
        :reading="embedded"
        :class="embedded && 'order-3'"
      >
        <template
          v-if="embedded"
          #facts
        >
          <UiDescriptionList :items="[{ label: 'Source', value: pluginSlug ?? 'Project' }, { label: 'Added', value: formatDateTime(artifact.created_at) }]" />
        </template>
      </SourceDetailRenderer>
    </div>
  </UiCard>
</template>
