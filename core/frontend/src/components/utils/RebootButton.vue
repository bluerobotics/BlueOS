<template>
  <v-btn
    v-if="force || rebootRequired"
    color="warning"
    @click="rebootVehicle"
  >
    {{ t`Reboot Autopilot` }}
  </v-btn>
</template>

<script lang="ts">
import Vue from 'vue'

import * as AutopilotManager from '@/components/autopilot/AutopilotManagerUpdater'
import autopilot_data from '@/store/autopilot'

export default Vue.extend({
  name: 'RebootButton',
  props: {
    force: {
      type: Boolean,
      default: false,
    },
  },
  computed: {
    rebootRequired(): boolean {
      return autopilot_data.reboot_required
    },
  },
  methods: {
    async rebootVehicle(): Promise<void> {
      await AutopilotManager.restart()
    },
  },
})
</script>
