<template>
  <div>
    <v-card class="mt-4">
      <v-card-title>
        <h4>{{ t`Select compasses to calibrate` }} </h4>
      </v-card-title>
      <v-card-text>
        <v-row>
          <v-col cols="12">
            <div v-for="device in devices" :key="device.param">
              <v-checkbox
                v-if="calibration_slots[device.param] === undefined"
                :input-value="false"
                dense
                disabled
                :label="device.deviceName"
                data-testid="compass-mask-checkbox-disabled"
                :data-compass-param="device.param"
              />
              <v-checkbox
                v-else
                v-model="selected_devices"
                dense
                :label="device.deviceName"
                :value="device.param"
                :background-color="getCompassColor(calibration_slots[device.param])"
                data-testid="compass-mask-checkbox"
                :data-compass-param="device.param"
                :data-priority-slot="calibration_slots[device.param]"
              />
            </div>
            <p
              v-if="has_unprioritized_devices"
              class="text-caption mb-0"
              data-testid="compass-mask-hint"
            >
              <!-- eslint-disable-next-line max-len -->
              {{ t`Compasses outside the top 3 priorities can't be calibrated. Move them into the top 3 on the compass page to calibrate them.` }}
            </p>
          </v-col>
        </v-row>
      </v-card-text>
    </v-card>
    <v-alert
      v-if="priority_change_pending"
      type="warning"
      class="mt-4"
      data-testid="compass-priority-reboot-warning"
    >
      {{ t`Compass priorities changed. Reboot the autopilot before calibrating.` }}
    </v-alert>
  </div>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import { Dictionary } from '@/types/common'
import { deviceId } from '@/utils/deviceid_decoder'

import {
  calibrationBitmask, compassPriorityChangePending, compassPrioritySlot, reconcileSelection,
} from './compassPriority'

export default Vue.extend({
  name: 'CompassMaskPicker',
  model: {
    prop: 'bitmask',
    event: 'input',
  },
  props: {
    devices: {
      type: Array as PropType<deviceId[]>,
      required: true,
    },
  },
  data() {
    return {
      selected_devices: [] as string[],
      compass_colors: ['#00ff0055', '#0000ff55', '#80008055'],
      last_emitted_bitmask: undefined as number | undefined,
    }
  },
  computed: {
    calibration_slots(): Dictionary<number | undefined> {
      return Object.fromEntries(this.devices.map((device) => [device.param, compassPrioritySlot(device)]))
    },
    has_unprioritized_devices(): boolean {
      return Object.values(this.calibration_slots).some((slot) => slot === undefined)
    },
    priority_change_pending(): boolean {
      return compassPriorityChangePending(calibrationBitmask(this.selected_devices, this.calibration_slots))
    },
  },
  watch: {
    selected_devices() {
      this.emitBitmask()
    },
    calibration_slots(new_slots: Dictionary<number | undefined>, old_slots: Dictionary<number | undefined>) {
      const selection = reconcileSelection(this.selected_devices, new_slots, old_slots)
      if (selection !== undefined) {
        this.selected_devices = selection
        return
      }
      this.emitBitmask()
    },
  },
  mounted() {
    this.selected_devices = this.devices
      .filter((device) => this.calibration_slots[device.param] !== undefined)
      .map((device) => device.param)
  },
  methods: {
    emitBitmask(): void {
      const bitmask = calibrationBitmask(this.selected_devices, this.calibration_slots)
      if (bitmask === this.last_emitted_bitmask) {
        return
      }
      this.last_emitted_bitmask = bitmask
      this.$emit('input', bitmask)
    },
    getCompassColor(slot: number | undefined): string | undefined {
      return slot === undefined ? undefined : this.compass_colors[slot % this.compass_colors.length]
    },
  },
})
</script>
