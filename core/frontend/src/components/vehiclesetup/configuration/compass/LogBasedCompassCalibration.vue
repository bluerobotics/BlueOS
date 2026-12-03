<template>
  <v-dialog
    v-model="dialog"
    width="960"
    scrollable
  >
    <template #activator="{ on, attrs }">
      <v-btn
        color="primary"
        v-bind="attrs"
        v-on="on"
      >
        {{ t`Start Log-based Calibration` }}
      </v-btn>
    </template>

    <v-card>
      <v-card-title class="text-h5 grey lighten-2 black--text">
        {{ t`Log-based Compass Calibration` }}
      </v-card-title>
      <v-card-text class="pt-4">
        <v-progress-linear v-if="listing" indeterminate class="mb-4" />
        <v-alert
          v-for="message in folder_error_messages"
          :key="message"
          type="warning"
          dense
        >
          {{ message }}
        </v-alert>
        <v-alert v-if="list_error" type="error" dense>
          {{ list_error }}
        </v-alert>
        <v-alert v-else-if="listed && entries.length === 0" type="info" text>
          <b>{{ t`No logs yet` }}</b>
          <p class="mb-0">
            <!-- eslint-disable-next-line max-len -->
            {{ t`The calibration is fitted from the compass, attitude and battery current of a recorded log. The autopilot records dataflash (.BIN) logs while armed, set LOG_DISARMED to 1 to also record while disarmed, for example while rotating the vehicle by hand. The BlueOS MAVLink router records telemetry (.tlog) logs, which are used when there are no dataflash logs.` }}
          </p>
        </v-alert>

        <template v-else-if="listed">
          <div v-if="scanning" class="mb-3">
            <p class="mb-1">
              {{ scan_progress_text }}
            </p>
            <v-progress-linear :value="100 * scan_resolved / Math.max(1, scan_total)" />
          </div>
          <v-alert v-else-if="usable_dives.length === 0" type="warning" text dense>
            {{ no_usable_text }}
            {{ more_data_hint }}
          </v-alert>

          <div v-if="location_needed" class="d-flex flex-wrap align-center mb-3 location-needed">
            <p class="mb-0 location-text">
              {{ no_position_text }}
            </p>
            <v-text-field v-model="manual_lat" :label="t`Latitude`" type="number" dense hide-details />
            <v-text-field v-model="manual_lon" :label="t`Longitude`" type="number" dense hide-details />
          </div>

          <div v-if="fit_busy" class="mb-3">
            <p class="mb-1">
              {{ fitted_once ? t`Recalculating…` : t`Calibrating…` }}
            </p>
            <v-progress-linear :value="100 * fit_progress" :indeterminate="!fitting" />
          </div>
          <v-alert v-if="fit_error" type="error" dense>
            {{ fit_error }}
          </v-alert>

          <p v-if="chosen_result && plan" class="mb-1 text-subtitle-1">
            {{ header_text }}
          </p>
          <div v-if="location_text && !apply_succeeded" class="mb-2 text-body-2 text--secondary">
            {{ location_text }}
            <v-btn
              v-if="location_editable"
              text
              x-small
              color="primary"
              class="ml-1 text-none"
              @click="toggleLocationOverride"
            >
              {{ location_override ? t`Reset` : t`Change` }}
            </v-btn>
            <div v-if="location_override" class="d-flex flex-wrap align-center mt-1 location-fields">
              <v-text-field v-model="manual_lat" :label="t`Latitude`" type="number" dense hide-details />
              <v-text-field v-model="manual_lon" :label="t`Longitude`" type="number" dense hide-details />
            </div>
          </div>
          <template v-if="chosen_result && plan && !apply_succeeded">
            <v-alert v-if="dive_notes.length" type="info" text dense class="mb-2">
              <div v-for="note in dive_notes" :key="note">
                {{ note }}
              </div>
            </v-alert>
            <compass-verdict-rows :rows="compass_rows" :has-skipped="has_skipped" @tick="setIncluded" />
          </template>

          <dive-picker
            v-if="usable_dives.length && !apply_succeeded"
            :choices="dive_choices"
            :noun="noun"
            @use="useDive"
          />

          <advanced-panel
            v-if="!apply_succeeded"
            v-model="advanced_panel"
            :entries="entries"
            :selected-path="selected_entry?.file.path ?? null"
            :scanning="scanning"
            :fit-motor.sync="fit_motor"
            :motor-blocker="motor_blocker"
            :result="shown_result"
            :plan="plan"
            :compasses="ordered_compasses"
            :compass-names="compass_names"
            :fit-choices="fit_choices"
            :orientation-rows="orientation_rows"
            :orientation-choices="orientation_choices"
            :noun="noun"
            @scan="requestScan"
            @cancel-scan="cancelScan"
            @fit-choice="setFitChoice"
            @orientation-choice="setOrientationChoice"
          />
        </template>

        <v-progress-linear v-if="writing" :value="100 * write_progress" class="mt-2" />
        <v-alert v-if="status_text" :type="status_type" dense class="mt-2">
          {{ status_text }}
        </v-alert>
        <backup-card
          v-if="backup"
          :backup="backup"
          :in-browser="backup_source === 'browser'"
          :unsaved="backup_source === null"
          :unconfirmed="backup_unconfirmed"
          :vehicle="vehicle_state"
          :restore-blocker="restore_blocker"
          :writing="writing"
          :apply-succeeded="apply_succeeded"
          :applied-reboot="applied_reboot"
          @undo="undo"
        />
        <v-dialog v-model="scan_dialog" width="480">
          <v-card>
            <v-card-text class="pt-4">
              {{ scan_confirm_text }}
            </v-card-text>
            <v-card-actions>
              <v-spacer />
              <v-btn text @click="scan_dialog = false">
                {{ t`Cancel` }}
              </v-btn>
              <v-btn color="primary" @click="confirmScan">
                {{ t`Scan anyway` }}
              </v-btn>
            </v-card-actions>
          </v-card>
        </v-dialog>
        <v-dialog v-model="replace_dialog" width="520">
          <v-card>
            <v-card-text class="pt-4">
              <p class="mb-2 font-weight-medium">
                {{ t`The previous backup will be replaced.` }}
              </p>
              <p class="mb-0">
                {{ replace_reason }}
                {{ t`Undo will then go back to the calibration the vehicle has now.` }}
              </p>
            </v-card-text>
            <v-card-actions class="flex-wrap">
              <v-btn text @click="downloadReplacedBackup">
                <v-icon left small>
                  mdi-download
                </v-icon>
                {{ t`Download backup` }}
              </v-btn>
              <v-spacer />
              <v-btn text @click="replace_dialog = false">
                {{ t`Cancel` }}
              </v-btn>
              <v-btn color="warning" @click="confirmReplace">
                {{ t`Apply anyway` }}
              </v-btn>
            </v-card-actions>
          </v-card>
        </v-dialog>
      </v-card-text>
      <v-card-actions class="flex-wrap justify-center">
        <v-btn v-if="!apply_succeeded" color="primary" :disabled="apply_reason_codes.length > 0" @click="apply()">
          {{ t`Apply calibration` }}
        </v-btn>
        <reboot-button />
        <v-btn text @click="dialog = false">
          {{ t`Close` }}
        </v-btn>
        <div v-if="!apply_succeeded" class="apply-reasons text-center">
          <div
            v-for="reason in apply_blockers"
            :key="reason.text"
            class="text-body-2"
            :class="reason.error ? 'error--text' : 'text--secondary'"
          >
            <v-icon v-if="reason.error" small color="error" class="mr-1">
              mdi-alert-circle
            </v-icon>
            {{ reason.text }}
          </div>
          <div v-if="apply_blockers.length === 0" class="text-caption text--secondary">
            {{ backup_promise_text }}
          </div>
        </div>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import type {
  AlternativeKind, CompassFit, CompassVerdict, FitOptions, FitResult, LatLon, SummaryLocation, VerdictKind,
} from '@bluerobotics/magfit'
import {
  applyFitChoices, applyOrientationChoices, compassVerdict, defaultFitOptions, orientationSuggestion,
  partialFitOptions, primaryCompass,
} from '@bluerobotics/magfit'
import { t } from 'ttag'
import Vue, { markRaw, PropType } from 'vue'

import RebootButton from '@/components/utils/RebootButton.vue'
import {
  backupReplaceReason, CalibrationBackup, CalibrationPlan, compassMismatches, downloadBackup, makeBackup, mergeBackup,
  needsReboot, OrientationChoice, planCalibration, replaceReasonText, restoreBlocker, restoreSkipped, restoreWrites,
  settleBackup, settleLate, VehicleState, writeParams,
} from '@/libs/magfit/apply'
import {
  ApplyReason, ApplyReasonCode, applyReasons, CompassBlockCode, compassBlockText,
} from '@/libs/magfit/applyReasons'
import {
  BackupSource, browserStore, clearCalibrationBackup, loadCalibrationBackup, saveCalibrationBackup, VehicleId,
  vehicleUid,
} from '@/libs/magfit/backupStore'
import {
  compassChip, CompassName, compassTitle, logCompassNames,
} from '@/libs/magfit/compassNames'
import {
  currentRejectedText, currentUnusableText, durationText, fitMessageText, formatDay, formatSize, locationText,
  orientationOutcomeText, orientationText, orientationUndoRebootText,
} from '@/libs/magfit/fitText'
import LogScanner, { FolderError, ScanEntry } from '@/libs/magfit/logScan'
import {
  cacheKey, diveAutoPickReady, diveTime, isStaleDive, MAX_SCAN_SIZE, usableDives,
} from '@/libs/magfit/selection'
import { moreDataHint, verdictConfirmText, verdictHint } from '@/libs/magfit/verdictText'
import {
  calibratedFromText, latestNotEnoughTurningText, noPositionText, noUsableText, RunNoun, runNoun, scanProgressText,
  staleText,
} from '@/libs/magfit/wording'
import mavlink2rest from '@/libs/MAVLink2Rest'
import Listener from '@/libs/MAVLink2Rest/Listener'
import { MavCmd } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import messageId from '@/libs/MAVLink2Rest/MessageID'
import autopilot_data from '@/store/autopilot'
import autopilot_manager from '@/store/autopilot_manager'
import bag from '@/store/bag'
import back_axios from '@/utils/api'
import decode, { deviceId } from '@/utils/deviceid_decoder'

import AdvancedPanel from './log-calibration/AdvancedPanel.vue'
import BackupCard from './log-calibration/BackupCard.vue'
import CompassVerdictRows from './log-calibration/CompassVerdictRows.vue'
import DivePicker from './log-calibration/DivePicker.vue'
import { CompassRow, DiveChoice, OrientationRow } from './log-calibration/types'

const VERDICT_STYLES: Record<VerdictKind, { icon: string, color: string }> = {
  ready: { icon: 'mdi-check-circle', color: 'success' },
  'needs-data': { icon: 'mdi-alert-circle', color: 'warning' },
  failed: { icon: 'mdi-close-circle', color: 'error' },
}

// Settings that need a new fit are debounced, the location while it is typed
const REFIT_DELAY_MS = 350
const LOCATION_DELAY_MS = 800
// For the autopilot to answer a request of AUTOPILOT_VERSION
const VERSION_REQUEST_WAIT_MS = 1000

type DiveOutcome = 'ready' | 'not-great'

export default Vue.extend({
  name: 'LogBasedCompassCalibration',
  components: {
    AdvancedPanel,
    BackupCard,
    CompassVerdictRows,
    DivePicker,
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
      scanner: null as LogScanner | null,
      listing: false,
      listed: false,
      list_error: null as string | null,
      folder_errors: [] as FolderError[],
      entries: [] as ScanEntry[],
      scanning: false,
      scan_resolved: 0,
      scan_total: 0,
      // dive the pilot chose, it wins over the automatic pick
      selected_path: null as string | null,
      // automatic pick, null for the newest usable dive
      auto_path: null as string | null,
      // the automatic pick stopped looking for a dive with a Ready compass
      auto_settled: false,
      // by cacheKey of the log, of its last fit
      dive_outcomes: {} as Record<string, DiveOutcome>,
      // results by fit_key, so going back to a dive doesn't fit it again
      fit_cache: markRaw(new Map<string, FitResult>()),
      advanced_panel: undefined as number | undefined,
      fit_motor: true,
      fitting: false,
      // a fit is scheduled or in progress
      fit_pending: false,
      fitted_once: false,
      fit_progress: 0,
      fit_error: null as string | null,
      // fit_key of the result, or of the fit scheduled or in progress
      fit_key_started: null as string | null,
      fit_generation: 0,
      fit_timer: undefined as ReturnType<typeof setTimeout> | undefined,
      result: null as FitResult | null,
      fit_choices: {} as Record<number, AlternativeKind | undefined>,
      excluded: [] as number[],
      orientation_choices: {} as Record<number, OrientationChoice | undefined>,
      vehicle_location: null as LatLon | null,
      manual_lat: '',
      manual_lon: '',
      // the manual location wins over the log's and the vehicle's for the fit
      location_override: false,
      // larger than MAX_SCAN_SIZE, scanned once the pilot confirms
      scan_confirm: null as ScanEntry | null,
      // fallback_key the logs were last scanned with
      scanned_location_key: null as string | null,
      location_timer: undefined as ReturnType<typeof setTimeout> | undefined,
      position_listener: undefined as Listener | undefined,
      writing: false,
      write_progress: 0,
      apply_succeeded: false,
      applied_reboot: false,
      status_text: '',
      status_type: 'success' as 'success' | 'error' | 'warning',
      backup: null as CalibrationBackup | null,
      backup_source: null as BackupSource | null,
      // A browser backup that can't be confirmed to be from this vehicle
      backup_unconfirmed: false,
      // The backup of this session's last apply before it was settled, to pick up PARAM_VALUEs that came later
      unsettled_backup: null as CalibrationBackup | null,
      // An existing backup the next apply would replace, the pilot confirms first
      replace_backup: null as CalibrationBackup | null,
      replace_reason: '',
      // Of the autopilot, null if unknown
      vehicle_uid: null as string | null,
      // System id AUTOPILOT_VERSION was requested from, it is requested once
      uid_requested_for: null as number | null,
      // The loadVehicleId() in progress, overlapping calls for the same system id wait for it
      vehicle_id_loading: null as { systemId: number, promise: Promise<VehicleId> } | null,
      // Whether Bag of Holding answered the last load or save, null before
      bag_available: null as boolean | null,
      // A load that finishes after an apply or undo is ignored
      backup_generation: 0,
    }
  },
  computed: {
    // What the user-facing text calls a recorded log, by the vehicle type
    noun(): RunNoun {
      return runNoun(autopilot_manager.vehicle_type ?? this.selected_entry?.summary?.vehicle)
    },
    folder_error_messages(): string[] {
      return this.folder_errors.map(({ folder, message }) => t`Failed to list the logs in ${folder}: ${message}`)
    },
    scan_progress_text(): string {
      return scanProgressText(this.noun, this.scan_resolved, this.scan_total)
    },
    no_usable_text(): string {
      return noUsableText(this.noun)
    },
    no_position_text(): string {
      return noPositionText(this.noun)
    },
    more_data_hint(): string {
      return moreDataHint(this.noun)
    },
    done_entries(): ScanEntry[] {
      return this.entries.filter((entry) => entry.status === 'done')
    },
    // Newest first, the order the automatic pick tries them
    usable_dives(): ScanEntry[] {
      return usableDives(this.done_entries)
    },
    selected_entry(): ScanEntry | null {
      const path = this.selected_path ?? this.auto_path
      return this.usable_dives.find((entry) => entry.file.path === path) ?? this.usable_dives[0] ?? null
    },
    dive_choices(): DiveChoice[] {
      return this.usable_dives.map((entry) => {
        const outcome = this.dive_outcomes[cacheKey(entry.file)]
        let hint = t`Not checked yet`
        let hint_class = 'text--secondary'
        if (outcome === 'ready') {
          hint = t`Ready`
          hint_class = 'success--text'
        } else if (outcome === 'not-great') {
          hint = t`Not great`
          hint_class = 'warning--text'
        }
        return {
          path: entry.file.path,
          date: formatDay(diveTime(entry)),
          duration: durationText(entry.summary?.durationMs),
          hint,
          hint_class,
          selected: entry.file.path === this.selected_entry?.file.path,
        }
      })
    },
    // Only what doesn't block applying, the reasons it can't be applied are next to Apply
    dive_notes(): string[] {
      const entry = this.result_entry
      if (!entry) {
        return []
      }
      const notes: string[] = []
      const newest = this.usable_dives[0]
      if (this.selected_path === null && newest && newest.file.path !== entry.file.path
        && this.dive_outcomes[cacheKey(newest.file)] === 'not-great') {
        notes.push(latestNotEnoughTurningText(this.noun, formatDay(diveTime(entry))))
      }
      if (isStaleDive(entry, Date.now())) {
        notes.push(staleText(this.noun))
      }
      const check = this.result?.currentCheck ?? null
      const current = currentRejectedText(check) ?? currentUnusableText(check, this.noun)
      if (current !== null) {
        notes.push(current)
      }
      return notes
    },
    result_entry(): ScanEntry | null {
      return this.entries.find((entry) => entry.file.path === this.result?.path) ?? null
    },
    primary_compass(): ReturnType<typeof primaryCompass> {
      return this.selected_entry?.summary ? primaryCompass(this.selected_entry.summary) : null
    },
    motor_blocker(): string | null {
      return this.primary_compass ? this.primary_compass.motorBlocker : t`No log to calibrate from`
    },
    // The full (iron) calibration if the log allows it, otherwise a partial one
    fit_options(): FitOptions | null {
      const summary = this.selected_entry?.summary
      const options = summary ? defaultFitOptions(summary) ?? partialFitOptions(summary) : null
      return options && { ...options, fitMotor: options.fitMotor && this.fit_motor }
    },
    // Summaries take the fallback location if the log has none, without one they can't be used
    location(): SummaryLocation | null {
      if (this.location_override && this.manual_location) {
        return { ...this.manual_location, source: 'manual' }
      }
      return this.selected_entry?.summary?.location ?? null
    },
    location_text(): string | null {
      return this.location ? locationText(this.location, this.vehicle_location !== null) : null
    },
    // Identifies the fit the selected log and settings give, null if there is none
    fit_key(): string | null {
      const { selected_entry: entry, fit_options: options, location } = this
      if (!entry || !options || !location) {
        return null
      }
      return JSON.stringify([cacheKey(entry.file), options, location.lat, location.lon])
    },
    fit_busy(): boolean {
      return this.fit_pending || this.fitting
    },
    location_needed(): boolean {
      return this.selected_entry !== null && this.location === null
    },
    // Without a location the fields to enter one are shown instead
    location_editable(): boolean {
      return this.selected_entry !== null && !this.location_needed
    },
    manual_location(): LatLon | null {
      const lat = parseFloat(this.manual_lat)
      const lon = parseFloat(this.manual_lon)
      if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 90 || Math.abs(lon) > 180) {
        return null
      }
      return { lat, lon }
    },
    fallback_location(): LatLon | null {
      return this.vehicle_location ?? this.manual_location
    },
    // Changes when the logs should be scanned again with another fallback location
    fallback_key(): string | null {
      if (this.vehicle_location) {
        return 'vehicle'
      }
      return this.manual_location ? `${this.manual_location.lat},${this.manual_location.lon}` : null
    },
    vehicle_state(): VehicleState {
      const params: Record<string, number> = {}
      for (const param of autopilot_data.parameterRegex('^(COMPASS|AHRS_ORIENTATION$)')) {
        params[param.name] = param.value
      }
      return {
        armed: !autopilot_data.is_safe,
        rebootPending: autopilot_data.reboot_required,
        params,
      }
    },
    chosen_result(): FitResult | null {
      return this.result ? applyFitChoices(this.result, this.fit_choices) : null
    },
    // With the fit of each compass for its orientation in use, what is shown. The plan takes chosen_result.
    shown_result(): FitResult | null {
      return this.chosen_result ? applyOrientationChoices(this.chosen_result, this.orientation_choices) : null
    },
    verdicts(): Record<number, CompassVerdict> {
      const verdicts: Record<number, CompassVerdict> = {}
      for (const compass of this.shown_result?.compasses ?? []) {
        verdicts[compass.instance] = compassVerdict(compass)
      }
      return verdicts
    },
    // What keeping or changing each suggested orientation gives
    orientation_rows(): OrientationRow[] {
      const { chosen_result: result, plan } = this
      if (!result || !plan) {
        return []
      }
      return plan.orientationChoices.flatMap((instance) => {
        const compass = result.compasses.find((other) => other.instance === instance)
        return compass ? [{
          instance,
          text: orientationText(compassTitle(this.compass_names, instance), compass, this.noun),
          keep: orientationOutcomeText(compass, 'keep'),
          change: orientationOutcomeText(compass, 'change'),
        }] : []
      })
    },
    compass_names(): CompassName[] {
      const { chosen_result: result } = this
      if (!result) {
        return []
      }
      const vehicleCompasses = this.compasses.map(({ paramValue, deviceIdNumber }) => ({
        devId: paramValue, slot: deviceIdNumber,
      }))
      return logCompassNames(
        result.compasses.map(({ instance }) => instance),
        result.logParams,
        vehicleCompasses,
        this.vehicle_state.params,
        (devId) => {
          const name = decode('COMPASS_DEV_ID', devId).deviceName
          return name && name !== 'UNKNOWN' ? name : null
        },
      )
    },
    // In the vehicle's compass priority order, never by verdict
    ordered_compasses(): CompassFit[] {
      const compasses = this.shown_result?.compasses ?? []
      return this.compass_names
        .map(({ instance }) => compasses.find((compass) => compass.instance === instance))
        .filter((compass): compass is CompassFit => compass !== undefined)
    },
    // Compasses the plan won't apply whatever is ticked, they are never ticked
    compass_blocks(): Record<number, CompassBlockCode> {
      const { chosen_result: result } = this
      if (!result) {
        return {}
      }
      const blocks: Record<number, CompassBlockCode> = compassMismatches(
        result,
        this.vehicle_state,
        this.orientation_choices,
      )
      for (const { instance, onVehicle } of this.compass_names) {
        if (!onVehicle) {
          blocks[instance] = 'not-on-vehicle'
        }
      }
      return blocks
    },
    compass_rows(): CompassRow[] {
      const labels: Record<VerdictKind, string> = {
        ready: t`Ready`,
        'needs-data': t`Needs more data`,
        failed: t`Couldn't calibrate`,
      }
      return this.ordered_compasses.map((compass) => {
        const { instance } = compass
        const verdict = this.verdicts[instance]
        const block = this.compass_blocks[instance]
        const row = {
          instance,
          name: compassTitle(this.compass_names, instance),
          chip: compassChip(this.compass_names, instance),
          confirm: verdictConfirmText(verdict),
        }
        // A fit that isn't Ready says so even if it can't be applied, it would need another dive anyway
        if (block === 'not-on-vehicle' || block !== undefined && verdict.kind === 'ready') {
          return {
            ...row,
            selectable: false,
            ticked: false,
            label: t`Can't apply`,
            icon: 'mdi-minus-circle',
            color: undefined,
            text_class: 'text--secondary',
            hint: compassBlockText(block, this.noun),
          }
        }
        const { icon, color } = VERDICT_STYLES[verdict.kind]
        // a failed fit would be worse than the current calibration
        const selectable = compass.fit.ok && block === undefined && verdict.kind !== 'failed'
        // Unknown fit failures are only in Advanced, untranslated
        const failure = verdict.reason === 'fit-failed' ? fitMessageText(verdict.detail) : null
        const hint = [failure, verdictHint(verdict, this.noun)]
        // Until the pilot chooses, the verdict is of the orientation whose fit is better
        if (orientationSuggestion(compass) !== null && this.orientation_choices[instance] === undefined) {
          hint.push(t`Its orientation looks wrong, choose to keep or change it in Advanced.`)
        }
        const text = hint.filter((part) => part !== null).join(' ')
        return {
          ...row,
          selectable,
          ticked: selectable && !this.excluded.includes(instance),
          label: labels[verdict.kind],
          icon,
          color,
          text_class: `${color}--text`,
          hint: text || null,
        }
      })
    },
    header_text(): string {
      const entry = this.result_entry
      if (!entry) {
        return ''
      }
      const durationMs = entry.summary?.durationMs ?? null
      const duration = durationMs !== null && durationMs > 0 ? durationText(durationMs) : null
      const calibrated = calibratedFromText(this.noun, formatDay(diveTime(entry)), duration)
      const rotation = t`No manual rotation needed.`
      return `${calibrated} ${rotation}`
    },
    plan(): CalibrationPlan | null {
      if (!this.chosen_result) {
        return null
      }
      return planCalibration(this.chosen_result, this.vehicle_state, {
        excluded: [...this.excluded, ...Object.keys(this.compass_blocks).map(Number)],
        orientation: this.orientation_choices,
      })
    },
    // Why the calibration can't be applied, empty if it can
    apply_reason_codes(): ApplyReasonCode[] {
      if (this.writing) {
        return ['writing']
      }
      if (this.scanning || this.fit_busy) {
        return ['busy']
      }
      if (!this.plan) {
        return [this.location_needed ? 'location-needed' : 'no-calibration']
      }
      if (this.plan.blockerCodes.length === 0 && this.plan.writes.length === 0) {
        return ['already-applied']
      }
      return this.plan.blockerCodes
    },
    // In plain words under the button, the detailed ones are in Advanced
    apply_blockers(): ApplyReason[] {
      return applyReasons(this.apply_reason_codes, this.noun)
    },
    backup_promise_text(): string {
      return this.bag_available === false
        ? t`Your current calibration will be saved on this computer.`
        : t`Your current calibration will be saved on the vehicle. You can undo anytime from this screen.`
    },
    has_skipped(): boolean {
      const { chosen_result: result, plan } = this
      return !!result && !!plan && plan.applied.length > 0
        && result.compasses.some(({ instance }) => !plan.applied.includes(instance))
    },
    restore_blocker(): string | null {
      return this.backup
        ? restoreBlocker(this.backup, this.vehicle_state, autopilot_data.system_id, this.vehicle_uid)
        : null
    },
    scan_dialog: {
      get(): boolean {
        return this.scan_confirm !== null
      },
      set(open: boolean): void {
        if (!open) {
          this.scan_confirm = null
        }
      },
    },
    replace_dialog: {
      get(): boolean {
        return this.replace_backup !== null
      },
      set(open: boolean): void {
        if (!open) {
          this.replace_backup = null
        }
      },
    },
    scan_confirm_text(): string {
      const size = this.scan_confirm ? formatSize(this.scan_confirm.file.size) : ''
      return t`This log is ${size}. Scanning it can take a while and use a lot of memory. Scan anyway?`
    },
  },
  watch: {
    dialog(open: boolean) {
      if (!open) {
        this.stopWork()
        return
      }
      this.refreshBackup()
      if (!this.listed && !this.listing) {
        this.start()
      } else {
        this.scheduleFit(0)
      }
    },
    fit_key() {
      this.scheduleFit(REFIT_DELAY_MS)
    },
    scanning(scanning: boolean) {
      if (!scanning) {
        this.rescanWithLocation()
        this.scheduleFit(0)
      }
    },
    fallback_key() {
      clearTimeout(this.location_timer)
      this.location_timer = setTimeout(() => this.rescanWithLocation(), LOCATION_DELAY_MS)
    },
  },
  mounted() {
    // markRaw: Listener -> Endpoint.latestData must not be deep-observed.
    this.position_listener = markRaw(
      mavlink2rest.startListening('GLOBAL_POSITION_INT').setCallback((message) => {
        if (message?.header.system_id !== autopilot_data.system_id || message?.header.component_id !== 1) {
          return
        }
        const { lat, lon } = message.message
        this.vehicle_location = lat !== 0 || lon !== 0 ? { lat: lat * 1e-7, lon: lon * 1e-7 } : null
      }).setFrequency(0),
    )
  },
  beforeDestroy() {
    clearTimeout(this.fit_timer)
    clearTimeout(this.location_timer)
    this.position_listener?.discard()
    this.scanner?.dispose()
  },
  methods: {
    syncScanner(): void {
      const { scanner } = this
      if (!scanner) {
        return
      }
      this.entries = scanner.entries
      this.folder_errors = scanner.folderErrors
      this.scanning = scanner.scanning
      this.scan_resolved = scanner.resolvedCount
      this.scan_total = scanner.candidateCount
    },
    // Lists the logs and scans the newest ones, then the best one is fitted
    async start(): Promise<void> {
      this.listing = true
      this.list_error = null
      if (!this.scanner) {
        this.scanner = markRaw(new LogScanner(() => this.syncScanner()))
      }
      const { scanner } = this
      try {
        // a scan cancelled when the dialog closed may still be finishing
        await scanner.idle()
        await scanner.listLogs()
      } catch (error) {
        this.list_error = t`Failed to list the logs: ${(error as Error).message}`
        return
      } finally {
        this.listing = false
      }
      if (!this.dialog) {
        return
      }
      this.scanned_location_key = this.fallback_key
      // registers the candidates before they are shown
      const scan = scanner.scanAuto(this.fallback_location)
      this.listed = true
      await scan
      this.scheduleFit(0)
    },
    // When the fallback location changed since the logs were scanned
    rescanWithLocation(): void {
      const { scanner, fallback_location: location, fallback_key: key } = this
      if (!scanner || !this.dialog || !this.listed || this.scanning || location === null
        || key === this.scanned_location_key) {
        return
      }
      this.scanned_location_key = key
      scanner.rescanWithLocation(location)
    },
    requestScan(entry: ScanEntry): void {
      if (entry.file.size > MAX_SCAN_SIZE) {
        this.scan_confirm = entry
      } else {
        this.scanOnDemand(entry)
      }
    },
    confirmScan(): void {
      const entry = this.scan_confirm
      this.scan_confirm = null
      if (entry) {
        this.scanOnDemand(entry)
      }
    },
    async scanOnDemand(entry: ScanEntry): Promise<void> {
      await this.scanner?.scanOnDemand(entry.file, this.fallback_location)
      this.scheduleFit(0)
    },
    cancelScan(): void {
      this.scanner?.cancel()
    },
    // Closing the dialog stops reading logs over the tether and frees the log the worker kept. A fit in progress
    // starts again when it opens, as does an unfinished scan.
    stopWork(): void {
      clearTimeout(this.fit_timer)
      clearTimeout(this.location_timer)
      this.replace_backup = null
      this.replace_reason = ''
      const { scanner } = this
      if (!scanner) {
        return
      }
      if (this.scanning) {
        this.listed = false
      }
      if (this.fit_busy) {
        this.fit_generation += 1
        this.fit_key_started = null
        this.fit_pending = false
        this.fitting = false
      }
      scanner.cancel()
      scanner.cancelFit()
      scanner.release()
    },
    toggleLocationOverride(): void {
      this.location_override = !this.location_override
      if (this.location_override && this.location && this.manual_location === null) {
        this.manual_lat = this.location.lat.toFixed(6)
        this.manual_lon = this.location.lon.toFixed(6)
      }
    },
    useDive(path: string): void {
      this.selected_path = path
    },
    // The automatic pick moves to the next older dive until one has a Ready compass (diveAutoPickReady()), back to
    // the newest if none has
    advanceAutoPick(entry: ScanEntry, ready: boolean): void {
      if (this.selected_path !== null || this.auto_settled) {
        return
      }
      const dives = this.usable_dives
      const index = dives.findIndex((dive) => dive.file.path === entry.file.path)
      const next = index === -1 || ready ? undefined : dives.slice(index + 1).find((dive) => dive.summary?.location)
      if (next) {
        this.auto_path = next.file.path
      } else {
        this.auto_settled = true
        if (ready) {
          return
        }
        this.auto_path = null
      }
      this.scheduleFit(0)
    },
    // Fits again if the selected log or settings changed, not while scanning (it is done after)
    scheduleFit(delay: number): void {
      const key = this.fit_key
      if (this.scanning || !this.dialog || key === this.fit_key_started) {
        return
      }
      clearTimeout(this.fit_timer)
      // A refit of the same log reuses the log the worker reads or keeps
      this.scanner?.cancelFit(key !== null && this.selected_entry ? cacheKey(this.selected_entry.file) : null)
      this.fit_key_started = key
      this.fit_generation += 1
      if (key === null) {
        this.fit_pending = false
        this.fitting = false
        this.fit_error = null
        this.result = null
        return
      }
      this.fit_pending = true
      this.fit_timer = setTimeout(() => this.fit(), delay)
    },
    async fit(): Promise<void> {
      const {
        scanner, selected_entry: entry, fit_options: options, location, fit_generation: generation, fit_key: key,
      } = this
      if (this.scanning || !this.dialog) {
        this.fit_key_started = null
        this.fit_pending = false
        return
      }
      if (!scanner || !entry || !options || !location || key === null) {
        this.fit_pending = false
        return
      }
      this.fitting = true
      this.fit_progress = 0
      this.fit_error = null
      this.result = null
      this.fit_choices = {}
      this.excluded = []
      this.orientation_choices = {}
      const vehicle = entry.summary?.vehicle ?? autopilot_manager.vehicle_type
      // null if a newer fit replaced this one
      let ready: boolean | null = null
      try {
        const onProgress = (fraction: number): void => {
          if (generation === this.fit_generation) {
            this.fit_progress = fraction
          }
        }
        const result = this.fit_cache.get(key) ?? await scanner.fit(entry.file, location, options, vehicle, onProgress)
        if (generation === this.fit_generation) {
          this.fit_cache.set(key, result)
          this.result = Object.freeze(result)
          const blocks = this.compass_blocks
          const shown = applyOrientationChoices(result, {})
          this.excluded = shown.compasses
            .filter((compass) => compassVerdict(compass).kind !== 'ready' || blocks[compass.instance] !== undefined)
            .map((compass) => compass.instance)
          this.apply_succeeded = false
          // Judged on the fit quality only, an older dive won't fix compasses that changed on the vehicle
          ready = diveAutoPickReady(shown, this.usable_dives[0]?.file.path === entry.file.path)
        }
      } catch (error) {
        if (generation === this.fit_generation) {
          this.fit_error = t`Calibration failed: ${(error as Error).message}`
          ready = false
        }
      } finally {
        if (generation === this.fit_generation) {
          this.fitting = false
          this.fit_pending = false
          this.fitted_once = true
        }
      }
      if (ready !== null) {
        this.dive_outcomes = { ...this.dive_outcomes, [cacheKey(entry.file)]: ready ? 'ready' : 'not-great' }
        this.advanceAutoPick(entry, ready)
      }
    },
    // A compass that needs more data is only ticked once the pilot confirms (CompassVerdictRows)
    setIncluded(instance: number, included: boolean): void {
      this.excluded = included
        ? this.excluded.filter((other) => other !== instance)
        : [...this.excluded, instance]
      this.apply_succeeded = false
    },
    // As a fit choice, the compass is ticked only if its verdict for the chosen orientation is Ready
    setOrientationChoice(instance: number, choice: OrientationChoice): void {
      const before = this.verdicts[instance]?.kind
      this.orientation_choices = { ...this.orientation_choices, [instance]: choice }
      this.apply_succeeded = false
      const after = this.verdicts[instance]?.kind
      if (after !== before) {
        this.setIncluded(instance, after === 'ready')
      }
    },
    // A compass whose verdict changes with the choice is ticked only if it is Ready
    setFitChoice(instance: number, choice: AlternativeKind | undefined): void {
      const before = this.verdicts[instance]?.kind
      this.fit_choices = { ...this.fit_choices, [instance]: choice }
      const after = this.verdicts[instance]?.kind
      if (after !== before) {
        this.setIncluded(instance, after === 'ready')
      }
    },
    // Returns the values the vehicle confirmed. They are read from the store, where ParameterFetcher puts the
    // PARAM_VALUE replies, so the Compass page, which reads the same store, already shows them.
    async write(writes: { name: string, value: number }[]): Promise<Record<string, number>> {
      this.writing = true
      this.write_progress = 0
      try {
        return await writeParams(writes, {
          write: (name, value) => {
            const type = autopilot_data.parameter(name)?.paramType.type
            mavlink2rest.setParam(name, value, autopilot_data.system_id, type)
          },
          read: (name) => autopilot_data.parameter(name)?.value,
        }, {
          onProgress: (done, total) => {
            this.write_progress = total ? done / total : 1
          },
          abort: () => {
            if (autopilot_data.is_safe) {
              return null
            }
            return t`The vehicle was armed, not all parameters were confirmed`
          },
        })
      } finally {
        this.writing = false
        // The params are written before the vehicle confirms them, so they may need a reboot even on failure
        if (writes.some(({ name }) => autopilot_data.parameter(name)?.rebootRequired)) {
          autopilot_data.setRebootRequired(true)
        }
      }
    },
    // A call while one waits for the requested AUTOPILOT_VERSION would otherwise go on without the uid
    loadVehicleId(): Promise<VehicleId> {
      const systemId = autopilot_data.system_id
      if (this.vehicle_id_loading?.systemId !== systemId) {
        const loading: { systemId: number, promise: Promise<VehicleId> } = {
          systemId,
          promise: this.fetchVehicleId(systemId).finally(() => {
            if (this.vehicle_id_loading === loading) {
              this.vehicle_id_loading = null
            }
          }),
        }
        this.vehicle_id_loading = loading
      }
      return this.vehicle_id_loading.promise
    },
    // The last AUTOPILOT_VERSION mavlink2rest has. If it has none with a uid, it is requested once from the vehicle.
    async fetchVehicleId(systemId: number): Promise<VehicleId> {
      let uid = await this.fetchVehicleUid(systemId)
      if (uid === null && this.uid_requested_for !== systemId) {
        this.uid_requested_for = systemId
        mavlink2rest.sendCommandLong(MavCmd.MAV_CMD_REQUEST_MESSAGE, messageId.AUTOPILOT_VERSION)
        await new Promise((resolve) => { setTimeout(resolve, VERSION_REQUEST_WAIT_MS) })
        uid = await this.fetchVehicleUid(systemId)
      }
      // a fetch for an earlier system id may finish last
      if (systemId === autopilot_data.system_id) {
        this.vehicle_uid = uid
      }
      return { systemId, vehicleUid: uid }
    },
    async fetchVehicleUid(systemId: number): Promise<string | null> {
      try {
        const response = await back_axios({
          method: 'get',
          url: `/mavlink2rest/mavlink/vehicles/${systemId}/components/1/messages/AUTOPILOT_VERSION`,
          timeout: 5000,
        })
        return vehicleUid(response.data?.message)
      } catch {
        return null
      }
    },
    // replace_confirmed: date of the existing backup, that can't be merged into, the pilot confirmed replacing. If
    // another one is there now, the pilot is asked again.
    async apply(replace_confirmed: number | null = null): Promise<void> {
      const { plan, result } = this
      if (!plan || !result || this.apply_reason_codes.length > 0) {
        return
      }
      this.backup_generation += 1
      this.apply_succeeded = false
      this.status_text = ''
      this.writing = true
      let backup: CalibrationBackup
      let source: BackupSource | null
      try {
        const id = await this.loadVehicleId()
        let { backup: existing } = await loadCalibrationBackup(id, bag, browserStore)
        if (existing && this.unsettled_backup) {
          existing = settleLate(existing, this.unsettled_backup, this.vehicle_state)
        }
        const fresh = makeBackup(plan, this.vehicle_state, id.systemId, id.vehicleUid, result.path)
        const reason = backupReplaceReason(existing, fresh, this.vehicle_state)
        if (existing && reason !== null && existing.date !== replace_confirmed) {
          this.replace_reason = replaceReasonText(reason)
          this.replace_backup = existing
          return
        }
        backup = mergeBackup(existing, fresh, this.vehicle_state)
        source = await saveCalibrationBackup(backup, bag, browserStore)
      } finally {
        this.writing = false
      }
      this.backup = backup
      this.backup_source = source
      this.bag_available = source === 'vehicle'
      this.backup_unconfirmed = false
      if (source === null) {
        // eslint-disable-next-line max-len
        this.status_text = t`The backup could not be saved on the vehicle or in this browser. Download it, then try again.`
        this.status_type = 'error'
        return
      }
      this.unsettled_backup = backup
      let confirmed: Record<string, number> = {}
      try {
        confirmed = await this.write(plan.writes)
        if (plan.rebootRequired) {
          autopilot_data.setRebootRequired(true)
        }
        this.applied_reboot = plan.rebootRequired
        this.apply_succeeded = true
      } catch (error) {
        this.status_text = t`Failed to apply the calibration: ${(error as Error).message}. Undo restores the backup.`
        this.status_type = 'error'
      }
      // With what the vehicle has now, so applying again after a failure merges into this backup
      const settled = settleBackup(backup, this.vehicle_state, confirmed)
      this.backup = settled
      // If this save fails, the one before is still stored
      this.backup_source = await saveCalibrationBackup(settled, bag, browserStore) ?? source
      this.bag_available = this.backup_source === 'vehicle'
    },
    confirmReplace(): void {
      const date = this.replace_backup?.date ?? null
      this.replace_backup = null
      this.apply(date)
    },
    downloadReplacedBackup(): void {
      if (this.replace_backup) {
        downloadBackup(this.replace_backup)
      }
    },
    async undo(): Promise<void> {
      const { backup } = this
      if (!backup || this.restore_blocker !== null) {
        return
      }
      const writes = restoreWrites(backup, this.vehicle_state)
      const skipped = restoreSkipped(backup, this.vehicle_state)
      try {
        await this.write(writes)
      } catch (error) {
        this.status_text = t`Failed to restore the backup: ${(error as Error).message}`
        this.status_type = 'error'
        return
      }
      const reboot = needsReboot(writes)
      if (reboot) {
        autopilot_data.setRebootRequired(true)
      }
      this.backup_generation += 1
      this.apply_succeeded = false
      // A backup saved without the uid is in the browser under the uid once it is known
      const id = { systemId: backup.systemId, vehicleUid: backup.vehicleUid ?? this.vehicle_uid }
      if (!await clearCalibrationBackup(id, bag, browserStore)) {
        // eslint-disable-next-line max-len
        this.status_text = t`The previous calibration was restored, but the backup could not be removed from the vehicle.`
        this.status_type = 'warning'
        return
      }
      this.backup = null
      this.backup_source = null
      this.backup_unconfirmed = false
      this.unsettled_backup = null
      const restored = skipped.length > 0
        ? t`The previous calibration was restored. Parameters no longer on the vehicle were skipped.`
        : t`The previous calibration was restored.`
      this.status_text = reboot ? `${restored} ${orientationUndoRebootText()}` : restored
      this.status_type = 'success'
    },
    // Bag of Holding may be slow or unreachable, the dialog is usable meanwhile
    async refreshBackup(): Promise<void> {
      if (this.writing) {
        return
      }
      this.backup_generation += 1
      const generation = this.backup_generation
      const id = await this.loadVehicleId()
      const loaded = await loadCalibrationBackup(id, bag, browserStore)
      if (generation !== this.backup_generation) {
        return
      }
      // Only in memory: the next apply settles the stored one the same way before merging into it
      const { unsettled_backup: unsettled } = this
      this.backup = loaded.backup && unsettled
        ? settleLate(loaded.backup, unsettled, this.vehicle_state)
        : loaded.backup
      this.backup_source = loaded.source
      this.backup_unconfirmed = loaded.unconfirmedVehicle
      this.bag_available = loaded.bagAvailable
    },
  },
})
</script>

<style scoped>
.location-needed {
  gap: 8px;
}

.location-text {
  flex-basis: 100%;
}

.location-fields {
  gap: 8px;
  max-width: 360px;
}

.apply-reasons {
  flex-basis: 100%;
  margin-top: 4px;
}
</style>
