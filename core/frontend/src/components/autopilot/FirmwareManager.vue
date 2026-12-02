<template>
  <v-card
    elevation="0"
    class="pa-2"
  >
    <v-alert
      v-if="only_bootloader_boards_available"
      type="warning"
      class="mb-6"
      icon="mdi-information-outline"
      text
    >
      <div class="d-flex flex-column">
        <p class="mr-2" style="text-align: justify;">
          <strong>  {{ t`Only bootloader boards detected.` }}</strong>
          {{ t`This likely means the firmware is corrupted.` }}
          {{ t`Please select the correct vehicle type and update to the latest autopilot firmware.` }}
        </p>
        <p class="mr-2" style="text-align: justify;">
          <strong>{{ t`Installation may take a few minutes.` }}</strong>
        </p>
        <div
          v-if="has_install_failed"
          class="bl-only-info-action"
        >
          <p class="mr-2 mb-0" style="text-align: justify;">
            <!-- eslint-disable-next-line max-len -->
            {{ t`If it fails, this is normal for some corrupted firmware. Just reboot the onboard computer and try again from this page.` }}
          </p>
          <v-btn
            v-tooltip="t`Fully restarts the onboard computer`"
            class="ma-2"
            @click="rebootOnBoardComputer"
          >
            <v-icon
              left
              color="orange"
            >
              mdi-restart-alert
            </v-icon>
            {{ t`Reboot` }}
          </v-btn>
        </div>
      </div>
    </v-alert>
    <div id="update-configs">
      <div id="update-modes">
        <v-item-group
          v-model="upload_type"
          mandatory
          class="ma-2 d-flex align-center justify-center flex-wrap"
        >
          <v-item
            v-slot="{ active, toggle }"
            :value="UploadType.Cloud"
          >
            <v-btn
              block
              small
              width="180"
              :color="active ? 'accent' : ''"
              class="ma-1"
              @click="toggle"
            >
              <v-icon class="mr-2">
                mdi-cloud-arrow-down
              </v-icon>
              <div>{{ t`Retrieve from Cloud` }}</div>
            </v-btn>
          </v-item>
          <v-item
            v-slot="{ active, toggle }"
            :value="UploadType.File"
          >
            <v-btn
              block
              small
              width="180"
              :color="active ? 'accent' : ''"
              class="ma-1"
              @click="toggle"
            >
              <v-icon class="mr-2">
                mdi-upload
              </v-icon>
              <div>{{ t`Upload firmware file` }}</div>
            </v-btn>
          </v-item>
          <v-item
            v-slot="{ active, toggle }"
            :value="UploadType.Restore"
          >
            <v-btn
              block
              small
              width="180"
              :color="active ? 'accent' : ''"
              class="ma-1"
              @click="toggle"
            >
              <v-icon class="mr-2">
                mdi-file-restore
              </v-icon>
              <div>{{ t`Restore default firmware` }}</div>
            </v-btn>
          </v-item>
        </v-item-group>
      </div>
      <div id="update-options">
        <v-select
          v-if="only_bootloader_boards_available"
          v-model="chosen_board"
          :items="available_boards"
          :label="t`Board`"
          class="ma-1 pa-0"
        />
        <div
          v-if="upload_type === UploadType.Cloud"
        >
          <v-select
            v-model="chosen_vehicle"
            :items="vehicle_types"
            :label="t`Vehicle type`"
            :hint="vehicle_changed ? vehicle_change_warning : ''"
            :persistent-hint="vehicle_changed"
            required
            class="ma-1 pa-0"
            @change="updateAvailableFirmwares"
          >
            <template #append-outer>
              <v-icon
                v-if="vehicle_changed"
                color="warning"
              >
                mdi-alert
              </v-icon>
              <v-tooltip
                v-if="vehicle_docs_url"
                bottom
              >
                <template #activator="{ on, attrs }">
                  <v-icon
                    style="margin-left: 2px"
                    v-bind="attrs"
                    v-on="on"
                    @click="openVehicleDocs"
                  >
                    mdi-file-document-outline
                  </v-icon>
                </template>
                <p>{{ t`Open ${chosen_vehicle} documentation` }}</p>
              </v-tooltip>
            </template>
          </v-select>
          <v-select
            v-if="platforms_available.length > 1"
            v-model="chosen_platform"
            class="ma-1 pa-0"
            :disabled="disable_firmware_selection"
            :items="platforms_available"
            :label="platform_selector_label"
            :loading="loading_firmware_options"
            required
            @change="clearChosenFirmware"
          />
          <v-select
            v-model="chosen_firmware_url"
            class="ma-1 pa-0"
            :disabled="disable_firmware_selection"
            :items="showable_firmware_deduplicated"
            :label="firmware_selector_label"
            :loading="loading_firmware_options"
            required
            @change="setCloudFirmwareChosen"
          >
            <template #append-outer>
              <v-tooltip bottom>
                <template #activator="{ on, attrs }">
                  <v-icon
                    style="pointer-events: auto"
                    v-bind="attrs"
                    v-on="on"
                  >
                    mdi-information
                  </v-icon>
                </template>
                <p>{{ t`Stable - A production-ready release. Suitable for most users.` }}</p>
                <p>
                  {{ t`Beta - In-testing, with new features and improvements, aiming to become stable. May have bugs.`
                  }}
                </p>
                <p>
                  <!-- eslint-disable-next-line max-len -->
                  {{ t`Dev - Development branch, with all the newest features. Intentionally unstable (changes quickly), and possibly untested/dangerous.` }}
                </p>
              </v-tooltip>
            </template>
          </v-select>
        </div>

        <v-file-input
          v-if="upload_type === UploadType.File"
          class="mr-2"
          show-size
          :label="t`Firmware file`"
          @change="setFileFirmware"
        />

        <p
          v-if="upload_type === UploadType.Restore"
        >
          {{ t`This option will restore the default firmware for your platform.` }}
        </p>
      </div>
    </div>
    <v-alert
      v-if="is_untested_firmware"
      type="warning"
      class="mt-6 mb-0"
      dense
      text
    >
      {{ untested_firmware_message }}
      <v-btn
        v-if="settings.skip_untested_firmware_warning"
        small
        text
        @click="enableUntestedWarning"
      >
        {{ t`Warn me again` }}
      </v-btn>
    </v-alert>
    <v-btn
      :disabled="!allow_installing"
      class="mt-6"
      color="primary"
      @click="requestInstall"
    >
      <v-icon class="mr-2">
        mdi-content-save
      </v-icon>
      <div>{{ t`Install firmware` }}</div>
    </v-btn>

    <v-dialog
      v-model="show_install_progress"
      hide-overlay
      persistent
      width="600"
    >
      <v-card
        color="primary"
        dark
      >
        <v-card-title>
          {{ t`Installing firmware. Please wait.` }}
        </v-card-title>
        <v-card-text>
          <v-progress-linear
            indeterminate
            color="white"
            class="mb-4"
          />
          <div
            v-if="install_logs.length > 0"
            ref="installLogsContainer"
            class="install-logs pa-2"
          >
            <div
              v-for="(log, index) in install_logs"
              :key="index"
              :class="{ 'error-log': log.stream === 'stderr' }"
              class="log-line"
            >
              {{ log.data.replace(/\r/g, '\n') }}
            </div>
          </div>
        </v-card-text>
      </v-card>
    </v-dialog>

    <v-alert
      v-model="show_install_alert"
      dismissible
      :color="install_alert_color"
      border="left"
      elevation="2"
      colored-border
      :icon="install_alert_icon"
      class="ma-6"
    >
      <p>{{ install_result_message }}</p>
    </v-alert>

    <WarningDialog
      v-model="show_untested_warning"
      :message="untested_firmware_message"
      :confirm-label="t`Install anyway`"
      @confirm="confirmUntestedInstall"
    >
      <v-checkbox
        v-model="skip_untested_warning_next_time"
        dense
        hide-details
        :label="t`Do not warn me again`"
      />
    </WarningDialog>
  </v-card>
</template>

<script lang="ts">
import { coerce } from 'semver'
import { t } from 'ttag'
import Vue from 'vue'

import {
  FirmwareInstallLog,
  firmwareInstallResult,
  lastFirmwareInstallError,
  readFirmwareInstallStream,
} from '@/components/autopilot/AutopilotManagerUpdater'
import WarningDialog from '@/components/common/WarningDialog.vue'
import Notifier from '@/libs/notifier'
import { fetchParamSets, ParamSets, paramSetsForFirmware } from '@/libs/parameter_repository'
import settings from '@/libs/settings'
import autopilot_data from '@/store/autopilot'
import autopilot from '@/store/autopilot_manager'
import commander from '@/store/commander'
import {
  Firmware,
  FirmwareVehicleType,
  firmwareVehicleTypeFromVehicle,
  FlightController,
  FlightControllerFlags,
  PlatformType,
  Vehicle,
  vehicleDocsUrl,
} from '@/types/autopilot'
import { autopilot_service } from '@/types/frontend_services'
import back_axios from '@/utils/api'
import { sleep } from '@/utils/helper_functions'

const notifier = new Notifier(autopilot_service)

// The autopilot manager may restart while installing, give it time to come back before giving up
const INSTALL_FOLLOW_ATTEMPTS = 5
const INSTALL_FOLLOW_RETRY_DELAY_MS = 2000

enum InstallStatus {
  NotStarted,
  Installing,
  Succeeded,
  Failed
}

enum CloudFirmwareOptionsStatus {
  NotFetched,
  Fetching,
  FetchSucceeded,
  FetchFailed,
  Chosen
}

enum UploadType {
  Cloud,
  File,
  Restore
}

export default Vue.extend({
  name: 'FirmwareManager',
  components: {
    WarningDialog,
  },
  data() {
    const { current_board } = autopilot
    const { rebootOnBoardComputer, requestOnBoardComputerReboot } = commander
    return {
      autopilot,
      settings,
      cloud_firmware_options_status: CloudFirmwareOptionsStatus.NotFetched,
      install_status: InstallStatus.NotStarted,
      UploadType,
      upload_type: UploadType.Cloud,
      chosen_board: current_board as (FlightController | null),
      chosen_vehicle: null as (Vehicle | null),
      chosen_firmware_url: null as (URL | null),
      available_firmwares: [] as Firmware[],
      available_firmwares_board_name: undefined as (string | undefined),
      all_param_sets: {} as ParamSets,
      show_untested_warning: false,
      skip_untested_warning_next_time: false,
      firmware_file: null as (Blob | null),
      install_result_message: '',
      chosen_platform: null as (string | null),
      install_logs: [] as FirmwareInstallLog[],
      // Stops following installs once the page is left, the backend keeps installing
      install_stream_abort_controller: new AbortController(),
      rebootOnBoardComputer,
      requestOnBoardComputerReboot,
    }
  },
  computed: {
    platforms_available(): string[] {
      return Array.from(new Set(this.available_firmwares.map((firmware) => firmware.platform)))
    },
    platform_selector_label(): string {
      return this.loading_firmware_options ? t`Fetching available platforms...` : t`Platform`
    },
    firmware_selector_label(): string {
      return this.loading_firmware_options ? t`Fetching available firmware...` : t`Firmware`
    },
    loading_firmware_options(): boolean {
      return this.cloud_firmware_options_status === CloudFirmwareOptionsStatus.Fetching
    },
    show_install_progress(): boolean {
      return this.install_status === InstallStatus.Installing
    },
    show_install_alert(): boolean {
      return [InstallStatus.Succeeded, InstallStatus.Failed].includes(this.install_status)
    },
    install_alert_color(): string {
      return this.install_status === InstallStatus.Succeeded ? 'teal' : 'red'
    },
    install_alert_icon(): string {
      return this.install_status === InstallStatus.Succeeded ? 'mdi-check-decagram' : 'close-octagon'
    },
    has_install_failed(): boolean {
      return this.install_status === InstallStatus.Failed
    },
    vehicle_types(): {value: string, text: Vehicle}[] {
      return Object.entries(Vehicle).map(
        (vehicle) => ({ value: vehicle[0], text: vehicle[1] }),
      )
    },
    current_vehicle(): Vehicle | null {
      const firmware = autopilot.firmware_vehicle_type
      if (firmware === null) {
        return null
      }
      const match = Object.values(Vehicle).find(
        (vehicle) => firmwareVehicleTypeFromVehicle(vehicle) === firmware,
      )
      return match ?? null
    },
    vehicle_changed(): boolean {
      return this.chosen_vehicle !== null
        && this.current_vehicle !== null
        && this.chosen_vehicle !== this.current_vehicle
    },
    vehicle_docs_url(): string | undefined {
      return this.chosen_vehicle ? vehicleDocsUrl(firmwareVehicleTypeFromVehicle(this.chosen_vehicle)) : undefined
    },
    vehicle_change_warning(): string {
      return `Installing this firmware will change the vehicle from ${this.current_vehicle} to ${this.chosen_vehicle}.`
    },
    // The backend always lists the SITL and Manual boards, they have nothing to flash
    no_sitl_boards(): FlightController[] {
      return autopilot.available_boards.filter(
        (board) => ![PlatformType.SITL, PlatformType.Manual].includes(board.platform.platform_type),
      )
    },
    only_bootloader_boards_available(): boolean {
      /** If user explicitly selected SITL, we don't want to show as bootloader only boards */
      if (autopilot.current_board?.platform.platform_type === PlatformType.SITL) {
        return false
      }

      return this.no_sitl_boards.length > 0
        && this.no_sitl_boards.every((board) => board.flags.includes(FlightControllerFlags.is_bootloader))
    },
    target_board(): FlightController | null {
      if (this.only_bootloader_boards_available) {
        return this.chosen_board
      }
      return autopilot.current_board
    },
    // Without a board name the backend targets the running board, the board is only chosen among bootloaders
    target_board_params(): Record<string, string> {
      const board_name = this.only_bootloader_boards_available ? this.chosen_board?.name : undefined
      return board_name ? { board_name } : {}
    },
    available_boards(): {value: FlightController, text: string}[] {
      return this.no_sitl_boards.map(
        (board) => ({
          value: board,
          text: board.name === autopilot.current_board?.name ? `${board.name} (current)` : board.name,
        }),
      )
    },
    disable_firmware_selection(): boolean {
      return this.chosen_vehicle == null || this.loading_firmware_options
    },
    showable_firmwares(): {value: URL, text: string}[] {
      return this.available_firmwares.filter(
        (firmware) => firmware.platform === this.chosen_platform,
      ).map((firmware) => ({ value: firmware.url, text: firmware.name }))
        .filter((firmware) => firmware.text !== 'OFFICIAL')
        .sort((a, b) => {
          const release_show_order = ['dev', 'beta', 'stable']
          const prior_a = release_show_order.indexOf(a.text.toLowerCase().split('-')[0])
          const prior_b = release_show_order.indexOf(b.text.toLowerCase().split('-')[0])
          return prior_a > prior_b ? 1 : -1
        })
        .reverse()
    },
    // Blue Robotics only curates parameters for firmwares it has tested, so a version resolving to no parameter
    // set has not been vetted. An empty repository means it could not be fetched, which proves nothing.
    is_untested_firmware(): boolean {
      const board = this.target_board
      if (this.upload_type !== UploadType.Cloud || this.chosen_vehicle === null || board === null) {
        return false
      }
      if (Object.keys(this.all_param_sets).length === 0) {
        return false
      }
      const chosen = this.available_firmwares.find((firmware) => firmware.url === this.chosen_firmware_url)
      if (chosen === undefined) {
        return false
      }
      // Cloud firmware names look like "STABLE-4.5.7"; BETA and DEV carry no version and are untested by nature
      const param_sets = paramSetsForFirmware(
        this.all_param_sets,
        firmwareVehicleTypeFromVehicle(this.chosen_vehicle),
        coerce(chosen.name),
        board,
      )
      return Object.keys(param_sets).length === 0
    },
    untested_firmware_message(): string {
      return 'Blue Robotics has not tested this firmware with your vehicle and flight controller.'
        + ' It may not behave as expected.'
    },
    showable_firmware_deduplicated(): {value: URL, text: string}[] {
      // add the trailing filename from the url to the value of an entry if another entry has the same text
      return this.showable_firmwares.map((firmware) => {
        const same_text_entries = this.showable_firmwares.filter((f) => f.text === firmware.text)
        if (same_text_entries.length > 1) {
          return { value: firmware.value, text: `${firmware.text} (${firmware.value.toString().split('/').pop()})` }
        }
        return firmware
      })
    },
    allow_installing(): boolean {
      if (!autopilot_data.is_safe) {
        return false
      }
      if (this.install_status === InstallStatus.Installing) {
        return false
      }
      if (this.upload_type === UploadType.Cloud) {
        return this.cloud_firmware_options_status === CloudFirmwareOptionsStatus.Chosen
      }
      if (this.upload_type === UploadType.File) {
        return this.firmware_file != null
      }
      return true
    },
  },
  watch: {
    only_bootloader_boards_available(new_value: boolean): void {
      if (new_value) {
        this.setFirstNoSitlBoard()
      }
    },
    has_install_failed(new_value: boolean): void {
      if (new_value && this.only_bootloader_boards_available) {
        this.requestOnBoardComputerReboot()
      }
    },
    'autopilot.firmware_vehicle_type': {
      handler(new_value: FirmwareVehicleType | null): void {
        if (this.chosen_vehicle === null && new_value !== null) {
          this.setVehicleFromFirmware()
        }
      },
      immediate: true,
    },
    // The board may be unknown when firmwares are first fetched, and a failed board poll briefly clears it
    'target_board.name': {
      handler(new_value: string | undefined): void {
        const board_changed = new_value !== undefined && new_value !== this.available_firmwares_board_name
        if (this.chosen_vehicle !== null && board_changed) {
          this.updateAvailableFirmwares()
        }
      },
    },
    platforms_available(new_value: string[]): void {
      // The backend lists the preferred platform for the board first
      this.chosen_platform = new_value.first() ?? null
    },
    install_logs(): void {
      this.$nextTick(() => {
        const container = this.$refs.installLogsContainer as HTMLElement | undefined
        if (container) {
          container.scrollTop = container.scrollHeight
        }
      })
    },
  },
  async mounted(): Promise<void> {
    if (this.only_bootloader_boards_available) {
      this.setFirstNoSitlBoard()
    }
    this.attachToRunningInstall()
    this.all_param_sets = await fetchParamSets().catch(() => ({}))
  },
  beforeDestroy(): void {
    this.install_stream_abort_controller.abort()
  },
  methods: {
    openVehicleDocs(): void {
      window.open(this.vehicle_docs_url, '_blank', 'noopener,noreferrer')
    },
    requestInstall(): void {
      if (this.is_untested_firmware && !settings.skip_untested_firmware_warning) {
        this.show_untested_warning = true
        return
      }
      this.installFirmware()
    },
    confirmUntestedInstall(): void {
      if (this.skip_untested_warning_next_time) {
        settings.skip_untested_firmware_warning = true
      }
      this.installFirmware()
    },
    enableUntestedWarning(): void {
      settings.skip_untested_firmware_warning = false
      this.skip_untested_warning_next_time = false
    },
    clearChosenFirmware(): void {
      this.chosen_firmware_url = null
      this.cloud_firmware_options_status = CloudFirmwareOptionsStatus.FetchSucceeded
    },
    setFirstNoSitlBoard(): void {
      const [first_board] = this.no_sitl_boards
      this.chosen_board = first_board
    },
    setVehicleFromFirmware(): void {
      if (this.current_vehicle !== null) {
        this.chosen_vehicle = this.current_vehicle
        this.updateAvailableFirmwares()
      }
    },
    async updateAvailableFirmwares(): Promise<void> {
      this.chosen_firmware_url = null
      this.chosen_platform = null
      this.available_firmwares = []
      const vehicle = this.chosen_vehicle
      if (vehicle === null) {
        this.cloud_firmware_options_status = CloudFirmwareOptionsStatus.NotFetched
        return
      }
      this.cloud_firmware_options_status = CloudFirmwareOptionsStatus.Fetching
      const board_name = this.target_board?.name
      this.available_firmwares_board_name = board_name
      // A board missing after a failed poll did not change, the watcher refetches if it comes back under another name
      const is_stale = (): boolean => {
        const current_board_name = this.target_board?.name
        return vehicle !== this.chosen_vehicle
          || current_board_name !== undefined && board_name !== current_board_name
      }
      await back_axios({
        method: 'get',
        url: `${autopilot.API_URL_V2}/available_firmwares`,
        timeout: 30000,
        params: { vehicle, ...this.target_board_params },
      })
        .then((response) => {
          // A newer request was made for another vehicle or board, this response is stale
          if (is_stale()) {
            return
          }
          this.available_firmwares = response.data
          this.cloud_firmware_options_status = CloudFirmwareOptionsStatus.FetchSucceeded
        })
        .catch((error) => {
          if (is_stale()) {
            return
          }
          this.cloud_firmware_options_status = CloudFirmwareOptionsStatus.FetchFailed
          notifier.pushError('FIRMWARE_FETCH_FAIL', error)
        })
    },
    setCloudFirmwareChosen(): void {
      this.cloud_firmware_options_status = CloudFirmwareOptionsStatus.Chosen
    },
    setFileFirmware(file: (Blob | null)): void {
      this.firmware_file = file
    },
    async installFirmware(): Promise<void> {
      this.install_status = InstallStatus.Installing
      this.install_logs = []

      let url = ''
      let requestOptions: RequestInit = {
        method: 'POST',
      }

      if (this.upload_type === UploadType.Cloud) {
        // Populate request with data for cloud install
        const params = new URLSearchParams({
          url: this.chosen_firmware_url?.toString() ?? '',
          ...this.target_board_params,
        })
        url = `${autopilot.API_URL_V2}/install_firmware_from_url?${params}`
      } else if (this.upload_type === UploadType.Restore) {
        // Populate request with data for restore install
        const params = new URLSearchParams(this.target_board_params)
        url = `${autopilot.API_URL_V2}/restore_default_firmware?${params}`
      } else {
        // Populate request with data for file install
        if (!this.firmware_file) {
          const message = 'Could not upload firmware: no firmware file selected.'
          notifier.pushWarning('FILE_FIRMWARE_UPLOAD_FAIL', message)
          return
        }
        const form_data = new FormData()
        form_data.append('binary', this.firmware_file)
        const params = new URLSearchParams(this.target_board_params)
        url = `${autopilot.API_URL_V2}/install_firmware_from_file?${params}`
        requestOptions = {
          method: 'POST',
          body: form_data,
        }
      }

      autopilot.setInstallingFirmware(true)
      try {
        let response: Response
        try {
          // Raw fetch since back_axios buffers the whole response, the install log is shown while it streams
          response = await fetch(url, requestOptions)
        } catch (error) {
          // fetch rejects with a TypeError on network failures, like Chrome's net::ERR_UPLOAD_FILE_CHANGED
          if (!(error instanceof TypeError)) {
            this.failInstall(error.message)
          } else if (this.upload_type === UploadType.File) {
            this.failInstall(t`Upload fail. If the file was changed, clean the form and re-select it.`)
          } else {
            this.failInstall(t`Could not communicate with the autopilot manager.`)
          }
          return
        }
        if (!response.ok) {
          this.failInstall(await this.installHttpErrorMessage(response))
          return
        }
        try {
          const { signal } = this.install_stream_abort_controller
          this.finishInstall(await readFirmwareInstallStream(response, this.appendInstallLogs, signal))
        } catch (error) {
          // The install keeps running on the backend when the connection drops, follow it again
          await this.followInstallAfterDisconnect()
        }
      } finally {
        autopilot.setInstallingFirmware(false)
      }
    },
    async followInstallAfterDisconnect(): Promise<void> {
      const { signal } = this.install_stream_abort_controller
      for (let attempt = 0; attempt < INSTALL_FOLLOW_ATTEMPTS && !signal.aborted; attempt += 1) {
        await sleep(INSTALL_FOLLOW_RETRY_DELAY_MS)
        const response = await fetch(`${autopilot.API_URL_V2}/install_firmware_progress`, { signal })
          .catch(() => null)
        // 404 means no installation is running anymore, and finished installs are not replayed
        if (response?.status === 404) {
          this.failInstall(
            t`Lost connection to the autopilot manager, check the firmware version after the autopilot restarts.`,
          )
          return
        }
        if (response?.ok) {
          // The progress stream replays the whole install log
          this.install_logs = []
          const logs = await readFirmwareInstallStream(response, this.appendInstallLogs, signal).catch(() => null)
          if (logs !== null) {
            this.finishInstall(logs)
            return
          }
        } else {
          response?.body?.cancel().catch(() => undefined)
        }
      }
      if (!signal.aborted) {
        this.failInstall(t`Could not communicate with the autopilot manager.`)
      }
    },
    // Re-attaches to an installation started before this page was (re)loaded
    async attachToRunningInstall(): Promise<void> {
      const { signal } = this.install_stream_abort_controller
      const response = await fetch(`${autopilot.API_URL_V2}/install_firmware_progress`, { signal }).catch(() => null)
      // 404 means no installation is running
      if (!response?.ok || this.install_status === InstallStatus.Installing) {
        response?.body?.cancel().catch(() => undefined)
        return
      }
      this.install_status = InstallStatus.Installing
      this.install_logs = []
      autopilot.setInstallingFirmware(true)
      try {
        this.finishInstall(await readFirmwareInstallStream(response, this.appendInstallLogs, signal))
      } catch (error) {
        await this.followInstallAfterDisconnect()
      } finally {
        autopilot.setInstallingFirmware(false)
      }
    },
    async installHttpErrorMessage(response: Response): Promise<string> {
      if (response.status === 423) {
        return t`Another firmware installation is already in progress.`
      }
      const body = await response.json().catch(() => null)
      if (typeof body?.detail === 'string') {
        return body.detail
      }
      return response.statusText || `HTTP ${response.status}`
    },
    appendInstallLogs(logs: FirmwareInstallLog[]): void {
      this.install_logs.push(...logs.filter((log) => log.stream !== 'control'))
    },
    finishInstall(logs: FirmwareInstallLog[]): void {
      if (firmwareInstallResult(logs) === 'done') {
        this.install_status = InstallStatus.Succeeded
        this.install_result_message = t`Successfully installed new firmware`
        autopilot_data.reset()
        return
      }
      this.failInstall(lastFirmwareInstallError(logs) ?? t`Firmware installation did not complete.`)
    },
    failInstall(reason: string): void {
      this.install_status = InstallStatus.Failed
      this.install_result_message = reason
      const message = `Could not install firmware: ${this.install_result_message}.`
      notifier.pushError('FILE_FIRMWARE_INSTALL_FAIL', message)
    },
  },
})
</script>

<style scoped>
#update-configs {
  display: grid;
  grid-template-areas: 'modes modes options options options';
  gap: 20px;
}
@media (max-width: 600px) {
  #update-configs {
    grid-template-areas:
      'modes'
      'options';
  }
}
#update-modes {
  grid-area: modes;
  display: flex;
  flex-direction: column;
  justify-content: center;
}
#update-options {
  grid-area: options;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.bl-only-info-action {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

@media (max-width: 600px) {
  .bl-only-info-action {
    flex-direction: column;
    align-items: flex-end;
  }
}

.install-logs {
  background-color: var(--v-sheet_bg_complement-base);
  color: var(--v-sheet_bg-base);
  border-radius: 4px;
  max-height: 300px;
  overflow-y: auto;
  font-family: 'Courier New', monospace;
  font-size: 12px;
}

.log-line {
  padding: 2px 4px;
  white-space: pre-wrap;
  word-break: break-word;
}

.error-log {
  color: var(--v-error-base);
  font-weight: bold;
}
</style>
