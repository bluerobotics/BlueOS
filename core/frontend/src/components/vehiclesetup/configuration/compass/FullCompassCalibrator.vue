<template>
  <v-dialog
    v-model="dialog"
    width="600"
  >
    <template #activator="{ on, attrs }">
      <v-btn
        color="primary"
        data-testid="full-compass-calibration-button"
        v-bind="attrs"
        v-on="on"
      >
        {{ t`Start Full Calibration` }}
      </v-btn>
    </template>

    <v-card data-testid="full-compass-calibration-dialog">
      <v-card-title
        class="text-h5 grey lighten-2 black--text"
        data-testid="full-compass-calibration-title"
      >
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
        <span v-else-if="state === states.CALIBRATING" data-testid="full-compass-calibration-instructions">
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
          v-if="status_text"
          :type="status_type"
          data-testid="full-compass-calibration-status"
        >
          {{ status_text }}
        </v-alert>
        <v-simple-table v-if="Object.keys(fitness).length">
          <thead>
            <th>{{ t`Compass` }}</th>
            <th>
              {{ t`Fitness (mGauss)` }}
            </th>
          </thead>
          <tbody>
            <tr v-for="(fit, compass_id) of fitness" :key="compass_id" data-testid="full-compass-calibration-fitness">
              <td>{{ compassName(compass_id) }}</td>
              <td>
                <calibrationQualityIndicator :quality="fit" />
              </td>
            </tr>
          </tbody>
        </v-simple-table>
        <v-progress-linear
          v-if="percent && !all_compasses_calibrated"
          v-model="percent"
          color="blue-grey"
          height="25"
          class="mt-5 mb-5"
          data-testid="full-compass-calibration-progress"
        >
          <template #default="{ value }">
            <strong>{{ Math.ceil(value) }}%</strong>
          </template>
        </v-progress-linear>

        <StatusTextWatcher :filter="/.*/" :style="`display : ${status_type === 'error' ? 'block' : 'none'};`" />
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn
          v-if="state !== states.CALIBRATING && state !== states.FAILED"
          color="primary"
          :disabled="!compass_mask || priority_change_pending"
          data-testid="full-compass-calibration-calibrate-button"
          @click="calibrate()"
        >
          {{ t`Calibrate` }}
        </v-btn>
        <v-btn
          v-if="state === states.DONE"
          color="primary"
          data-testid="full-compass-calibration-dismiss-button"
          @click="dismiss"
        >
          {{ t`Dismiss` }}
        </v-btn>
        <RebootButton :force="priority_change_pending" />
        <v-btn
          v-if="state == states.CALIBRATING"
          color="red"
          data-testid="full-compass-calibration-cancel-button"
          @click="cancelCalibration()"
        >
          {{ t`Cancel` }}
        </v-btn>
        <v-btn
          v-if="state == states.FAILED"
          color="primary"
          data-testid="full-compass-calibration-ok-button"
          @click="reset()"
        >
          {{ t`Ok` }}
        </v-btn>
        <v-spacer />
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { PropType } from 'vue'

import RebootButton from '@/components/utils/RebootButton.vue'
import mavlink2rest from '@/libs/MAVLink2Rest'
import Listener from '@/libs/MAVLink2Rest/Listener'
import {
  MagCalStatus, MavCmd, MAVLinkType, MavResult,
} from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import autopilot_data from '@/store/autopilot'
import { Dictionary } from '@/types/common'
import { deviceId } from '@/utils/deviceid_decoder'

import CalibrationQualityIndicator from './CalibrationQualityIndicator.vue'
import { compassFromPrioritySlot, compassPriorityChangePending } from './compassPriority'

enum states {
  IDLE,
  CALIBRATING,
  DONE,
  FAILED,
}

function failureReason(status: MagCalStatus): string {
  switch (status) {
    case MagCalStatus.MAG_CAL_FAILED:
      return t`failed`
    case MagCalStatus.MAG_CAL_BAD_ORIENTATION:
      return t`bad orientation`
    case MagCalStatus.MAG_CAL_BAD_RADIUS:
      return t`bad radius`
    default:
      return status
  }
}

export default {
  name: 'FullCompassCalibrator',
  components: {
    CalibrationQualityIndicator,
    RebootButton,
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
      status_type: '' as string | undefined,
      status_text: '' as string | undefined,
      percent: 0,
      state: states.IDLE,
      progress_listener: undefined as Listener | undefined,
      report_listener: undefined as Listener | undefined,
      fitness: {} as Dictionary<number>,
    }
  },
  computed: {
    states() {
      return states
    },
    compasses_calibrated(): number {
      return Object.keys(this.fitness).length
    },
    // Only the compasses selected in compass_mask are calibrated
    compasses_to_calibrate(): number {
      return this.compass_mask.toString(2).replace(/0/g, '').length
    },
    all_compasses_calibrated(): boolean {
      return this.compasses_calibrated > 0 && this.compasses_calibrated === this.compasses_to_calibrate
    },
    priority_change_pending(): boolean {
      return compassPriorityChangePending(this.compass_mask)
    },
  },
  watch: {
    all_compasses_calibrated(newValue) {
      if (newValue) {
        this.calibrationFinished()
      }
    },
    dialog(newValue) {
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
  beforeMount() {
    this.state = states.IDLE
    this.fitness = {}
    this.cleanup()
  },
  beforeDestroy() {
    clearTimeout(this.position_check_timeout)
    this.progress_listener?.discard()
  },
  methods: {
    compassName(compass_id: string): string {
      return compassFromPrioritySlot(this.compasses, Number(compass_id))?.deviceName ?? t`unknown`
    },
    reset() {
      this.state = states.IDLE
      this.cleanup()
      this.fitness = {}
    },
    dismiss() {
      this.state = states.IDLE
      this.dialog = false
      this.cleanup()
      this.fitness = {}
    },
    cleanup() {
      this.progress_listener?.discard()
      this.report_listener?.discard()
      this.percent = 0
      this.status_type = undefined
      this.status_text = undefined
    },
    calibrationFinished() {
      this.cleanup()
      this.status_type = 'success'
      this.status_text = 'Calibration finished'
      this.state = states.DONE
      autopilot_data.setRebootRequired(true)
    },
    calibrationFailed(reason: string) {
      this.status_text = `Calibration failed: ${reason}`
      this.status_type = 'error'
      this.state = states.FAILED
      this.progress_listener?.discard()
      this.report_listener?.discard()
    },
    async cancelCalibration() {
      mavlink2rest.sendCommandLong(MavCmd.MAV_CMD_DO_CANCEL_MAG_CAL)
      const ack = await mavlink2rest.waitForAck(MavCmd.MAV_CMD_DO_CANCEL_MAG_CAL)
      if (ack.result.type !== MavResult.MAV_RESULT_ACCEPTED) {
        throw new Error(`Unexpected response trying to cancel calibration: ${ack.result.type}`)
      }
      this.percent = 0
      this.status_text = 'Calibration cancelled'
      this.status_type = 'warning'
      this.progress_listener?.discard()
      this.state = states.FAILED
    },
    async calibrate() {
      this.fitness = {}
      this.status_text = undefined
      this.state = states.CALIBRATING
      mavlink2rest.sendCommandLong(
        MavCmd.MAV_CMD_DO_START_MAG_CAL,
        this.compass_mask,
        0,
        1, // auto-save calibration
      )
      try {
        const ack = await mavlink2rest.waitForAck(MavCmd.MAV_CMD_DO_START_MAG_CAL)
        if (ack.result.type !== MavResult.MAV_RESULT_ACCEPTED) {
          throw new Error(`Unexpected response: ${ack.result.type}`)
        }
        this.progress_listener = mavlink2rest.startListening(MAVLinkType.MAG_CAL_PROGRESS).setCallback(
          (message) => {
            this.percent = Math.max(message.message.completion_pct, 0.01)
          },
        ).setFrequency(0)
        this.report_listener = mavlink2rest.startListening(MAVLinkType.MAG_CAL_REPORT).setCallback(
          (message) => {
            const status = message.message.cal_status.type
            if (status !== MagCalStatus.MAG_CAL_SUCCESS) {
              this.calibrationFailed(failureReason(status))
              return
            }
            // we need to use Vue.set when adding a key to a dict to ensure reactivity...
            Vue.set(this.fitness, message.message.compass_id, message.message.fitness)
          },
        ).setFrequency(0)
      } catch (error) {
        this.calibrationFailed(`${error}`)
      }
    },

  },
}
</script>
