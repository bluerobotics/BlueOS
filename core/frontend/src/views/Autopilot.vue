<template>
  <v-card
    elevation="0"
    color="transparent"
    class="mx-auto my-12 px-4 py-6 text-center"
    max-width="720"
  >
    <v-card>
      <v-card-title>{{ t`Autopilot` }}</v-card-title>

      <v-tooltip bottom>
        <template #activator="{ on, attrs }">
          <v-btn
            icon
            class="wizard-btn"
            v-bind="attrs"
            v-on="on"
            @click="enable_wizard"
          >
            <v-icon>mdi-wizard-hat</v-icon>
          </v-btn>
        </template>
        <span>{{ t`Click to activate wizard` }}</span>
      </v-tooltip>

      <img height="80" :src="banner" style="max-width: 85%; object-fit: contain;" />

      <v-card-text>
        <v-alert
          v-if="board_undefined"
          type="warning"
          prominent
          text
          class="text-left"
          data-testid="autopilot-no-board"
        >
          <template v-if="detected_boards.length === 0">
            {{ t`No flight controller detected` }}
          </template>
          <template v-else>
            {{ t`No flight controller selected, detected: ${detected_boards.join(', ')}` }}
          </template>
        </v-alert>
        <div v-else>
          <v-row
            v-for="(info, name) in autopilot_info"
            :key="name"
            class="ma-0"
            no-gutters
          >
            <v-col class="text-right ma-0 font-weight-bold">
              {{ name }}:
            </v-col>
            <v-col class="text-left ml-1">
              {{ info.value }}
              <v-tooltip
                v-if="info.docs_url"
                bottom
              >
                <template #activator="{ on, attrs }">
                  <a
                    :href="info.docs_url"
                    target="_blank"
                    rel="noopener noreferrer"
                    v-bind="attrs"
                    v-on="on"
                  >
                    <v-icon small>
                      mdi-file-document-outline
                    </v-icon>
                  </a>
                </template>
                <span>{{ t`Open documentation` }}</span>
              </v-tooltip>
            </v-col>
          </v-row>
          <br>
        </div>
        <not-safe-overlay />
        <v-expansion-panels v-if="is_external_board">
          <v-expansion-panel>
            <v-expansion-panel-header>
              {{ t`Master endpoint` }}
            </v-expansion-panel-header>
            <v-expansion-panel-content>
              <master-endpoint-manager />
            </v-expansion-panel-content>
          </v-expansion-panel>
        </v-expansion-panels>
        <v-expansion-panels v-else>
          <v-expansion-panel>
            <v-expansion-panel-header>
              {{ t`Firmware update` }}
            </v-expansion-panel-header>
            <!-- Eager so a firmware install still running is followed without opening the panel -->
            <v-expansion-panel-content eager>
              <firmware-manager />
            </v-expansion-panel-content>
          </v-expansion-panel>
        </v-expansion-panels>
        <v-expansion-panels v-if="is_sitl">
          <v-expansion-panel>
            <v-expansion-panel-header>
              {{ t`SITL configuration` }}
            </v-expansion-panel-header>
            <v-expansion-panel-content>
              <sitl-configuration />
            </v-expansion-panel-content>
          </v-expansion-panel>
        </v-expansion-panels>
        <v-expansion-panels v-if="settings.is_pirate_mode && isLinuxFlightController">
          <v-expansion-panel>
            <v-expansion-panel-header>
              {{ t`Serial Port Configuration` }}
            </v-expansion-panel-header>
            <v-expansion-panel-content>
              <autopilot-serial-configuration />
            </v-expansion-panel-content>
          </v-expansion-panel>
        </v-expansion-panels>
      </v-card-text>
      <v-card-actions class="d-flex justify-end align-center flex-wrap">
        <v-spacer />
        <v-btn
          v-if="settings.is_pirate_mode"
          color="secondary"
          :block="$vuetify.breakpoint.xs"
          class="ma-1"
          :disabled="restarting || installing_firmware || !is_safe"
          @click="openBoardChangeDialog"
        >
          {{ t`Change board` }}
        </v-btn>
        <v-btn
          v-if="settings.is_pirate_mode"
          class="ma-1"
          :block="$vuetify.breakpoint.xs"
          color="secondary"
          :disabled="restarting || installing_firmware"
          @click="start_autopilot"
        >
          {{ t`Start autopilot` }}
        </v-btn>
        <v-btn
          v-if="settings.is_pirate_mode"
          class="ma-1"
          :block="$vuetify.breakpoint.xs"
          color="secondary"
          :disabled="restarting || installing_firmware"
          @click="stop_autopilot"
        >
          {{ t`Stop autopilot` }}
        </v-btn>
        <v-btn
          v-if="settings.is_pirate_mode && board_supports_restart"
          color="primary"
          class="ma-1"
          :block="$vuetify.breakpoint.xs"
          :disabled="restarting || installing_firmware"
          @click="restart_autopilot"
        >
          {{ t`Restart autopilot` }}
        </v-btn>
      </v-card-actions>
    </v-card>
    <board-change-dialog
      v-model="show_board_change_dialog"
    />
  </v-card>
</template>

<script lang="ts">
import Vue from 'vue'

import ArduCopterBanner from '@/assets/img/banners/ArduCopter.svg'
import ArduPilotBanner from '@/assets/img/banners/ArduPilot.svg'
import ArduPlaneBanner from '@/assets/img/banners/ArduPlane.svg'
import ArduRoverBanner from '@/assets/img/banners/ArduRover.svg'
import ArduSubBanner from '@/assets/img/banners/ArduSub.svg'
import OpenPilotBanner from '@/assets/img/banners/OpenPilot.svg'
import PX4Banner from '@/assets/img/banners/PX4.svg'
import * as AutopilotManager from '@/components/autopilot/AutopilotManagerUpdater'
import {
  fetchAvailableBoards, fetchCurrentBoard, fetchFirmwareInfo, fetchFirmwareVehicleType, fetchVehicleType,
} from '@/components/autopilot/AutopilotManagerUpdater'
import AutopilotSerialConfiguration from '@/components/autopilot/AutopilotSerialConfiguration.vue'
import BoardChangeDialog from '@/components/autopilot/BoardChangeDialog.vue'
import FirmwareManager from '@/components/autopilot/FirmwareManager.vue'
import MasterEndpointManager from '@/components/autopilot/MasterEndpointManager.vue'
import SitlConfiguration from '@/components/autopilot/SitlConfiguration.vue'
import NotSafeOverlay from '@/components/common/NotSafeOverlay.vue'
import { MavAutopilot } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import Notifier from '@/libs/notifier'
import settings from '@/libs/settings'
import { OneMoreTime } from '@/one-more-time'
import autopilot_data from '@/store/autopilot'
import autopilot from '@/store/autopilot_manager'
import bag from '@/store/bag'
import {
  FirmwareInfo, FirmwareVehicleType, FlightController, vehicleDocsUrl,
} from '@/types/autopilot'
import { autopilot_service } from '@/types/frontend_services'
import back_axios from '@/utils/api'

const notifier = new Notifier(autopilot_service)

export default Vue.extend({
  name: 'Autopilot',
  components: {
    BoardChangeDialog,
    FirmwareManager,
    AutopilotSerialConfiguration,
    NotSafeOverlay,
    MasterEndpointManager,
    SitlConfiguration,
  },
  data() {
    return {
      settings,
      show_board_change_dialog: false,
      fetch_available_boards_task: new OneMoreTime({ delay: 5000, disposeWith: this }),
      fetch_current_board_task: new OneMoreTime({ delay: 5000, disposeWith: this }),
      fetch_firmware_info_task: new OneMoreTime({ delay: 5000, disposeWith: this }),
      fetch_vehicle_type_task: new OneMoreTime({ delay: 5000, disposeWith: this }),
      fetch_firmware_vehicle_type_task: new OneMoreTime({ delay: 5000, disposeWith: this }),
    }
  },
  computed: {
    board_supports_restart(): boolean {
      // this is a mavlink command, all boards should support it
      return true
    },
    autopilot_info(): Record<string, { value: string, docs_url?: string }> {
      let version = 'Unknown'
      if (this.firmware_info) {
        version = `${this.firmware_info.version} (${this.firmware_info.type})`
      }

      const record: Record<string, { value: string, docs_url?: string }> = {
        'Board name': { value: this.current_board?.name ?? 'Unknown' },
        Manufacturer: { value: this.current_board?.manufacturer ?? 'Unknown' },
        'Mavlink platform': { value: this.current_board?.platform.name ?? 'Unknown' },
        'Firmware version': { value: version },
        'Vehicle type': {
          value: `${this.vehicle_type ?? 'Unknown'} (${this.firmware_vehicle_type ?? 'Unknown'})`,
          docs_url: vehicleDocsUrl(this.firmware_vehicle_type),
        },
      }

      if (this.current_board?.path) {
        record.Path = { value: this.current_board.path }
      }

      return record
    },
    banner(): string {
      switch (autopilot_data.autopilot_type) {
        case MavAutopilot.MAV_AUTOPILOT_ARDUPILOTMEGA:
          switch (this.firmware_vehicle_type) {
            case FirmwareVehicleType.ArduCopter:
              return ArduCopterBanner
            case FirmwareVehicleType.ArduPlane:
              return ArduPlaneBanner
            case FirmwareVehicleType.ArduRover:
              return ArduRoverBanner
            case FirmwareVehicleType.ArduSub:
              return ArduSubBanner
            default:
              return ArduPilotBanner
          }
        case MavAutopilot.MAV_AUTOPILOT_OPENPILOT:
          return OpenPilotBanner
        case MavAutopilot.MAV_AUTOPILOT_PX4:
          return PX4Banner
        default:
          return undefined
      }
    },
    isLinuxFlightController(): boolean {
      // this is setup this way so we can include other linux boards in the list in the future
      const boardname = this.current_board?.name
      if (!boardname) {
        return false
      }
      return ['Navigator', 'Navigator64', 'SITL'].includes(boardname)
    },
    is_external_board(): boolean {
      return autopilot.current_board?.name === 'Manual'
    },
    is_sitl(): boolean {
      return autopilot.current_board?.name === 'SITL'
    },
    current_board(): FlightController | null {
      return autopilot.current_board
    },
    firmware_info(): FirmwareInfo | null {
      return autopilot.firmware_info
    },
    firmware_vehicle_type(): FirmwareVehicleType | null {
      return autopilot.firmware_vehicle_type
    },
    vehicle_type(): string | null {
      return autopilot.vehicle_type
    },
    board_undefined(): boolean {
      return this.current_board === null
    },
    detected_boards(): string[] {
      return autopilot.available_boards
        .filter((board) => board.name !== 'SITL')
        .map((board) => board.name)
    },
    restarting(): boolean {
      return autopilot.restarting
    },
    installing_firmware(): boolean {
      return autopilot.installing_firmware
    },
    is_safe(): boolean {
      return autopilot_data.is_safe
    },
  },
  mounted() {
    this.fetch_available_boards_task.setAction(fetchAvailableBoards)
    this.fetch_current_board_task.setAction(fetchCurrentBoard)
    this.fetch_firmware_info_task.setAction(fetchFirmwareInfo)
    this.fetch_vehicle_type_task.setAction(fetchVehicleType)
    this.fetch_firmware_vehicle_type_task.setAction(fetchFirmwareVehicleType)
  },
  methods: {
    async enable_wizard(): Promise<void> {
      const payload = { version: 0 }
      await bag.setData('wizard', payload)
        .then((result) => {
          if (result) {
            this.$router.push('/')
            window.location.reload()
          }
        })
        .catch(() => {
          notifier.pushBackError('ENABLE_WIZARD', 'Failed to enable wizard')
        })
    },
    async start_autopilot(): Promise<void> {
      autopilot.setRestarting(true)
      await back_axios({
        method: 'post',
        url: `${autopilot.API_URL}/start`,
        timeout: 10000,
      })
        .catch((error) => {
          notifier.pushBackError('AUTOPILOT_START_FAIL', error)
        })
        .finally(() => {
          autopilot.setRestarting(false)
        })
    },
    async stop_autopilot(): Promise<void> {
      autopilot.setRestarting(true)
      await back_axios({
        method: 'post',
        url: `${autopilot.API_URL}/stop`,
        timeout: 10000,
      })
        .catch((error) => {
          notifier.pushBackError('AUTOPILOT_STOP_FAIL', error)
        })
        .finally(() => {
          autopilot.setRestarting(false)
        })
    },
    async restart_autopilot(): Promise<void> {
      await AutopilotManager.restart()
    },
    openBoardChangeDialog(): void {
      this.show_board_change_dialog = true
    },
  },
})
</script>

<style scoped>
.wizard-btn {
  position: absolute;
  right: 15px;
  top: 0;
}
</style>
