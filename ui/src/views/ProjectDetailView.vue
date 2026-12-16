<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { UiPageShell } from '@/components/ui'

const route = useRoute()
const isHome = computed(() => route.name === 'project-home' || route.name === 'project-setup')
</script>

<template>
  <RouterView v-if="isHome" />
  <!-- Each configuration page supplies its own ProjectPageHeader actions. -->
  <UiPageShell v-else>
    <RouterView />
  </UiPageShell>
</template>
