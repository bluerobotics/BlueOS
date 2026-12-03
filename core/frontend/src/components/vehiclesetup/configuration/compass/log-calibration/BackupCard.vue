<template>
  <div>
    <v-alert :type="applySucceeded ? 'success' : 'info'" outlined class="mt-2">
      <template v-if="applySucceeded">
        <div class="text-subtitle-1 font-weight-medium">
          {{ t`Calibration applied.` }}
        </div>
        <p class="mb-2">
          {{ applied_text }}
        </p>
      </template>
      <div class="text-body-2">
        {{ saved_text }}
      </div>
      <div v-if="!applySucceeded" class="text-caption text--secondary">
        {{ backup_text }}
      </div>
      <div class="d-flex flex-wrap align-center mt-2 backup-actions">
        <v-btn
          v-if="!unsaved"
          color="primary"
          small
          :outlined="inBrowser"
          :disabled="writing || restoreBlocker !== null"
          @click="openUndo"
        >
          <v-icon left small>
            mdi-undo
          </v-icon>
          {{ t`Undo` }}
        </v-btn>
        <v-btn
          small
          :color="inBrowser || unsaved ? 'primary' : undefined"
          :text="!inBrowser && !unsaved"
          @click="download"
        >
          <v-icon left small>
            mdi-download
          </v-icon>
          {{ t`Download backup` }}
        </v-btn>
      </div>
      <div v-if="restoreBlocker && !unsaved" class="text-caption mt-1">
        {{ restoreBlocker }}
      </div>
    </v-alert>
    <v-dialog v-model="undo_dialog" width="640" scrollable>
      <v-card>
        <v-card-title>{{ t`Undo calibration` }}</v-card-title>
        <v-card-text>
          <v-alert v-if="unconfirmed" type="warning" text dense>
            {{ t`This backup was saved in this browser and can't be confirmed to be from this vehicle.` }}
          </v-alert>
          <v-alert v-if="undo_changed" type="warning" text dense>
            {{ changed_text }}
          </v-alert>
          <v-simple-table dense class="param-table nowrap-table">
            <thead>
              <tr>
                <th>{{ t`Parameter` }}</th>
                <th>{{ t`Current` }}</th>
                <th>{{ t`Restored` }}</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="row in undo_rows"
                :key="row.name"
                :class="{ 'warning--text font-weight-bold': row.changed }"
              >
                <td>{{ row.name }}</td>
                <td>{{ row.current ?? '--' }}</td>
                <td>{{ row.restored }}</td>
              </tr>
            </tbody>
          </v-simple-table>
          <p v-if="undo_missing" class="text-caption mt-2 mb-0">
            {{ t`The vehicle doesn't have the parameters without a current value, they are skipped.` }}
          </p>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn text @click="undo_dialog = false">
            {{ t`Cancel` }}
          </v-btn>
          <v-btn color="primary" :disabled="writing || restoreBlocker !== null" @click="undo">
            {{ t`Undo calibration` }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { PropType } from 'vue'

import {
  CalibrationBackup, downloadBackup, restoreChanges, RestoreRow, VehicleState,
} from '@/libs/magfit/apply'
import { backupText, orientationRebootText } from '@/libs/magfit/fitText'

export default Vue.extend({
  name: 'BackupCard',
  props: {
    backup: {
      type: Object as PropType<CalibrationBackup>,
      required: true,
    },
    // Saved in this browser only, not on the vehicle
    inBrowser: {
      type: Boolean,
      default: false,
    },
    // Saved nowhere, only downloading it keeps it
    unsaved: {
      type: Boolean,
      default: false,
    },
    // A browser backup that can't be confirmed to be from this vehicle
    unconfirmed: {
      type: Boolean,
      default: false,
    },
    vehicle: {
      type: Object as PropType<VehicleState>,
      required: true,
    },
    // Why Undo can't be done, null if it can
    restoreBlocker: {
      type: String as PropType<string | null>,
      default: null,
    },
    writing: {
      type: Boolean,
      default: false,
    },
    applySucceeded: {
      type: Boolean,
      default: false,
    },
    // The applied calibration changed the orientation
    appliedReboot: {
      type: Boolean,
      default: false,
    },
  },
  data() {
    return {
      undo_dialog: false,
    }
  },
  computed: {
    applied_text(): string {
      return this.appliedReboot ? orientationRebootText() : t`It is in use right away, no reboot needed.`
    },
    saved_text(): string {
      if (this.unsaved) {
        return t`The backup of your previous calibration is not saved anywhere yet. Download it to keep a copy.`
      }
      return this.inBrowser
        ? t`Your previous calibration is saved on this computer.`
        : t`Your previous calibration is saved on the vehicle. You can undo anytime from this screen.`
    },
    backup_text(): string {
      return backupText(this.backup)
    },
    changed_text(): string {
      // eslint-disable-next-line max-len
      return t`Some of these values changed after the calibration was applied (another calibration or a manual edit). Undo will overwrite them.`
    },
    undo_rows(): RestoreRow[] {
      return restoreChanges(this.backup, this.vehicle)
    },
    undo_changed(): boolean {
      return this.undo_rows.some((row) => row.changed)
    },
    undo_missing(): boolean {
      return this.undo_rows.some((row) => row.current === null)
    },
  },
  methods: {
    openUndo(): void {
      if (this.restoreBlocker === null) {
        this.undo_dialog = true
      }
    },
    undo(): void {
      this.undo_dialog = false
      this.$emit('undo')
    },
    download(): void {
      downloadBackup(this.backup)
    },
  },
})
</script>

<style scoped>
.backup-actions {
  gap: 8px;
}

.nowrap-table th,
.nowrap-table td {
  white-space: nowrap;
}

.param-table td {
  font-family: monospace;
}
</style>
