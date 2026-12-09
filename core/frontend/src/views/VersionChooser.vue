<template>
  <v-container>
    <not-safe-overlay />
    <component :is="chooser" />
  </v-container>
</template>

<script lang="ts">
import Vue, { defineAsyncComponent } from 'vue'

import NotSafeOverlay from '@/components/common/NotSafeOverlay.vue'
import VersionChooserDocker from '@/components/version-chooser/VersionChooser.vue'
import use_nixos_updates from '@/utils/updates_backend'

// Loaded on request rather than imported. A static import of a .vue module is
// kept whatever the flag says, because the bundler treats components as having
// side effects, so the generation-based chooser would ship and parse on every
// Raspbian vehicle too. Behind an async boundary it becomes a chunk that is
// never fetched there.
const VersionChooserNixos = defineAsyncComponent(
  () => import('@/components/version-chooser/VersionChooserNixos.vue'),
)

const version_chooser_component = use_nixos_updates ? VersionChooserNixos : VersionChooserDocker

export default Vue.extend({
  name: 'VersionChooserView',
  components: {
    NotSafeOverlay,
  },
  computed: {
    chooser() {
      return version_chooser_component
    },
  },
})
</script>
