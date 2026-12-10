<template>
  <v-card data-testid="overview-lights-card" class="pa-2">
    <v-card-title class="align-center">
      <v-icon left>
        mdi-lightbulb-on
      </v-icon>
      {{ t`Lights` }}
    </v-card-title>
    <v-card-text v-if="lights.length === 0">
      Not configured
    </v-card-text>
    <v-card-text v-else>
      <span
        v-for="light in lights"
        :key="light"
        class="d-block"
      >
        <v-icon>
          mdi-dots-horizontal
        </v-icon>
        {{ toBoardFriendlyChannel(light) }}

      </span>
    </v-card-text>
  </v-card>
</template>

<script lang="ts">
import Vue from 'vue'

import autopilot_data from '@/store/autopilot'
import autopilot from '@/store/autopilot_manager'

import toBoardFriendlyChannel from './common'

export default Vue.extend({
  name: 'LightsInfo',
  computed: {
    boardType() {
      return autopilot.current_board?.name
    },
    lights() {
      const servo_params = autopilot_data.parameterRegex('SERVO.*_FUNCTION')
      const lights1 = autopilot.lights1_servo_function
      const lights2 = autopilot.lights2_servo_function
      const light_params = servo_params.filter(
        (parameter) => parameter.value === lights1 || parameter.value === lights2,
      )
      return light_params.map((parameter) => parameter.name)
    },
  },
  methods: {
    toBoardFriendlyChannel(servo: string) {
      return toBoardFriendlyChannel(this.boardType, servo)
    },
  },
})
</script>
