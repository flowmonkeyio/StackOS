<script lang="ts">
// Manual creation is installation-wide. Keep only the request lifetime
// across route visits. A new panel reads its own status and private details.
let pendingCreation: Promise<void> | null = null
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  UiBadge, UiButton, UiCallout, UiDropdownMenu, UiIcon, UiIconButton,
  UiLoadingState, UiPageHeader, UiSkeleton,
} from '@/components/ui'
import { createBackup, loadBackupStatus, type BackupStatus } from '@/lib/backups'
import { ApiError, formatApiError } from '@/lib/client'
import { desktop, type DesktopBackupAction, type DesktopBackupResult } from '@/lib/desktop'
import { formatAbsoluteDateTime } from '@/lib/stackos/time'
import BackupHistory from './BackupHistory.vue'
import BackupSettings from './BackupSettings.vue'

const status = ref<BackupStatus | null>(null)
const checked = ref('')
const loading = ref(true)
const failed = ref(false)
const error = ref('')
const busy = ref<DesktopBackupAction | 'backup' | null>(null)
const notice = ref<DesktopBackupResult | null>(null)
const settings = ref<InstanceType<typeof BackupSettings>>()
const historyOpen = ref(false)
const manageTrigger = ref<InstanceType<typeof UiButton>>()
const refreshTrigger = ref<InstanceType<typeof UiIconButton>>()
const disabled = computed(() => loading.value || busy.value !== null)
const current = computed(() => !!status.value && !failed.value && !loading.value)
const running = computed(() => status.value?.last_attempt?.status === 'running')
const retryInterrupted = ref(false)
const canRestore = computed(() => !disabled.value && desktop.hasBackupAction('restoreBackup'))
let disposed = false

function applyStatus(value: BackupStatus, recheck = false) {
  retryInterrupted.value = recheck && running.value && value.last_attempt?.status === 'running'
    && !!value.last_attempt.started_at && value.last_attempt.started_at === status.value?.last_attempt?.started_at
  status.value = value
  checked.value = formatAbsoluteDateTime(new Date().toISOString())
  failed.value = false
  error.value = ''
}

function denied() {
  retryInterrupted.value = false
  status.value = null
  checked.value = ''
  failed.value = true
  error.value = 'You no longer have access to backup settings. Check the local service and retry.'
  historyOpen.value = false
  notice.value = null
}

async function refresh(recheck = false) {
  if (disposed) return
  loading.value = true
  if (!busy.value) notice.value = null
  try {
    const value = await loadBackupStatus()
    if (!disposed) applyStatus(value, recheck)
  } catch (err) {
    if (disposed) return
    if (err instanceof ApiError && [401, 403].includes(err.status)) denied()
    else {
      failed.value = true
      error.value = formatApiError(err, 'Could not load backup status.')
    }
  } finally {
    loading.value = false
  }
}

async function backupNow(recovery = false) {
  if (pendingCreation || disabled.value || !current.value || !status.value?.ready || !status.value.configured) return
  if (running.value && !(recovery && retryInterrupted.value)) return
  busy.value = 'backup'
  notice.value = null
  retryInterrupted.value = false
  pendingCreation = createAndRefresh()
  try {
    await pendingCreation
  } finally {
    pendingCreation = null
    busy.value = null
  }
}

async function createAndRefresh() {
  try {
    await createBackup()
    if (disposed) return
    notice.value = { ok: true, status: 'completed', message: 'Encrypted backup created.' }
  } catch (err) {
    if (disposed) return
    if (err instanceof ApiError && [401, 403].includes(err.status)) {
      denied()
      return
    }
    notice.value = { ok: false, status: 'failed', message: formatApiError(err, 'Backup failed.') }
  } finally {
    if (status.value) await refresh()
  }
}

async function runNative(action: DesktopBackupAction) {
  if (disabled.value || !desktop.hasBackupAction(action)) return
  if (action !== 'restoreBackup') {
    if (!current.value || !status.value) return
    if (action === 'setupBackups' ? status.value.configured : !status.value.configured) return
    if (action === 'exportLatestBackup' && !status.value.last_success) return
  }
  busy.value = action
  notice.value = null
  try {
    const result = await desktop[action]()
    if (disposed || result?.status === 'cancelled') return
    if (!status.value) error.value = ''
    notice.value = result ?? {
      ok: false, status: 'failed',
      message: 'The desktop action did not finish. Check the desktop app and try again.',
    }
    // A partial setup can save the key even when its first archive fails.
    // Retain that receipt independently of the following policy read.
    if (action === 'setupBackups') await refresh()
  } finally {
    busy.value = null
  }
}

onMounted(async () => {
  const previous = pendingCreation
  if (previous) busy.value = 'backup'
  await refresh()
  if (!previous || disposed) return
  await previous
  if (!disposed && status.value) await refresh()
  busy.value = null
})
onBeforeUnmount(() => { disposed = true })
defineExpose({ canLeave: () => settings.value?.requestClose() ?? true })

const latest = computed(() => {
  const receipt = status.value?.last_success
  if (!receipt) return 'No successful backup yet'
  return receipt.created_at ? formatAbsoluteDateTime(receipt.created_at) : 'Backup time unavailable'
})
const bytes = computed(() => {
  const size = status.value?.last_success?.bytes
  return size == null ? undefined : `${size.toLocaleString()} ${size === 1 ? 'byte' : 'bytes'}`
})
const attempt = computed(() => {
  if (busy.value === 'backup') return 'In progress'
  const value = status.value?.last_attempt
  if (!value) return 'No attempt recorded'
  return [value.started_at && formatAbsoluteDateTime(value.started_at), value.status].filter(Boolean).join(' · ') || 'Attempt details unavailable'
})
const health = computed(() => {
  if (busy.value === 'backup') return 'Creating encrypted backup…'
  if (busy.value) return 'Follow the prompts in the desktop window…'
  if (loading.value) return 'Refreshing backup status…'
  if (!current.value) return 'Status unavailable'
  if (!status.value?.ready) return 'Backup needs attention'
  if (status.value.last_attempt?.status === 'failed') return 'Last attempt failed'
  if (status.value.last_attempt?.status === 'running') return 'In progress'
  return 'Ready to back up'
})
const nativeAvailable = ([
  'setupBackups', 'openBackupFolder', 'exportLatestBackup', 'exportRecoveryKey', 'restoreBackup',
] as const).every(action => desktop.hasBackupAction(action))
const manageItems = computed(() => [
  { key: 'folder', label: 'Open backup folder', icon: 'folder', disabled: disabled.value || !current.value || !desktop.hasBackupAction('openBackupFolder') },
  { key: 'settings', label: 'Backup settings', icon: 'settings', disabled: disabled.value || !current.value },
  { key: 'history', label: 'Included data and history', icon: 'file-text', disabled: disabled.value },
])

function manage(item: { key: string }) {
  if (disabled.value || settings.value?.open) return
  if (item.key === 'folder') {
    void withActionFocus(manageTrigger.value?.$el, () => runNative('openBackupFolder'))
  } else if (item.key === 'settings' && current.value) {
    notice.value = null
    settings.value?.show()
  } else if (item.key === 'history') {
    notice.value = null
    historyOpen.value = true
  }
}

async function withActionFocus(event: Event | HTMLElement, action: () => Promise<void>) {
  const source = event instanceof HTMLElement ? event : event.currentTarget
  if (disabled.value || settings.value?.open || !(source instanceof HTMLElement)) return
  await action()
  await nextTick()
  if (disposed || ![document.body, source, source.closest('[role="dialog"]')].includes(document.activeElement)) return
  const target = source.isConnected && !source.matches(':disabled') ? source : refreshTrigger.value?.$el
  target?.focus({ preventScroll: true })
}
</script>

<template>
  <section
    aria-label="Local backups"
    class="backup-page"
  >
    <UiPageHeader
      title="Backups"
      description="Encrypted backups for this installation and its projects."
    >
      <template #actions>
        <template v-if="loading && !status">
          <UiSkeleton
            v-for="width in [38, 156, 151]"
            :key="width"
            shape="block"
            :width="width"
            :height="38"
          />
        </template>
        <template v-else>
          <UiIconButton
            ref="refreshTrigger"
            aria-label="Refresh backups"
            title="Refresh backups"
            variant="secondary"
            :loading="loading"
            :disabled="disabled"
            @click="withActionFocus($event, () => refresh(true))"
          >
            <UiIcon name="refresh" />
          </UiIconButton>
          <UiButton
            icon-left="rotate-ccw"
            :loading="busy === 'restoreBackup'"
            :disabled="!canRestore"
            @click="withActionFocus($event, () => runNative('restoreBackup'))"
          >
            Restore backup
          </UiButton>
          <UiButton
            v-if="status"
            variant="primary"
            :icon-left="status.configured ? 'archive' : 'lock'"
            :loading="busy === 'backup' || busy === 'setupBackups'"
            :disabled="disabled || !current || (status.configured ? !status.ready || running : !desktop.hasBackupAction('setupBackups'))"
            @click="withActionFocus($event, status.configured ? backupNow : () => runNative('setupBackups'))"
          >
            {{ status.configured ? 'Back up now' : 'Enable backups' }}
          </UiButton>
        </template>
      </template>
    </UiPageHeader>

    <UiLoadingState
      v-if="loading && !status"
      label="Checking backup status…"
      class="backup-surface"
    >
      <div class="backup-grid">
        <UiSkeleton
          v-for="n in 2"
          :key="n"
          shape="block"
          :height="238"
        />
      </div>
      <UiSkeleton :lines="2" />
    </UiLoadingState>
    <template v-else>
      <p
        v-if="!nativeAvailable"
        class="backup-surface px-4 py-3 text-fg-muted"
      >
        {{ desktop.isShell() ? 'Update' : 'Open' }} the StackOS desktop app to set up backups, export files or restore.
      </p>
      <UiCallout
        v-if="failed"
        tone="danger"
        role="alert"
      >
        {{ error || 'Current backup status is unavailable. Refresh to check it.' }}
        <span v-if="checked">Last checked {{ checked }}.</span>
        <template #actions>
          <UiButton
            size="sm"
            :disabled="disabled"
            :loading="loading"
            @click="withActionFocus($event, refresh)"
          >
            Retry
          </UiButton>
        </template>
      </UiCallout>
      <UiCallout
        v-if="notice && !busy && !historyOpen"
        data-test="backup-feedback"
        :tone="notice.status === 'failed' ? 'danger' : notice.status === 'partial' ? 'warning' : 'success'"
        :role="notice.status === 'failed' ? 'alert' : 'status'"
        dismissible
        @dismiss="notice = null"
      >
        {{ notice.message }}
        <p v-if="notice.outputPath">
          {{ notice.outputPath }}
        </p>
      </UiCallout>
      <UiCallout
        v-if="current && running && status?.configured && !busy"
        tone="info"
      >
        <template v-if="retryInterrupted && status.ready">
          StackOS still reports the same attempt. If it was interrupted, you can retry. The service checks that no backup is running.
        </template>
        <template v-else>
          The last backup was reported in progress. Refresh backups to check its status.
        </template>
        <template
          v-if="retryInterrupted && status.ready"
          #actions
        >
          <UiButton
            size="sm"
            @click="withActionFocus($event, () => backupNow(true))"
          >
            Retry interrupted backup
          </UiButton>
        </template>
      </UiCallout>
      <UiCallout
        v-if="status?.last_error && !busy && !failed"
        tone="warning"
        role="alert"
      >
        {{ status.last_error.message }} {{ status.last_error.next_action }}
      </UiCallout>
      <section
        v-if="!status"
        class="backup-surface backup-pad"
        aria-label="Backup status"
      >
        <h2>Backup status unavailable</h2>
        <p
          v-if="busy"
          role="status"
        >
          {{ health }}
        </p>
      </section>
      <section
        v-else-if="!status.configured"
        aria-label="Backup status"
        class="backup-surface backup-pad grid gap-5"
      >
        <div>
          <h2>Set up backups</h2>
          <p class="mt-2 max-w-[66ch] text-fg-muted">
            Create an encrypted backup of your installation, project files and enrolled folders.
            The desktop app guides you through two choices.
          </p>
        </div>
        <ol class="grid gap-5">
          <li class="flex gap-4">
            <UiIcon
              name="folder"
              class="size-6 shrink-0 text-accent"
            />
            <div>
              <h3>Choose a backup folder</h3>
              <p>New setups run daily and keep the last 30 successful scheduled backups.</p>
            </div>
          </li>
          <li class="flex gap-4">
            <UiIcon
              name="key"
              class="size-6 shrink-0 text-accent"
            />
            <div>
              <h3>Save your recovery key separately</h3>
              <p>Keep the key and a copy of the backup off this device, in separate locations.</p>
            </div>
          </li>
        </ol>
        <p
          v-if="busy || loading"
          role="status"
        >
          {{ health }}
        </p>
      </section>
      <template v-else>
        <div class="backup-grid">
          <section
            class="backup-surface backup-pad backup-summary"
            aria-label="Backup status"
          >
            <div class="between">
              <h2>Automatic backups</h2>
              <UiBadge
                :tone="status.enabled ? 'success' : 'neutral'"
                dot
              >
                {{ status.enabled ? 'On' : 'Paused' }}
              </UiBadge>
            </div>
            <div class="cadence">
              <p>{{ status.interval_hours === 1 ? 'Every hour' : `Every ${status.interval_hours} hours` }}</p>
              <span class="text-fg-muted">Keep {{ status.keep_last }} scheduled {{ status.keep_last === 1 ? 'backup' : 'backups' }}</span>
            </div>
            <div class="between">
              <span
                class="inline-flex items-center gap-1.5 text-[13px]"
                :role="busy || loading ? 'status' : undefined"
                :class="{ 'text-success-fg': current && status.ready && !status.last_error && !busy && !running }"
              >
                <UiIcon :name="disabled || running ? 'clock' : !current || !status.ready || status.last_error ? 'alert-triangle' : 'check-circle'" />
                {{ health }}
              </span>
              <UiButton
                size="sm"
                icon-left="settings"
                :disabled="disabled || !current"
                @click="manage({ key: 'settings' })"
              >
                Backup settings
              </UiButton>
            </div>
            <div class="between folder">
              <div class="flex min-w-0 items-center gap-2 text-[13px]">
                <UiIcon
                  name="folder"
                  class="size-5 shrink-0"
                />
                <span>{{ status.destination }}</span>
              </div>
              <UiDropdownMenu
                :items="manageItems"
                placement="top-end"
                aria-label="Manage backups"
                @select="manage"
              >
                <template #trigger="{ toggle, open }">
                  <UiButton
                    ref="manageTrigger"
                    data-dropdown-trigger
                    size="sm"
                    icon-right="chevron-down"
                    aria-haspopup="menu"
                    :aria-expanded="open"
                    :disabled="disabled"
                    @click="toggle"
                  >
                    Manage
                  </UiButton>
                </template>
              </UiDropdownMenu>
            </div>
          </section>
          <section
            class="backup-surface backup-pad recovery"
            aria-label="Recovery files"
          >
            <div>
              <h2>Recovery files</h2>
              <p>Keep both files off this device in separate secure locations.</p>
            </div>
            <div class="recovery-file">
              <span class="file-symbol"><UiIcon
                name="archive"
                class="size-6"
              /></span>
              <div>
                <h3>Latest backup</h3>
                <p>{{ latest }}</p>
                <small v-if="status.last_success?.path">
                  {{ status.last_success.path.split('/').at(-1) }}{{ bytes ? ' · ' + bytes : '' }}
                </small>
              </div>
              <UiButton
                :loading="busy === 'exportLatestBackup'"
                :disabled="disabled || !current || !status.last_success || !desktop.hasBackupAction('exportLatestBackup')"
                @click="withActionFocus($event, () => runNative('exportLatestBackup'))"
              >
                Export backup
              </UiButton>
            </div>
            <div class="recovery-file">
              <span class="file-symbol key"><UiIcon
                name="key"
                class="size-6"
              /></span>
              <div>
                <h3>Recovery key</h3>
                <p>Required to open your encrypted backup.</p>
              </div>
              <UiButton
                :loading="busy === 'exportRecoveryKey'"
                :disabled="disabled || !current || !desktop.hasBackupAction('exportRecoveryKey')"
                @click="withActionFocus($event, () => runNative('exportRecoveryKey'))"
              >
                Export key
              </UiButton>
            </div>
          </section>
        </div>
        <section class="backup-surface coverage">
          <div class="between">
            <h2>Included data and history</h2>
            <UiButton
              size="sm"
              icon-right="arrow-right"
              :disabled="disabled"
              @click="manage({ key: 'history' })"
            >
              View details
            </UiButton>
          </div>
          <div class="coverage-row">
            <div>
              <h3>Managed project files</h3>
              <p>{{ !status.project_ids ? 'Coverage unverified' : !status.project_ids.length ? 'No managed files yet' : `${status.project_ids.length} project ${status.project_ids.length === 1 ? 'folder' : 'folders'}` }}</p>
            </div>
            <div>
              <h3>External folders</h3>
              <p>{{ status.targets.length ? status.targets.map(t => t.label).join(', ') : 'No folders enrolled' }}</p>
            </div>
            <div>
              <h3>Last attempt</h3>
              <p>{{ attempt }}</p>
            </div>
          </div>
        </section>
        <BackupSettings
          ref="settings"
          :status="status"
          @saved="applyStatus"
          @denied="denied"
        />
        <BackupHistory
          v-model="historyOpen"
          :status="status"
          :latest="latest"
          :attempt="attempt"
          :bytes="bytes"
          :stale="failed ? checked : ''"
          :can-restore="canRestore"
          :restoring="busy === 'restoreBackup'"
          :result="notice"
          @restore="withActionFocus($event, () => runNative('restoreBackup'))"
        />
      </template>
    </template>
  </section>
</template>

<style scoped src="./backups.css"></style>
