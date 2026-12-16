<script setup lang="ts">
import { ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'

import BackupPanel from '@/components/backups/BackupPanel.vue'
import { UiPageShell } from '@/components/ui'

const panel = ref<InstanceType<typeof BackupPanel>>()
onBeforeRouteLeave(() => panel.value?.canLeave() ?? true)
</script>

<template>
  <UiPageShell>
    <BackupPanel ref="panel" />
  </UiPageShell>
</template>
