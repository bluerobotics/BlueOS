<template>
  <v-dialog
    v-model="dialog"
    :persistent="display.calibrating"
    width="500"
  >
    <template #activator="{ on, attrs }">
      <v-btn
        color="primary"
        class="ma-2"
        v-bind="attrs"
        v-on="on"
      >
        {{ t`Start Full Calibration` }}
      </v-btn>
    </template>

    <v-card>
      <v-card-title class="text-h5">
        {{ t`Accelerometer Calibration` }}
      </v-card-title>
      <div class="ma-6">
        <p>
          <!-- eslint-disable-next-line max-len -->
          {{ t`Full accelerometer calibration requires you to place the vehicle onto all of its sides and keep it still for a few seconds. This will allow the autopilot to calibrate the accelerometer.` }}
        </p>
      </div>
      <v-alert
        v-if="alert_text"
        dense
        :type="pose ? 'info' : display.type"
      >
        <strong>{{ alert_text }}</strong>
      </v-alert>
      <v-alert v-if="pose && display.error" dense type="error">
        {{ display.error }}
      </v-alert>
      <generic-viewer
        :autorotate="false"
        :transparent="false"
        :cameracontrols="false"
        :orientation="pose ? POSES[pose].orientation : '0deg 0deg 0deg'"
        :style="{ height: '320px' }"
      />
      <v-card-actions class="justify-center">
        <v-btn
          v-if="display.session === null || waiting_response"
          :loading="waiting_response"
          class="primary"
          @click="startCalibration"
        >
          {{ t`Start Calibration` }}
        </v-btn>
        <v-btn v-if="pose" :loading="display.session?.status === 'running'" class="primary" @click="nextStep">
          {{ t`Next` }}
        </v-btn>
        <v-btn v-if="display.session && !display.calibrating" class="primary" @click="cleanup">
          {{ t`Ok` }}
        </v-btn>
        <v-btn
          v-if="display.calibrating"
          v-tooltip="t`ArduPilot can't stop this calibration, so cancelling reboots the autopilot`"
          color="error"
          @click="cancel"
        >
          {{ t`Cancel and Reboot` }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue from 'vue'

import * as AutopilotManager from '@/components/autopilot/AutopilotManagerUpdater'
import GenericViewer from '@/components/vehiclesetup/viewers/GenericViewer.vue'
import mavlink2rest from '@/libs/MAVLink2Rest'
import autopilot_data from '@/store/autopilot'

import {
  CalibrationController, CalibrationDisplay, CalibrationKind, NO_DISPLAY, PoseKey, reasonsText,
} from '../../calibration'

const POSES: Record<PoseKey, { text: () => string, orientation: string }> = {
  [PoseKey.LEVEL]: { text: () => t`Place the vehicle on a level surface`, orientation: '0deg 0deg 0deg' },
  [PoseKey.LEFT]: { text: () => t`Place the vehicle on its left side`, orientation: '-90deg 0deg 0deg' },
  [PoseKey.RIGHT]: { text: () => t`Place the vehicle on its right side`, orientation: '90deg 0deg 0deg' },
  [PoseKey.NOSE_DOWN]: { text: () => t`Place the vehicle with its nose down`, orientation: '0deg 90deg 0deg' },
  [PoseKey.NOSE_UP]: { text: () => t`Place the vehicle with its nose up`, orientation: '0deg -90deg 0deg' },
  [PoseKey.BACK]: { text: () => t`Place the vehicle on its back`, orientation: '0deg 180deg 0deg' },
}

export default Vue.extend({
  name: 'FullAccelerometerCalibration',
  components: {
    GenericViewer,
  },
  data() {
    return {
      dialog: false,
      reset_timeout: undefined as ReturnType<typeof setTimeout> | undefined,
      controller: null as CalibrationController | null,
      display: NO_DISPLAY as CalibrationDisplay,
      POSES,
    }
  },
  computed: {
    pose(): PoseKey | null {
      return this.display.calibrating ? this.display.session?.position ?? null : null
    },
    waiting_response(): boolean {
      return this.display.calibrating && this.pose === null
    },
    alert_text(): string {
      if (this.pose) {
        const text = POSES[this.pose].text()
        const reasons = reasonsText(this.display.session?.reasons ?? [])
        return reasons ? `${text}: ${reasons}` : text
      }
      return this.waiting_response && !this.display.error ? '' : this.display.text
    },
  },
  mounted() {
    this.controller = new CalibrationController(CalibrationKind.ACCELEROMETER, {
      show: (display) => { this.display = display },
      rebootRequired: () => { autopilot_data.setRebootRequired(true) },
      resume: () => { this.dialog = true },
      succeeded: () => {
        this.cleanup()
        this.readCalibration()
      },
    })
  },
  beforeDestroy() {
    clearTimeout(this.reset_timeout)
    this.controller?.stop()
  },
  methods: {
    // The new values only come with the PARAM_VALUEs sent by the save, a missed one keeps the old calibration
    readCalibration() {
      const imus = ['INS_ACC', 'INS_ACC2', 'INS_ACC3']
      const kinds = ['OFFS', 'SCAL']
      const axes = ['X', 'Y', 'Z']
      const names = imus.flatMap((imu) => kinds.flatMap((kind) => axes.map((axis) => `${imu}${kind}_${axis}`)))
        .filter((name) => autopilot_data.parameter(name))
      for (const name of names) {
        mavlink2rest.sendMessage({
          header: {
            system_id: 255,
            component_id: 0,
            sequence: 0,
          },
          message: {
            type: 'PARAM_REQUEST_READ',
            param_index: -1,
            target_system: autopilot_data.system_id,
            target_component: 1,
            param_id: [...name.padEnd(16, '\0')],
          },
        })
      }
    },
    nextStep() {
      this.controller?.confirm()
    },
    // ArduPilot keeps waiting for a position until it reboots, whatever the backend does
    async cancel() {
      if (await this.controller?.cancel()) {
        await AutopilotManager.restart()
      }
    },
    cleanup() {
      this.dialog = false
      // delay resetting the state to wait for the close animation to finish
      this.reset_timeout = setTimeout(() => this.controller?.dismiss(), 500)
    },
    startCalibration() {
      this.controller?.start()
    },
  },
})
</script>
