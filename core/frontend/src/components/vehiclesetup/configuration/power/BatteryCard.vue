<template>
  <v-card class="battery-card mb-4" elevation="2">
    <v-card-title class="d-flex align-center">
      <v-icon left>
        mdi-battery
      </v-icon>
      {{ title }}
      <v-spacer />
      <span v-if="voltage != null" class="subtitle-1">
        {{ voltage.toFixed(2) }} V / {{ (current ?? 0).toFixed(2) }} A
      </span>
    </v-card-title>
    <v-card-text>
      <v-alert
        v-if="reboot_required"
        type="warning"
        dense
        text
        class="mb-3 caption"
      >
        <div class="d-flex align-center">
          <span class="flex-grow-1">
            <!-- eslint-disable-next-line max-len -->
            {{ t`Some changes require a reboot of the autopilot before they take effect. Parameters may stay unavailable until the autopilot reboots.` }}
          </span>
          <reboot-button class="ml-2" />
        </div>
      </v-alert>

      <v-row dense align="center">
        <v-col cols="12" sm="5" class="label-col text-sm-right">
          <parameter-label :label="t`Battery Monitor`" :param="monitorParam" />
        </v-col>
        <v-col cols="12" sm="7">
          <inline-parameter-editor
            v-if="monitorParam"
            :param="monitorParam"
            :auto-set="true"
          />
          <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
        </v-col>
      </v-row>

      <template v-if="monitor_enabled">
        <v-divider class="my-2" />

        <v-row dense align="center">
          <v-col cols="12" sm="5" class="label-col text-sm-right">
            {{ t`Power Sensor` }}
          </v-col>
          <v-col cols="12" sm="7">
            <v-select
              v-if="sensor_params_available"
              v-model="selected_sensor"
              :items="sensor_options"
              dense
              hide-details
              @change="applySensorPreset"
            />
            <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
          </v-col>
        </v-row>

        <v-btn
          text
          x-small
          class="mt-2"
          @click="show_advanced = !show_advanced"
        >
          <v-icon left x-small>
            {{ show_advanced ? 'mdi-chevron-up' : 'mdi-chevron-down' }}
          </v-icon>
          {{ t`${show_advanced ? t`Hide` : t`Show`} Advanced` }}
        </v-btn>

        <v-expand-transition>
          <div v-if="show_advanced">
            <v-divider class="my-2" />

            <v-row dense align="center">
              <v-col cols="12" sm="5" class="label-col text-sm-right">
                <parameter-label :label="t`Voltage Pin`" :param="voltPinParam" />
              </v-col>
              <v-col cols="12" sm="7">
                <inline-parameter-editor
                  v-if="voltPinParam"
                  :param="voltPinParam"
                  :auto-set="true"
                />
                <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
              </v-col>
            </v-row>

            <v-row dense align="center">
              <v-col cols="12" sm="5" class="label-col text-sm-right">
                <parameter-label :label="t`Current Pin`" :param="currPinParam" />
              </v-col>
              <v-col cols="12" sm="7">
                <inline-parameter-editor
                  v-if="currPinParam"
                  :param="currPinParam"
                  :auto-set="true"
                />
                <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
              </v-col>
            </v-row>

            <v-row dense align="center">
              <v-col cols="12" sm="5" class="label-col text-sm-right">
                <parameter-label :label="t`Voltage Multiplier`" :param="voltMultParam" />
              </v-col>
              <v-col cols="12" sm="7" class="d-flex align-center">
                <div class="flex-grow-1">
                  <inline-parameter-editor
                    v-if="voltMultParam"
                    :param="voltMultParam"
                    :auto-set="true"
                  />
                  <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
                </div>
                <v-btn
                  v-if="voltMultParam && voltage != null"
                  x-small
                  color="primary"
                  class="ml-2"
                  @click="show_voltage_calc = true"
                >
                  {{ t`Calculate` }}
                </v-btn>
              </v-col>
            </v-row>

            <v-alert
              v-if="voltMultParam"
              type="info"
              dense
              text
              class="my-1 caption"
            >
              {{ t`If the reported voltage differs from a voltmeter reading, adjust the multiplier.` }}
            </v-alert>

            <v-row dense align="center">
              <v-col cols="12" sm="5" class="label-col text-sm-right">
                <parameter-label :label="t`Amps per Volt`" :param="ampPerVoltParam" />
              </v-col>
              <v-col cols="12" sm="7" class="d-flex align-center">
                <div class="flex-grow-1">
                  <inline-parameter-editor
                    v-if="ampPerVoltParam"
                    :param="ampPerVoltParam"
                    :auto-set="true"
                  />
                  <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
                </div>
                <v-btn
                  v-if="ampPerVoltParam && voltage != null"
                  x-small
                  color="primary"
                  class="ml-2"
                  @click="show_current_calc = true"
                >
                  {{ t`Calculate` }}
                </v-btn>
              </v-col>
            </v-row>

            <v-row dense align="center">
              <v-col cols="12" sm="5" class="label-col text-sm-right">
                <parameter-label :label="t`Amps Offset`" :param="ampOffsetParam" />
              </v-col>
              <v-col cols="12" sm="7" class="d-flex align-center">
                <div class="flex-grow-1">
                  <inline-parameter-editor
                    v-if="ampOffsetParam"
                    :param="ampOffsetParam"
                    :auto-set="true"
                  />
                  <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
                </div>
                <v-btn
                  v-if="can_open_offset_calibration"
                  x-small
                  color="primary"
                  class="ml-2"
                  @click="show_offset_cal = true"
                >
                  {{ t`Calibrate` }}
                </v-btn>
              </v-col>
            </v-row>

            <v-alert
              v-if="ampOffsetParam"
              type="info"
              dense
              text
              class="my-1 caption"
            >
              {{ t`Adjust if the vehicle reports current draw when there is none flowing.` }}
            </v-alert>
          </div>
        </v-expand-transition>
        <v-row dense align="center">
          <v-col cols="12" sm="5" class="label-col text-sm-right">
            <parameter-label :label="t`Battery Capacity`" :param="capacityParam" />
          </v-col>
          <v-col cols="12" sm="7">
            <inline-parameter-editor
              v-if="capacityParam"
              :param="capacityParam"
              :auto-set="true"
            />
            <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
          </v-col>
        </v-row>

        <v-row dense align="center">
          <v-col cols="12" sm="5" class="label-col text-sm-right">
            <parameter-label :label="t`Min Arming Voltage`" :param="armVoltParam" />
          </v-col>
          <v-col cols="12" sm="7">
            <inline-parameter-editor
              v-if="armVoltParam"
              :param="armVoltParam"
              :auto-set="true"
            />
            <span v-else class="caption text--disabled">{{ t`Not available` }}</span>
          </v-col>
        </v-row>

        <v-dialog v-model="show_voltage_calc" max-width="400">
          <v-card class="pa-4">
            <v-card-title class="subtitle-1 font-weight-bold">
              {{ t`Calculate Voltage Multiplier` }}
            </v-card-title>
            <v-card-text>
              <p class="body-2">
                {{ t`Measure battery voltage with an external voltmeter and enter it below.` }}
              </p>
              <v-text-field
                v-model.number="measured_voltage"
                :label="t`Measured Voltage (V)`"
                type="number"
                step="0.01"
                dense
                hide-details
                class="mb-3"
              />
              <div v-if="voltage != null" class="body-2 mb-1">
                <b>{{ t`Vehicle Voltage:` }}</b> {{ voltage.toFixed(3) }} V
              </div>
              <div v-if="voltMultParam" class="body-2">
                <b>{{ t`Current Multiplier:` }}</b> {{ voltMultParam.value }}
              </div>
            </v-card-text>
            <v-card-actions>
              <v-spacer />
              <v-btn text small @click="show_voltage_calc = false">
                {{ t`Cancel` }}
              </v-btn>
              <v-btn
                small
                color="primary"
                :disabled="!can_calculate_voltage"
                @click="calculateVoltageMultiplier"
              >
                {{ t`Calculate &amp; Set` }}
              </v-btn>
            </v-card-actions>
          </v-card>
        </v-dialog>

        <v-dialog v-model="show_current_calc" max-width="400">
          <v-card class="pa-4">
            <v-card-title class="subtitle-1 font-weight-bold">
              {{ t`Calculate Amps per Volt` }}
            </v-card-title>
            <v-card-text>
              <p class="body-2">
                {{ t`Measure current draw with an external current meter and enter it below.` }}
              </p>
              <v-text-field
                v-model.number="measured_current"
                :label="t`Measured Current (A)`"
                type="number"
                step="0.01"
                dense
                hide-details
                class="mb-3"
              />
              <div v-if="current != null" class="body-2 mb-1">
                <b>{{ t`Vehicle Current:` }}</b> {{ current.toFixed(3) }} A
              </div>
              <div v-if="ampPerVoltParam" class="body-2">
                <b>{{ t`Current Amps/Volt:` }}</b> {{ ampPerVoltParam.value }}
              </div>
            </v-card-text>
            <v-card-actions>
              <v-spacer />
              <v-btn text small @click="show_current_calc = false">
                {{ t`Cancel` }}
              </v-btn>
              <v-btn
                small
                color="primary"
                :disabled="!can_calculate_current"
                @click="calculateAmpsPerVolt"
              >
                {{ t`Calculate &amp; Set` }}
              </v-btn>
            </v-card-actions>
          </v-card>
        </v-dialog>

        <v-dialog v-model="show_offset_cal" max-width="400">
          <v-card class="pa-4">
            <v-card-title class="subtitle-1 font-weight-bold">
              {{ t`Calibrate Amps Offset` }}
            </v-card-title>
            <v-card-text>
              <p class="body-2">
                <!-- eslint-disable-next-line max-len -->
                {{ t`Measure current with an external meter and enter it below. The offset is changed so the vehicle reports that current.` }}
              </p>
              <v-text-field
                v-model.number="measured_offset_current"
                :label="t`Measured Current (A)`"
                type="number"
                step="0.01"
                dense
                hide-details
                class="mb-3"
              />
              <div class="body-2 mb-1">
                <template v-if="averaged_offset_current != null">
                  <b>{{ t`Vehicle Current (average of ${offset_sample_count} readings):` }}</b>
                  {{ averaged_offset_current.toFixed(3) }} A
                </template>
                <template v-else>
                  <b>{{ t`Vehicle Current:` }}</b>
                  <span class="caption text--secondary">
                    {{ t`Averaging vehicle current, keep the load steady…` }}
                  </span>
                </template>
              </div>
              <div v-if="ampOffsetParam" class="body-2 mb-1">
                <b>{{ t`Present Offset:` }}</b> {{ ampOffsetParam.value.toFixed(4) }} V
              </div>
              <div v-if="calibrated_amp_offset != null" class="body-2">
                <b>{{ t`New Offset:` }}</b> {{ calibrated_amp_offset.toFixed(4) }} V
              </div>
              <v-alert
                v-if="offset_leaves_preset"
                type="warning"
                dense
                text
                class="mt-3 mb-0 caption"
              >
                {{ t`The power sensor will then show as "Other".` }}
                {{ t`Selecting a preset again will overwrite the calibrated offset.` }}
              </v-alert>
            </v-card-text>
            <v-card-actions>
              <v-spacer />
              <v-btn text small @click="show_offset_cal = false">
                {{ t`Cancel` }}
              </v-btn>
              <v-btn
                small
                color="primary"
                :disabled="!can_calibrate_offset"
                @click="calibrateAmpOffset"
              >
                {{ t`Calibrate &amp; Set` }}
              </v-btn>
            </v-card-actions>
          </v-card>
        </v-dialog>
      </template>
    </v-card-text>
  </v-card>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { PropType } from 'vue'

import mavlink2rest from '@/libs/MAVLink2Rest'
import autopilot_data from '@/store/autopilot'
import Parameter from '@/types/autopilot/parameter'

import BATT_MONITOR_ANALOG_VOLTAGE_AND_CURRENT from './constants'

interface SensorPreset {
  text: string
  voltPin: number
  currPin: number
  voltMult: number
  ampPerVolt: number
  ampOffset: number
  ampOffsetRange?: [number, number]
}

const SENSOR_PRESETS: SensorPreset[] = [
  {
    text: t`Power Module 90A`,
    voltPin: 2,
    currPin: 3,
    voltMult: 10.1,
    ampPerVolt: 17.0,
    ampOffset: 0,
  },
  {
    text: t`Power Module HV`,
    voltPin: 2,
    currPin: 3,
    voltMult: 12.02,
    ampPerVolt: 39.877,
    ampOffset: 0,
  },
  {
    text: t`3DR Iris`,
    voltPin: 2,
    currPin: 3,
    voltMult: 12.02,
    ampPerVolt: 17.0,
    ampOffset: 0,
  },
  {
    text: 'Blue Robotics Power Sense Module',
    voltPin: 2,
    currPin: 3,
    voltMult: 11.000,
    ampPerVolt: 37.8788,
    ampOffset: 0.330,
  },
  {
    text: 'Navigator w/ Blue Robotics Power Sense Module or PowerSwitch (R2)',
    voltPin: 5,
    currPin: 4,
    voltMult: 11.000,
    ampPerVolt: 37.8788,
    ampOffset: 0.330,
    // Detection window only. Selecting this preset still writes ampOffset.
    ampOffsetRange: [0.305, 0.33],
  },
  {
    text: 'Navigator w/ Blue Robotics PowerSwitch (R1)',
    voltPin: 5,
    currPin: 4,
    voltMult: 11.000,
    ampPerVolt: 100.0,
    ampOffset: 1.64,
  },
  {
    text: 'Navigator w/ Blue Robotics Power Module',
    voltPin: 5,
    currPin: 4,
    voltMult: 16.6809,
    ampPerVolt: 37.8788,
    ampOffset: 0.330,
  },
]

// Counted in received SYS_STATUS messages, not time, so a stalled telemetry stream adds no samples
const OFFSET_SAMPLE_WINDOW = 10

function findSensorPreset(text: string | null): SensorPreset | undefined {
  return SENSOR_PRESETS.find((preset) => preset.text === text)
}

function presetOffsetRange(preset: SensorPreset): [number, number] {
  return preset.ampOffsetRange ?? [preset.ampOffset, preset.ampOffset]
}

export default Vue.extend({
  name: 'BatteryCard',
  components: {
    'inline-parameter-editor': () => import('@/components/parameter-editor/InlineParameterEditor.vue'),
    ParameterLabel: () => import('@/components/parameter-editor/ParameterLabel.vue'),
    'reboot-button': () => import('@/components/utils/RebootButton.vue'),
  },
  props: {
    title: { type: String, required: true },
    monitorParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    capacityParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    armVoltParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    voltPinParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    currPinParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    voltMultParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    ampPerVoltParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    ampOffsetParam: { type: Object as PropType<Parameter | undefined>, default: undefined },
    voltage: { type: Number as PropType<number | undefined>, default: undefined },
    current: { type: Number as PropType<number | undefined>, default: undefined },
    currentTimestamp: { type: Number as PropType<number | undefined>, default: undefined },
  },
  data() {
    return {
      selected_sensor: null as string | null,
      show_advanced: false,
      show_voltage_calc: false,
      show_current_calc: false,
      show_offset_cal: false,
      measured_voltage: null as number | null,
      measured_current: null as number | null,
      measured_offset_current: null as number | null,
      offset_current_samples: [] as number[],
    }
  },
  computed: {
    reboot_required(): boolean {
      return autopilot_data.reboot_required
    },
    monitor_enabled(): boolean {
      return this.monitorParam != null && this.monitorParam.value !== 0
    },
    sensor_params_available(): boolean {
      return [
        this.voltPinParam,
        this.currPinParam,
        this.voltMultParam,
        this.ampPerVoltParam,
        this.ampOffsetParam,
      ].every((param) => param != null)
    },
    sensor_options(): string[] {
      return [...SENSOR_PRESETS.map((p) => p.text), 'Other']
    },
    can_calculate_voltage(): boolean {
      return this.measured_voltage != null && this.measured_voltage > 0
        && this.voltage != null && this.voltage !== 0
    },
    can_calculate_current(): boolean {
      return this.measured_current != null && this.measured_current > 0
        && this.current != null && this.current !== 0
    },
    can_open_offset_calibration(): boolean {
      // BATT_AMP_OFFSET only applies to ArduPilot's analog voltage and current backend
      return this.ampOffsetParam != null && this.current != null
        && this.monitorParam?.value === BATT_MONITOR_ANALOG_VOLTAGE_AND_CURRENT
    },
    offset_sample_count(): number {
      return this.offset_current_samples.length
    },
    averaged_offset_current(): number | null {
      const samples = this.offset_current_samples
      if (samples.length < OFFSET_SAMPLE_WINDOW) return null
      return samples.reduce((sum, sample) => sum + sample, 0) / samples.length
    },
    calibrated_amp_offset(): number | null {
      const current = this.averaged_offset_current
      if (!this.can_calibrate_offset || current == null) return null
      return this.ampOffsetParam!.value + (current - this.measured_offset_current!) / this.ampPerVoltParam!.value
    },
    can_calibrate_offset(): boolean {
      return this.measured_offset_current != null && Number.isFinite(this.measured_offset_current)
        && this.averaged_offset_current != null
        && this.ampOffsetParam != null
        && this.ampPerVoltParam != null && this.ampPerVoltParam.value !== 0
    },
    offset_leaves_preset(): boolean {
      const preset = findSensorPreset(this.selected_sensor)
      if (!preset || this.calibrated_amp_offset == null) return false
      const [offsetMin, offsetMax] = presetOffsetRange(preset)
      return this.calibrated_amp_offset < offsetMin || this.calibrated_amp_offset > offsetMax
    },
    sensor_fingerprint(): string {
      return [
        this.voltPinParam?.value,
        this.currPinParam?.value,
        this.voltMultParam?.value,
        this.ampPerVoltParam?.value,
        this.ampOffsetParam?.value,
      ].join(',')
    },
  },
  watch: {
    monitor_enabled: {
      immediate: true,
      handler() {
        if (this.monitor_enabled) {
          this.detectCurrentSensor()
        }
      },
    },
    sensor_fingerprint() { this.detectCurrentSensor() },
    show_offset_cal(open: boolean) {
      this.offset_current_samples = []
      if (open) {
        this.measured_offset_current = null
      }
    },
    // Readings taken under a previous offset or scale would be applied to the new one
    'ampOffsetParam.value': function onAmpOffsetChange() {
      this.offset_current_samples = []
    },
    'ampPerVoltParam.value': function onAmpPerVoltChange() {
      this.offset_current_samples = []
    },
    currentTimestamp() {
      if (!this.show_offset_cal || this.current == null || !Number.isFinite(this.current)) return
      this.offset_current_samples = [...this.offset_current_samples, this.current].slice(-OFFSET_SAMPLE_WINDOW)
    },
  },
  methods: {
    detectCurrentSensor() {
      if (!this.voltPinParam || !this.currPinParam || !this.voltMultParam || !this.ampPerVoltParam) {
        return
      }
      const ampOffset = this.ampOffsetParam?.value ?? 0
      for (const preset of SENSOR_PRESETS) {
        const [offsetMin, offsetMax] = presetOffsetRange(preset)
        if (preset.voltPin === this.voltPinParam.value
          && preset.currPin === this.currPinParam.value
          && preset.voltMult === this.voltMultParam.value
          && preset.ampPerVolt === this.ampPerVoltParam.value
          && ampOffset >= offsetMin && ampOffset <= offsetMax) {
          this.selected_sensor = preset.text
          return
        }
      }
      this.selected_sensor = 'Other'
      this.show_advanced = true
    },
    applySensorPreset(selected: string) {
      const preset = findSensorPreset(selected)
      if (!preset) return

      const { system_id } = autopilot_data
      if (this.voltPinParam) mavlink2rest.setParam(this.voltPinParam.name, preset.voltPin, system_id)
      if (this.currPinParam) mavlink2rest.setParam(this.currPinParam.name, preset.currPin, system_id)
      if (this.voltMultParam) mavlink2rest.setParam(this.voltMultParam.name, preset.voltMult, system_id)
      if (this.ampPerVoltParam) mavlink2rest.setParam(this.ampPerVoltParam.name, preset.ampPerVolt, system_id)
      if (this.ampOffsetParam) mavlink2rest.setParam(this.ampOffsetParam.name, preset.ampOffset, system_id)
    },
    calculateVoltageMultiplier() {
      if (!this.can_calculate_voltage || !this.voltMultParam) return
      const newMult = this.measured_voltage! * this.voltMultParam.value / this.voltage!
      mavlink2rest.setParam(this.voltMultParam.name, newMult, autopilot_data.system_id)
      this.show_voltage_calc = false
      this.measured_voltage = null
    },
    calculateAmpsPerVolt() {
      if (!this.can_calculate_current || !this.ampPerVoltParam) return
      const newApv = this.measured_current! * this.ampPerVoltParam.value / this.current!
      mavlink2rest.setParam(this.ampPerVoltParam.name, newApv, autopilot_data.system_id)
      this.show_current_calc = false
      this.measured_current = null
    },
    calibrateAmpOffset() {
      if (this.calibrated_amp_offset == null || !this.ampOffsetParam) return
      mavlink2rest.setParam(this.ampOffsetParam.name, this.calibrated_amp_offset, autopilot_data.system_id)
      this.show_offset_cal = false
    },
  },
})
</script>

<style scoped>
.label-col {
  font-weight: 500;
}
</style>

<style>
.battery-card .v-text-field .v-label,
.battery-card .v-select .v-label {
  display: none;
}
</style>
