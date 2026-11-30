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
              <div
                v-if="calibration_slots[device.param] === undefined"
                v-tooltip="t`Move this compass into the top 3 priorities on the compass page to calibrate it.`"
              >
                <v-checkbox
                  :input-value="false"
                  dense
                  disabled
                  :label="device.deviceName"
                  data-testid="compass-mask-checkbox-disabled"
                  :data-compass-param="device.param"
                />
              </div>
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
          </v-col>
        </v-row>
      </v-card-text>
    </v-card>
  </div>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import { Dictionary } from '@/types/common'
import { deviceId } from '@/utils/deviceid_decoder'

import { compassPrioritySlot } from './compassPriority'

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
      default: () => [],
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
  },
  watch: {
    selected_devices() {
      this.emitBitmask()
    },
    // A compass promoted into PRIO1..3 is selected by default, like on mount, and one that left them is unselected
    calibration_slots(new_slots: Dictionary<number | undefined>, old_slots: Dictionary<number | undefined>) {
      const valid_devices = this.selected_devices.filter((param) => new_slots[param] !== undefined)
      const entered_devices = Object.keys(new_slots).filter((param) => new_slots[param] !== undefined
        && old_slots[param] === undefined && !valid_devices.includes(param))
      if (valid_devices.length !== this.selected_devices.length || entered_devices.length > 0) {
        this.selected_devices = [...valid_devices, ...entered_devices]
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
      const bitmask = this.selected_devices.reduce((acc, param) => {
        const slot = this.calibration_slots[param]
        return slot === undefined ? acc : acc | 1 << slot
      }, 0)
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
