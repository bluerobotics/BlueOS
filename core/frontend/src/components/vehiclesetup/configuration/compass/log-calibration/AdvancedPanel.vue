<template>
  <v-expansion-panels :value="value" class="mt-4 advanced-panels" @change="$emit('input', $event)">
    <v-expansion-panel>
      <v-expansion-panel-header>
        {{ t`Advanced` }}
      </v-expansion-panel-header>
      <v-expansion-panel-content eager>
        <log-scan-table
          :entries="entries"
          :selected-path="selectedPath"
          :scanning="scanning"
          :noun="noun"
          @scan="$emit('scan', $event)"
        />
        <div class="d-flex flex-wrap align-center mb-2 scan-controls">
          <v-btn v-if="scanning" small @click="$emit('cancel-scan')">
            {{ t`Cancel scan` }}
          </v-btn>
          <div class="d-flex align-center">
            <v-checkbox
              :input-value="fitMotor"
              :label="t`Fit motor (current) compensation`"
              :disabled="motorBlocker !== null"
              hide-details
              class="mt-0"
              @change="$emit('update:fitMotor', $event)"
            />
            <v-icon v-if="motorBlocker" v-tooltip="motorBlocker" small class="ml-1">
              mdi-information-outline
            </v-icon>
          </div>
        </div>

        <template v-if="result && plan">
          <fit-metrics-table
            :compasses="compasses"
            :compass-names="compassNames"
            :fit-choices="fitChoices"
            :level-only="result.levelOnly"
            @fit-choice="setFitChoice"
          />

          <v-alert
            v-if="low_coverage_text"
            v-tooltip="low_coverage_tooltip"
            type="warning"
            text
            dense
            class="mt-2"
          >
            {{ low_coverage_text }}
          </v-alert>

          <v-alert
            v-for="row in orientationRows"
            :key="`orientation-${row.instance}`"
            type="warning"
            text
            dense
            class="mt-2"
          >
            {{ row.text }}
            <v-radio-group
              :value="orientationChoices[row.instance]"
              :dark="$vuetify.theme.dark"
              :light="!$vuetify.theme.dark"
              dense
              hide-details
              class="mt-1"
              @change="$emit('orientation-choice', row.instance, $event)"
            >
              <v-radio value="keep" color="warning" :label="row.keep" />
              <v-radio value="change" color="warning" :label="row.change" />
            </v-radio-group>
          </v-alert>

          <v-alert v-if="warnings.length" type="info" text dense class="mt-2">
            <ul>
              <li v-for="warning in warnings" :key="warning">
                {{ warning }}
              </li>
            </ul>
          </v-alert>
          <v-alert v-if="plan.blockers.length" type="warning" text dense class="mt-2">
            {{ t`Why the calibration can't be applied:` }}
            <ul>
              <li v-for="(blocker, index) in plan.blockers" :key="index">
                {{ blocker }}
              </li>
            </ul>
          </v-alert>
          <div v-for="note in slot_notes" :key="note" class="mt-2 text-body-2">
            {{ note }}
          </div>
          <v-simple-table dense class="mt-2 param-table nowrap-table">
            <thead>
              <tr>
                <th>{{ t`Parameter` }}</th>
                <th>{{ t`Current` }}</th>
                <th>{{ t`New` }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in plan.rows" :key="row.name" :class="{ 'font-weight-bold': row.changed }">
                <td>{{ row.name }}</td>
                <td>{{ row.current ?? '--' }}</td>
                <td>{{ row.value }}</td>
              </tr>
            </tbody>
          </v-simple-table>
        </template>
      </v-expansion-panel-content>
    </v-expansion-panel>
  </v-expansion-panels>
</template>

<script lang="ts">
import type { AlternativeKind, CompassFit, FitResult } from '@bluerobotics/magfit'
import { lowCoverage } from '@bluerobotics/magfit'
import { t } from 'ttag'
import Vue, { PropType } from 'vue'

import type { CalibrationPlan, OrientationChoice } from '@/libs/magfit/apply'
import { CompassName, compassTitle } from '@/libs/magfit/compassNames'
import { ScanEntry } from '@/libs/magfit/logScan'
import { replacedCalibrationText, RunNoun } from '@/libs/magfit/wording'
import decode from '@/utils/deviceid_decoder'

import FitMetricsTable from './FitMetricsTable.vue'
import LogScanTable from './LogScanTable.vue'
import { OrientationRow } from './types'

export default Vue.extend({
  name: 'AdvancedPanel',
  components: {
    FitMetricsTable,
    LogScanTable,
  },
  props: {
    // The open panel, of v-expansion-panels
    value: {
      type: Number as PropType<number | undefined>,
      default: undefined,
    },
    entries: {
      type: Array as PropType<ScanEntry[]>,
      required: true,
    },
    selectedPath: {
      type: String as PropType<string | null>,
      default: null,
    },
    scanning: {
      type: Boolean,
      default: false,
    },
    fitMotor: {
      type: Boolean,
      default: false,
    },
    motorBlocker: {
      type: String as PropType<string | null>,
      default: null,
    },
    // With the chosen alternatives
    result: {
      type: Object as PropType<FitResult | null>,
      default: null,
    },
    plan: {
      type: Object as PropType<CalibrationPlan | null>,
      default: null,
    },
    // The result's compasses in the vehicle's priority order
    compasses: {
      type: Array as PropType<CompassFit[]>,
      required: true,
    },
    compassNames: {
      type: Array as PropType<CompassName[]>,
      required: true,
    },
    fitChoices: {
      type: Object as PropType<Record<number, AlternativeKind | undefined>>,
      required: true,
    },
    orientationRows: {
      type: Array as PropType<OrientationRow[]>,
      required: true,
    },
    orientationChoices: {
      type: Object as PropType<Record<number, OrientationChoice | undefined>>,
      required: true,
    },
    noun: {
      type: String as PropType<RunNoun>,
      required: true,
    },
  },
  computed: {
    low_coverage_text(): string | null {
      const coverage = this.result && this.plan ? lowCoverage(this.result, this.plan.applied) : null
      if (coverage === null) {
        return null
      }
      const percent = Math.round(100 * coverage)
      return t`The log covers only ${percent}% of orientations, the offsets may be inaccurate.`
    },
    low_coverage_tooltip(): string {
      return t`Record a log rotating the vehicle through all headings, pitched and rolled, for a better result.`
    },
    warnings(): string[] {
      if (!this.plan) {
        return []
      }
      const replaced = this.plan.replacedCalibrations
        .map((instance) => replacedCalibrationText(this.noun, compassTitle(this.compassNames, instance)))
      return [...replaced, ...this.plan.warnings]
    },
    // The compasses that are in another slot on the vehicle than in the log
    slot_notes(): string[] {
      return (this.plan?.slotMap ?? []).filter(({ instance, slot }) => instance !== slot)
        .map(({ instance, slot, devId }) => {
          const name = decode('COMPASS_DEV_ID', devId).deviceName
          const chip = name && name !== 'UNKNOWN' ? name : t`Compass ${instance}`
          return t`${chip} (slot ${instance} in the log) -> slot ${slot}`
        })
    },
  },
  methods: {
    setFitChoice(instance: number, choice: AlternativeKind | undefined): void {
      this.$emit('fit-choice', instance, choice)
    },
  },
})
</script>

<style scoped>
.scan-controls {
  gap: 16px;
}

.nowrap-table th,
.nowrap-table td {
  white-space: nowrap;
}

.param-table td {
  font-family: monospace;
}

/* A flex item doesn't shrink below its content without this, so the wide tables would be clipped, not scrolled */
.advanced-panels :deep(.v-expansion-panel-content__wrap) {
  min-width: 0;
}
</style>
