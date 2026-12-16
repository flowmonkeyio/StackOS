<script setup lang="ts">
import { computed } from 'vue'

import { UiButton, UiIcon, UiIconButton, UiProgressBar } from '@/components/ui'
import { useModalOpen } from '@/components/ui/overlayStack'
import { useDesktopUpdates } from '@/composables/useDesktopUpdates'

const {
  actionError, busy, canClick, canDismiss, dismissPrompt,
  percent, promptVisible, runPrimaryAction, status, version,
} = useDesktopUpdates()

const covered = useModalOpen()

const downloading = computed(() => status.value === 'downloading' || busy.value === 'download')
const preparing = computed(() => status.value === 'preparing' || busy.value === 'install')
const promptTitle = computed(() => {
  if (actionError.value) return 'Update needs attention'
  if (status.value === 'installing') return 'Installing update'
  if (preparing.value) return 'Preparing the update'
  if (downloading.value) return 'Downloading update'
  if (status.value === 'downloaded') return 'Update ready to install'
  return version.value ? `StackOS ${version.value} is available` : 'StackOS update available'
})
const promptDetail = computed(() => {
  if (actionError.value) return actionError.value
  if (status.value === 'installing') return 'StackOS will restart when installation finishes.'
  if (preparing.value) return 'Checking the desktop package.'
  if (downloading.value) {
    return status.value !== 'downloading' || percent.value === null
      ? 'Preparing the download.' : `${percent.value}% complete.`
  }
  if (status.value === 'downloaded') return 'Save any unfinished edits. The desktop app will close and reopen.'
  return ''
})
const actionLabel = computed(() => {
  if (actionError.value) return 'Check again'
  if (status.value === 'downloaded' || busy.value === 'install') return 'Install update and restart'
  return 'Download update'
})
</script>

<template>
  <Transition
    v-if="!covered"
    name="desktop-update-prompt"
  >
    <aside
      v-if="promptVisible"
      aria-label="Desktop updates"
      class="desktop-update"
    >
      <div :role="actionError ? 'alert' : 'status'">
        <div class="flex items-center gap-2">
          <UiIcon
            :name="actionError ? 'alert-triangle' : status === 'downloaded' ? 'check-circle' : 'save'"
            :class="['size-5 shrink-0', actionError && 'text-danger-fg']"
          />
          <strong>{{ promptTitle }}</strong>
        </div>
        <p
          v-if="promptDetail"
          class="mt-2 text-fg-muted"
        >
          {{ promptDetail }}
        </p>
      </div>
      <UiProgressBar
        v-if="downloading && !actionError"
        :value="status === 'downloading' ? percent : null"
        size="md"
        aria-label="Update download progress"
      />
      <UiButton
        v-if="canClick || busy"
        variant="primary"
        :loading="busy !== null"
        @click="runPrimaryAction"
      >
        {{ actionLabel }}
      </UiButton>
      <UiIconButton
        v-if="canDismiss"
        aria-label="Dismiss update prompt"
        class="desktop-update__dismiss"
        @click="dismissPrompt"
      >
        <UiIcon name="close" />
      </UiIconButton>
    </aside>
  </Transition>
</template>

<style scoped>
.desktop-update {
  position: fixed;
  right: var(--edge);
  bottom: var(--edge);
  z-index: var(--z-sticky);
  display: grid;
  gap: 12px;
  justify-items: start;
  width: min(372px, 100vw - 2 * var(--edge));
  max-height: calc(100dvh - 2 * var(--edge));
  overflow-y: auto;
  padding: 18px;
  border-radius: var(--radius);
  background: var(--panel);
  box-shadow: var(--chooser-shadow);
  overflow-wrap: anywhere;
}

.desktop-update > div {
  width: 100%;
}

.desktop-update__dismiss {
  position: absolute;
  right: 8px;
  top: 8px;
}

.desktop-update [role] > .flex {
  padding-right: 34px;
}

.desktop-update-prompt-enter-active,
.desktop-update-prompt-leave-active {
  transition:
    opacity var(--duration-base) var(--easing-standard),
    transform var(--duration-base) var(--easing-standard);
}

.desktop-update-prompt-enter-from,
.desktop-update-prompt-leave-to {
  opacity: 0;
  transform: translateY(8px);
}
</style>
