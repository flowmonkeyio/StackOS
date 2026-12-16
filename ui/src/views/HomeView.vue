<script setup lang="ts">
import { onMounted } from 'vue'
import { UiPageShell } from '@/components/ui'
import { useStackOsCatalogStore } from '@/stores/plugins'
import { useProjectsStore } from '@/stores/projects'
import HomeDashboard from './home/HomeDashboard.vue'
import HomeConnectionsSection from './home/HomeConnectionsSection.vue'

const catalog = useStackOsCatalogStore()
const projects = useProjectsStore()
onMounted(() => { void catalog.refreshHomeAccounts() })
function refreshScope() {
  return Promise.all([projects.loadAll(), catalog.refreshHomeAccounts()])
}
</script>

<template>
  <UiPageShell class="home-overview">
    <HomeDashboard :refresh-scope="refreshScope" />
    <HomeConnectionsSection
      :accounts="catalog.homeAccounts"
      :loading="catalog.homeAccountsLoading"
      :error="catalog.homeAccountsError"
      :loaded="catalog.homeAccountsLoaded"
      @refresh="catalog.refreshHomeAccounts(true)"
    />
  </UiPageShell>
</template>

<style scoped>
.home-overview { container: dashboard / inline-size; }
</style>
