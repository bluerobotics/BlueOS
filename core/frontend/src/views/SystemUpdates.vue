<template>
  <v-container>
    <not-safe-overlay />
    <system-updates />
  </v-container>
</template>

<script lang="ts">
import Vue, { defineAsyncComponent } from 'vue'

import NotSafeOverlay from '@/components/common/NotSafeOverlay.vue'

// On request, so the generation-based view is a chunk a vehicle without a NixOS
// host never fetches. A static import would ship it everywhere.
const SystemUpdates = defineAsyncComponent(
  () => import('@/components/version-chooser/SystemUpdates.vue'),
)

export default Vue.extend({
  name: 'SystemUpdatesView',
  components: {
    NotSafeOverlay,
    SystemUpdates,
  },
})
</script>
