<script setup lang="ts">
import { computed, onMounted, proxyRefs } from 'vue'
import { useConnectionCredentials } from '../connections/useConnectionCredentials'
import AddAccountPanel from './AddAccountPanel.vue'
import { useAccountCredentials } from './useAccountCredentials'

// Hosts key each visit by project and account. A summary row never provides
// credentials or authorizes edits. Use the same full inventory as Accounts.
const props = defineProps<{ accountRef: string; projectId?: number }>()
const emit = defineEmits<{ close: []; updated: [] }>()
const editor = useAccountCredentials(computed(() => props.projectId ?? null), props.accountRef)
const connections = props.projectId == null
  ? undefined
  : proxyRefs(useConnectionCredentials(computed(() => props.projectId!)))

editor.openManageAccount(props.accountRef)
onMounted(async () => {
  if (connections) await connections.load()
  else await editor.load()
  if (!editor.panelOpen) emit('close')
})
</script>

<template>
  <AddAccountPanel
    :editor="editor"
    :connections="connections"
    @close="emit('close')"
    @updated="emit('updated')"
  />
</template>
