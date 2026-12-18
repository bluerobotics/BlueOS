<template>
  <v-dialog
    v-model="dialog"
    width="600"
  >
    <template #activator="{ on, attrs }">
      <v-btn
        color="primary"
        v-bind="attrs"
        v-on="on"
      >
        {{ t`Start Full Calibration` }}
      </v-btn>
    </template>

    <v-card>
      <v-card-title class="text-h5 grey lighten-2 black--text">
        {{ t`Onboard Compass Calibration` }}
      </v-card-title>
      <v-card-text class="pa-10">
        <span v-if="state === states.IDLE">
          <p>
            <!-- eslint-disable-next-line vue/no-v-html, max-len -->
            <span v-html="t`<strong>Onboard Compass Calibration</strong> is the regular calibration used for ArduPilot vehicles. It requires spinning the vehicle around all axes, which allows it to calibrate the readings to the expected local magnetic field.`" />
          </p>
          <p>
            <!-- eslint-disable-next-line vue/no-v-html, max-len -->
            <span v-html="t`A valid global region/position is <strong>recommended</strong> for Onboard Calibration to estimate the local world magnetic field.`" />
          </p>
        </span>
        <span v-else-if="state === states.CALIBRATING">
          {{ t`Spin your vehicle around all of its axes until the progress bar completes.` }}
        </span>

        <auto-coordinate-detector
          v-if="state === states.IDLE"
          v-model="coordinates"
        />
        <v-alert
          v-if="state === states.IDLE && !coordinates && position_checked"
          type="warning"
          dense
          text
          class="text-caption mx-4 mb-0"
        >
          {{ t`Calibration without a valid global region/position is not recommended.` }}
        </v-alert>
        <compass-mask-picker v-if="state === states.IDLE" v-model="compass_mask" :devices="compasses" />
        <v-divider />
        <v-alert
          v-if="display.text"
          :type="display.type"
        >
          {{ display.text }}
        </v-alert>
        <v-simple-table v-if="Object.keys(fitness).length">
          <thead>
            <th>{{ t`Compass` }}</th>
            <th>
              {{ t`Fitness (mGauss)` }}
            </th>
          </thead>
          <tbody>
            <tr v-for="(fit, compass_id) of fitness" :key="compass_id">
              <td>{{ compasses[compass_id]?.deviceName ?? 'unknown' }}</td>
              <td>
                <calibrationQualityIndicator :quality="fit" />
              </td>
            </tr>
          </tbody>
        </v-simple-table>
        <v-progress-linear
          v-if="state === states.CALIBRATING"
          :value="percent"
          color="blue-grey"
          height="25"
          class="mt-5 mb-5"
        >
          <template #default="{ value }">
            <strong>{{ Math.ceil(value) }}%</strong>
          </template>
        </v-progress-linear>

        <StatusTextWatcher :filter="/.*/" :style="`display : ${display.type === 'error' ? 'block' : 'none'};`" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn
          v-if="state !== states.CALIBRATING && state !== states.FAILED"
          color="primary"
          :disabled="!compass_mask"
          @click="calibrate()"
        >
          {{ t`Calibrate` }}
        </v-btn>
        <v-btn v-if="state === states.DONE" color="primary" @click="dismiss">
          {{ t`Dismiss` }}
        </v-btn>
        <RebootButton />
        <v-btn v-if="state == states.CALIBRATING" color="red" @click="cancelCalibration()">
          {{ t`Cancel` }}
        </v-btn>
        <v-btn v-if="state == states.FAILED" color="primary" @click="controller?.dismiss()">
          {{ t`Ok` }}
        </v-btn>
        <v-spacer />
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import StatusTextWatcher from '@/components/common/StatusTextWatcher.vue'
import RebootButton from '@/components/utils/RebootButton.vue'
import autopilot_data from '@/store/autopilot'
import { Dictionary } from '@/types/common'
import { deviceId } from '@/utils/deviceid_decoder'

import {
  CalibrationController, CalibrationDisplay, CalibrationKind, CalibrationStatus, NO_DISPLAY,
} from '../../calibration'
import CalibrationQualityIndicator from './CalibrationQualityIndicator.vue'

enum states {
  IDLE,
  CALIBRATING,
  DONE,
  FAILED,
}

export default Vue.extend({
  name: 'FullCompassCalibrator',
  components: {
    CalibrationQualityIndicator,
    RebootButton,
    StatusTextWatcher,
  },
  props: {
    compasses: {
      type: Array as PropType<deviceId[]>,
      required: true,
    },
  },
  data() {
    return {
      dialog: false,
      coordinates: undefined as { lat: number, lon: number } | undefined,
      position_checked: false,
      position_check_timeout: undefined as ReturnType<typeof setTimeout> | undefined,
      compass_mask: 0,
      controller: null as CalibrationController | null,
      display: NO_DISPLAY as CalibrationDisplay,
    }
  },
  computed: {
    states() {
      return states
    },
    state(): states {
      const { calibrating, error, session } = this.display
      if (calibrating) {
        return states.CALIBRATING
      }
      if (session?.status === CalibrationStatus.DONE) {
        return states.DONE
      }
      return session || error ? states.FAILED : states.IDLE
    },
    percent(): number {
      return this.display.session?.progress ?? 0
    },
    fitness(): Dictionary<number> {
      return this.display.session?.fitness ?? {}
    },
  },
  watch: {
    dialog(newValue: boolean) {
      clearTimeout(this.position_check_timeout)
      this.position_checked = false
      if (!newValue) {
        this.dismiss()
        return
      }
      this.position_check_timeout = setTimeout(() => {
        this.position_checked = true
      }, 1500)
    },
  },
  mounted() {
    this.controller = new CalibrationController(CalibrationKind.COMPASS, {
      show: (display) => { this.display = display },
      rebootRequired: () => { autopilot_data.setRebootRequired(true) },
      resume: () => { this.dialog = true },
    })
  },
  beforeDestroy() {
    clearTimeout(this.position_check_timeout)
    this.controller?.stop()
  },
  methods: {
    dismiss() {
      this.dialog = false
      if (this.display.calibrating) {
        this.cancelCalibration()
      }
      this.controller?.dismiss()
    },
    cancelCalibration() {
      this.controller?.cancel()
    },
    calibrate() {
      this.controller?.start({ compass_mask: this.compass_mask })
    },
  },
})
</script>
