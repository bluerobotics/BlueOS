<template>
  <v-simple-table dense class="mt-2 nowrap-table">
    <thead>
      <tr>
        <th>{{ t`Compass` }}</th>
        <th>{{ t`Fit` }}</th>
        <th v-tooltip="t`RMS error between the measured and the expected field, in mGauss`">
          {{ t`Error before` }}
        </th>
        <th>{{ t`Error after` }}</th>
        <th v-tooltip="holdout_tooltip">
          {{ t`Hold-out error` }}
        </th>
        <th
          v-tooltip="t`Hold-out error compared to the logged calibration on the same samples`"
          class="improvement-header"
        >
          {{ t`Improvement` }}
        </th>
        <th>{{ t`Coverage` }}</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="compass in compasses" :key="compass.instance">
        <td>
          {{ compassTitle(compassNames, compass.instance) }}
          <span v-if="compassChip(compassNames, compass.instance)" class="text-caption text--secondary">
            {{ compassChip(compassNames, compass.instance) }}
          </span>
        </td>
        <td>
          <div class="d-flex align-center">
            <span v-if="compass.fit.ok" :class="{ 'error--text': !compass.fit.valid }">
              {{ fitTypeText(compass, fitChoice(compass)) }}
            </span>
            <span v-else v-tooltip="compass.fit.message" class="error--text">{{ t`Failed` }}</span>
            <v-tooltip v-if="fit_notes[compass.instance]" bottom max-width="420">
              <template #activator="{ on, attrs }">
                <v-icon
                  small
                  class="ml-1"
                  :color="fit_notes[compass.instance]?.alert ? 'warning' : 'info'"
                  v-bind="attrs"
                  v-on="on"
                >
                  {{ fit_notes[compass.instance]?.alert ? 'mdi-alert-outline' : 'mdi-information-outline' }}
                </v-icon>
              </template>
              <span class="note-text">{{ fit_notes[compass.instance]?.text }}</span>
            </v-tooltip>
            <template v-if="hasIronOptIn(compass)">
              <v-simple-checkbox
                :value="fitChoice(compass) === 'iron'"
                class="ml-2"
                @input="$emit('fit-choice', compass.instance, $event ? 'iron' : undefined)"
              />
              <span class="ml-1">{{ t`Use iron` }}</span>
            </template>
          </div>
        </td>
        <td>{{ formatError(compass.before) }}</td>
        <td>{{ formatError(compass.after) }}</td>
        <td>
          <span v-if="compass.holdout.after !== null" v-tooltip="holdoutBeforeText(compass.holdout)">
            {{ formatError(compass.holdout.after) }}
          </span>
          <span v-else v-tooltip="holdoutErrorText(compass.holdout)">--</span>
        </td>
        <td :class="improvementClass(compass)">
          {{ improvementText(compass.holdout) }}
        </td>
        <td>{{ compass.fit.ok ? `${Math.round(100 * compass.fit.coverage)}%` : '--' }}</td>
      </tr>
    </tbody>
  </v-simple-table>
</template>

<script lang="ts">
import type { AlternativeKind, CompassFit, LevelOnly } from '@bluerobotics/magfit'
import { holdoutImprovement } from '@bluerobotics/magfit'
import Vue, { PropType } from 'vue'

import { compassChip, CompassName, compassTitle } from '@/libs/magfit/compassNames'
import {
  FitNote, fitNote, fitTypeText, formatError, holdoutBeforeText, holdoutErrorText, holdoutTooltip, improvementText,
} from '@/libs/magfit/fitText'

export default Vue.extend({
  name: 'FitMetricsTable',
  props: {
    // In the vehicle's compass priority order, with the chosen alternatives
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
    levelOnly: {
      type: Object as PropType<LevelOnly>,
      required: true,
    },
  },
  computed: {
    holdout_tooltip(): string {
      return holdoutTooltip()
    },
    fit_notes(): Record<number, FitNote | null> {
      const notes: Record<number, FitNote | null> = {}
      for (const compass of this.compasses) {
        notes[compass.instance] = fitNote(compass, this.fitChoice(compass), this.levelOnly)
      }
      return notes
    },
  },
  methods: {
    compassChip,
    compassTitle,
    fitTypeText,
    formatError,
    holdoutBeforeText,
    holdoutErrorText,
    improvementText,
    fitChoice(compass: CompassFit): AlternativeKind | undefined {
      return this.fitChoices[compass.instance] ?? compass.alternatives.find((alternative) => !alternative.optIn)?.kind
    },
    hasIronOptIn(compass: CompassFit): boolean {
      return compass.alternatives.some((alternative) => alternative.kind === 'iron' && alternative.optIn)
    },
    improvementClass(compass: CompassFit): string {
      const gain = holdoutImprovement(compass.holdout)
      if (gain === null) {
        return ''
      }
      return gain > 0 ? 'success--text' : 'error--text'
    },
  },
})
</script>

<style scoped>
.nowrap-table th,
.nowrap-table td {
  white-space: nowrap;
}

.improvement-header {
  min-width: 120px;
}

/* The tooltip content is moved out of the table, but keeps this component's scoped attribute */
.note-text {
  white-space: pre-line;
}
</style>
