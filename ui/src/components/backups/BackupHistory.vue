<script setup lang="ts">
import { UiButton, UiCallout, UiIcon, UiSidePanel } from '@/components/ui'
import type { BackupStatus } from '@/lib/backups'
import type { DesktopBackupResult } from '@/lib/desktop'

defineProps<{
  status: BackupStatus
  latest: string
  attempt: string
  bytes?: string
  stale: string
  canRestore: boolean
  restoring: boolean
  result: DesktopBackupResult | null
}>()
const open = defineModel<boolean>({ required: true })
defineEmits<{ restore: [event: MouseEvent] }>()
</script>

<template>
  <UiSidePanel
    :model-value="open"
    title="Included data and history"
    description="Recovery creates a separate folder and leaves this installation unchanged."
    @close="!restoring && (open = false)"
  >
    <div class="grid min-w-0 gap-5 [overflow-wrap:anywhere]">
      <UiCallout
        v-if="stale"
        tone="warning"
      >
        Last checked {{ stale }}. Refresh Backups to verify the current status.
      </UiCallout>
      <section class="space-y-2">
        <h3 class="t-h3">
          Project files
        </h3>
        <p class="text-fg-muted">
          Project Finance records, invoices, receipts and reports are included automatically.
          Each project is stored and recovered separately.
        </p>
        <p v-if="status.project_ids?.length">
          Covered project IDs: {{ status.project_ids.join(', ') }}.
        </p>
        <p v-else-if="status.project_ids">
          No managed project files are present yet.
        </p>
        <UiCallout
          v-else
          tone="warning"
        >
          Project coverage could not be verified. Resolve the backup error before relying on coverage.
        </UiCallout>
      </section>
      <section class="space-y-2 border-t border-subtle pt-5">
        <h3 class="t-h3">
          Included external folders
        </h3>
        <ul
          v-if="status.targets.length"
          class="space-y-3"
        >
          <li
            v-for="target in status.targets"
            :key="target.id"
            class="flex items-center gap-3"
          >
            <UiIcon
              name="folder"
              class="size-5 shrink-0"
            />
            <div>
              <strong>{{ target.label }}</strong>
              <p class="text-fg-muted">
                {{ target.path }}
              </p>
            </div>
          </li>
        </ul>
        <p
          v-else
          class="text-fg-muted"
        >
          No additional external folders are enrolled.
        </p>
      </section>
      <section class="space-y-3 border-t border-subtle pt-5">
        <h3 class="t-h3">
          Backup history
        </h3>
        <dl class="grid grid-cols-[minmax(0,1fr)_minmax(0,1.65fr)] gap-3 [&_dt]:text-fg-muted">
          <dt>Last attempt</dt><dd>{{ attempt }}</dd>
          <dt>Last success</dt><dd>{{ latest }}</dd>
          <template v-if="status.last_success?.path">
            <dt>Archive</dt><dd>{{ status.last_success.path }}</dd>
          </template>
          <template v-if="bytes">
            <dt>File size</dt><dd>{{ bytes }}</dd>
          </template>
          <template v-if="status.recipient_fingerprint">
            <dt>Recovery key fingerprint</dt><dd class="font-mono text-xs">
              {{ status.recipient_fingerprint }}
            </dd>
          </template>
        </dl>
        <UiCallout
          v-if="status.last_error"
          tone="warning"
        >
          {{ status.last_error.message }} {{ status.last_error.next_action }}
        </UiCallout>
      </section>
    </div>
    <template #footer>
      <p
        v-if="restoring"
        role="status"
        class="w-full text-fg-muted"
      >
        Follow the prompts in the desktop window…
      </p>
      <UiCallout
        v-else-if="result"
        class="w-full max-h-[24dvh] overflow-y-auto"
        :tone="result.ok ? 'success' : 'warning'"
        :role="result.ok ? 'status' : 'alert'"
      >
        {{ result.message }} {{ result.outputPath }}
      </UiCallout>
      <UiButton
        :disabled="restoring"
        @click="open = false"
      >
        Close
      </UiButton>
      <UiButton
        :disabled="!canRestore"
        :loading="restoring"
        @click="$emit('restore', $event)"
      >
        Restore backup
      </UiButton>
    </template>
  </UiSidePanel>
</template>
