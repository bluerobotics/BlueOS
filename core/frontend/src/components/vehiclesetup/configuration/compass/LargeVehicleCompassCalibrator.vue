<template>
  <v-dialog
    v-model="dialog"
    width="600"
  >
    <template #activator="{ on, attrs }">
      <v-btn
        color="primary"
        class="start-btn"
        v-bind="attrs"
        v-on="on"
      >
        {{ t`Start Large Vehicle Calibration` }}
      </v-btn>
    </template>

    <v-card>
      <v-card-title class="text-h5 grey lighten-2 black--text">
        {{ t`Large Vehicle Compass Calibration` }}
      </v-card-title>
      <v-card-text>
        {{ t`A valid global region/position is required to estimate the local world magnetic field.` }}
        <auto-coordinate-detector
          v-model="coordinates"
        />
        <compass-mask-picker v-model="compass_mask" :devices="compasses" />
        <v-alert
          text
          color="primary"
          class="mt-3"
        >
          <div class="d-flex align-center">
            <img
              :src="north_image"
              width="72"
              height="72"
              class="mr-4"
              alt="North"
              data-testid="large-vehicle-calibration-north"
            >
            {{ t`Point the vehicle North, then press Calibrate.` }}
          </div>
        </v-alert>
        <v-divider />
        <v-alert
          v-if="display.text"
          :type="display.type"
        >
          {{ display.text }}
        </v-alert>
        <StatusTextWatcher :style="`display : ${display.type === 'error' ? 'block' : 'none'};`" />
      </v-card-text>
      <v-card-actions class="justify-center">
        <v-btn color="primary" :disabled="display.calibrating || !compass_mask || !coordinates" @click="calibrate()">
          {{ t`Calibrate` }}
        </v-btn>
        <reboot-button />
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import north_image from '@/assets/img/configuration/compass/north.svg'
import StatusTextWatcher from '@/components/common/StatusTextWatcher.vue'
import RebootButton from '@/components/utils/RebootButton.vue'
import autopilot_data from '@/store/autopilot'
import { deviceId } from '@/utils/deviceid_decoder'

import {
  CalibrationController, CalibrationDisplay, CalibrationKind, NO_DISPLAY,
} from '../../calibration'

export default Vue.extend({
  name: 'LargeVehicleCompassCalibrator',
  components: {
    StatusTextWatcher,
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
      north_image,
      coordinates: undefined as { lat: number, lon: number } | undefined,
      compass_mask: 0,
      controller: null as CalibrationController | null,
      display: NO_DISPLAY as CalibrationDisplay,
    }
  },
  computed: {
  },
  watch: {
    dialog(open: boolean) {
      if (!open) {
        this.controller?.dismiss()
      }
    },
  },
  mounted() {
    this.controller = new CalibrationController(CalibrationKind.LARGE_VEHICLE_COMPASS, {
      show: (display) => { this.display = display },
      rebootRequired: () => { autopilot_data.setRebootRequired(true) },
      resume: () => { this.dialog = true },
    })
  },
  beforeDestroy() {
    this.controller?.stop()
  },
  methods: {
    calibrate() {
      this.controller?.start({
        compass_mask: this.compass_mask,
        latitude: this.coordinates?.lat,
        longitude: this.coordinates?.lon,
      })
    },
  },
})
</script>
<style scoped>
/* This label is the longest of the calibration buttons and a button never
   shrinks below its text, so let it wrap instead of outgrowing the card */
.start-btn {
  max-width: 100%;
  height: auto;
  min-height: 36px;
  padding: 6px 16px;
}

.start-btn ::v-deep .v-btn__content {
  white-space: normal;
  flex: 1 1 auto;
}
</style>
