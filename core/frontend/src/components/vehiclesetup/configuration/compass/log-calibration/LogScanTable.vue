<template>
  <v-simple-table dense class="mb-2 nowrap-table">
    <thead>
      <tr>
        <th>{{ t`Log` }}</th>
        <th>{{ date_header }}</th>
        <th>{{ t`Length` }}</th>
        <th>{{ t`Size` }}</th>
        <th>{{ t`Status` }}</th>
        <th />
      </tr>
    </thead>
    <tbody>
      <tr v-for="entry in entries" :key="entry.file.path">
        <td>
          {{ entry.file.name }}
          <v-icon v-if="entry.file.path === selectedPath" small color="success">
            mdi-check
          </v-icon>
        </td>
        <td>{{ entryDateText(entry) }}</td>
        <td>{{ durationText(entry.summary?.durationMs) }}</td>
        <td>{{ formatSize(entry.file.size) }}</td>
        <td class="status-cell">
          <v-progress-linear
            v-if="entry.status === 'scanning'"
            :value="100 * entry.bytesRead / entry.file.size"
            height="6"
          />
          <span v-else-if="entry.status === 'queued'">{{ t`Queued` }}</span>
          <span v-else-if="entry.status === 'cancelled'">{{ t`Cancelled` }}</span>
          <span v-else-if="entry.status === 'skipped'">{{ skipText(entry) }}</span>
          <span
            v-else-if="entry.status === 'error' && entry.error"
            v-tooltip="entry.error"
            class="error--text"
          >
            {{ t`Failed` }}
          </span>
          <span v-else-if="entry.status === 'error'" class="error--text">
            {{ t`Failed` }}
          </span>
          <span v-else-if="isUsable(entry)">
            {{ entry.score ? scoreText(entry.score) : '' }}
            <span v-if="entry.cached" v-tooltip="t`Summary from a previous scan`">*</span>
          </span>
          <span v-else-if="unusableReason(entry)" v-tooltip="unusableReason(entry)" class="warning--text">
            {{ t`Not usable` }}
          </span>
          <span v-else class="warning--text">
            {{ t`Not usable` }}
          </span>
        </td>
        <td class="text-right">
          <v-btn v-if="canScan(entry)" x-small :disabled="scanning" @click="$emit('scan', entry)">
            {{ t`Scan` }}
          </v-btn>
        </td>
      </tr>
    </tbody>
  </v-simple-table>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import {
  durationText, entryDateText, formatSize, scoreText, skipText, unusableReason,
} from '@/libs/magfit/fitText'
import { ScanEntry } from '@/libs/magfit/logScan'
import { runDateHeader, RunNoun } from '@/libs/magfit/wording'

export default Vue.extend({
  name: 'LogScanTable',
  props: {
    entries: {
      type: Array as PropType<ScanEntry[]>,
      required: true,
    },
    // Of the log in use, null if none
    selectedPath: {
      type: String as PropType<string | null>,
      default: null,
    },
    scanning: {
      type: Boolean,
      default: false,
    },
    noun: {
      type: String as PropType<RunNoun>,
      required: true,
    },
  },
  computed: {
    date_header(): string {
      return runDateHeader(this.noun)
    },
  },
  methods: {
    durationText,
    entryDateText,
    formatSize,
    scoreText,
    skipText,
    unusableReason,
    isUsable(entry: ScanEntry): boolean {
      return entry.status === 'done' && (entry.score?.score ?? -1) >= 0
    },
    canScan(entry: ScanEntry): boolean {
      return ['skipped', 'error', 'cancelled'].includes(entry.status)
    },
  },
})
</script>

<style scoped>
.status-cell {
  min-width: 140px;
}

.nowrap-table th,
.nowrap-table td {
  white-space: nowrap;
}
</style>
