<template>
  <v-dialog
    v-model="dialog"
    width="500"
  >
    <template #activator="{ on, attrs }">
      <v-btn
        color="primary"
        class="ma-2"
        v-bind="attrs"
        v-on="on"
      >
        {{ t`Quick Calibration` }}
      </v-btn>
    </template>

    <v-card>
      <v-card-title class="text-h5">
        {{ t`Accelerometer Calibration` }}
      </v-card-title>
      <v-card-text>
        <div>
          <!-- eslint-disable-next-line max-len -->
          {{ t`Quick calibration requires that you place the vehicle on a level surface and keep it still for a few seconds. It is usually enough if your vehicle is generally leveled while in use.` }}
        </div>
      </v-card-text>
      <v-card-text v-if="display.text">
        <v-alert dense :type="display.type">
          {{ display.text }}
        </v-alert>
      </v-card-text>
      <v-card-actions>
        <v-btn v-if="!display.calibrating" class="primary" @click="doCalibration">
          {{ t`Start Calibration` }}
        </v-btn>
        <SpinningLogo v-else size="15%" />
        <v-spacer />
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import Vue from 'vue'

import SpinningLogo from '@/components/common/SpinningLogo.vue'
import autopilot_data from '@/store/autopilot'

import {
  CalibrationController, CalibrationDisplay, CalibrationKind, NO_DISPLAY,
} from '../../calibration'

export default Vue.extend({
  name: 'QuickAccelerometerCalibration',
  components: {
    SpinningLogo,
  },
  data() {
    return {
      dialog: false,
      close_timeout: undefined as ReturnType<typeof setTimeout> | undefined,
      controller: null as CalibrationController | null,
      display: NO_DISPLAY as CalibrationDisplay,
    }
  },
  watch: {
    dialog(open: boolean) {
      if (!open) {
        this.controller?.dismiss()
      }
    },
  },
  mounted() {
    this.controller = new CalibrationController(CalibrationKind.SIMPLE_ACCELEROMETER, {
      show: (display) => { this.display = display },
      rebootRequired: () => { autopilot_data.setRebootRequired(true) },
      resume: () => { this.dialog = true },
      succeeded: () => { this.close_timeout = setTimeout(() => { this.dialog = false }, 2000) },
    })
  },
  beforeDestroy() {
    clearTimeout(this.close_timeout)
    this.controller?.stop()
  },
  methods: {
    doCalibration() {
      this.controller?.start()
    },
  },
})
</script>
