<template>
  <v-card height="100%">
    <v-container fluid class="overflow-auto" style="height: 100%;">
      <v-row justify="center">
        <v-col cols="12" lg="10" xl="8">
          <div class="d-flex align-center mb-6 mt-4">
            <v-avatar color="primary" size="56" class="mr-4">
              <v-icon size="32" color="white">
                mdi-cog
              </v-icon>
            </v-avatar>
            <div>
              <h1 class="text-h5 font-weight-medium">
                {{ t`Settings` }}
              </h1>
              <p class="text-body-2 text--secondary mb-0">
                {{ t`Configure BlueOS system preferences and manage data` }}
              </p>
            </div>
          </div>

          <v-card class="mb-4" elevation="2">
            <v-card-title class="d-flex align-center">
              <v-avatar color="primary" size="36" class="mr-3">
                <v-icon color="white" size="20">
                  mdi-palette
                </v-icon>
              </v-avatar>
              <div>
                <div class="text-subtitle-1 font-weight-medium">
                  {{ t`Appearance` }}
                </div>
                <div class="text-caption text--secondary">
                  {{ t`Customize how BlueOS looks` }}
                </div>
              </div>
            </v-card-title>
            <v-divider />
            <v-card-text>
              <v-row>
                <v-col cols="12" md="6">
                  <v-card
                    class="theme-card h-100"
                    :class="{ 'selected-card': settings.is_dark_theme }"
                    outlined
                    @click="settings.is_dark_theme = true"
                  >
                    <v-card-text class="d-flex align-center pa-4">
                      <v-avatar color="grey darken-3" size="48" class="mr-4">
                        <v-icon color="white" size="24">
                          mdi-weather-night
                        </v-icon>
                      </v-avatar>
                      <div class="flex-grow-1">
                        <div class="text-subtitle-1 font-weight-medium">
                          {{ t`Dark Theme` }}
                        </div>
                        <div class="text-caption text--secondary">
                          {{ t`Easier on the eyes in low-light environments` }}
                        </div>
                      </div>
                      <v-icon v-if="settings.is_dark_theme" color="primary" size="24">
                        mdi-check-circle
                      </v-icon>
                    </v-card-text>
                  </v-card>
                </v-col>
                <v-col cols="12" md="6">
                  <v-card
                    class="theme-card h-100"
                    :class="{ 'selected-card': !settings.is_dark_theme }"
                    outlined
                    @click="settings.is_dark_theme = false"
                  >
                    <v-card-text class="d-flex align-center pa-4">
                      <v-avatar color="amber darken-1" size="48" class="mr-4">
                        <v-icon color="white" size="24">
                          mdi-white-balance-sunny
                        </v-icon>
                      </v-avatar>
                      <div class="flex-grow-1">
                        <div class="text-subtitle-1 font-weight-medium">
                          {{ t`Light Theme` }}
                        </div>
                        <div class="text-caption text--secondary">
                          {{ t`Better visibility in bright environments` }}
                        </div>
                      </div>
                      <v-icon v-if="!settings.is_dark_theme" color="primary" size="24">
                        mdi-check-circle
                      </v-icon>
                    </v-card-text>
                  </v-card>
                </v-col>
              </v-row>

              <v-divider class="my-4" />

              <v-row align="center" no-gutters>
                <v-col cols="12" sm="6">
                  <div class="d-flex align-center">
                    <v-avatar color="primary" size="48" class="mr-4">
                      <v-icon color="white" size="28">
                        mdi-translate
                      </v-icon>
                    </v-avatar>
                    <div>
                      <div class="text-subtitle-1 font-weight-medium">
                        {{ t`Language` }}
                      </div>
                      <div class="text-caption text--secondary">
                        {{ t`Choose the interface language` }}
                      </div>
                    </div>
                  </div>
                </v-col>
                <v-col cols="12" sm="6" class="mt-3 mt-sm-0">
                  <v-select
                    :value="language"
                    :items="languages"
                    item-text="name"
                    item-value="id"
                    outlined
                    hide-details
                    dense
                    @change="setLanguage"
                  />
                </v-col>
              </v-row>

              <v-divider class="my-4" />

              <theme-customization />
            </v-card-text>
          </v-card>

          <v-card class="mb-4" elevation="2">
            <v-card-title class="d-flex align-center">
              <v-avatar color="deep-purple" size="36" class="mr-3">
                <v-icon color="white" size="20">
                  mdi-tune
                </v-icon>
              </v-avatar>
              <div>
                <div class="text-subtitle-1 font-weight-medium">
                  {{ t`Advanced Mode` }}
                </div>
                <div class="text-caption text--secondary">
                  {{ t`Access advanced features and hidden pages` }}
                </div>
              </div>
            </v-card-title>
            <v-divider />
            <v-card-text>
              <v-row align="center" no-gutters class="mb-4">
                <v-col cols="12" sm="8">
                  <div class="d-flex align-center">
                    <v-avatar
                      :color="settings.is_pirate_mode ? 'error' : 'grey'"
                      size="48"
                      class="mr-4"
                    >
                      <v-icon color="white" size="28">
                        {{ settings.is_pirate_mode ? 'mdi-skull-crossbones' : 'mdi-robot-happy' }}
                      </v-icon>
                    </v-avatar>
                    <div>
                      <div class="text-subtitle-1 font-weight-medium">
                        {{ t`Pirate Mode` }}
                      </div>
                      <div class="text-caption text--secondary">
                        {{ settings.is_pirate_mode
                          ? t`Enabled - Advanced features are visible`
                          : t`Show hidden pages and advanced settings`
                        }}
                      </div>
                    </div>
                  </div>
                </v-col>
                <v-col cols="12" sm="4" class="text-sm-right mt-3 mt-sm-0">
                  <v-switch
                    v-model="settings.is_pirate_mode"
                    inset
                    hide-details
                    :label="settings.is_pirate_mode ? 'Enabled' : 'Disabled'"
                    class="mt-0 pt-0 d-inline-flex"
                  />
                </v-col>
              </v-row>

              <v-expand-transition>
                <v-row v-if="settings.is_pirate_mode" align="center" no-gutters>
                  <v-col cols="12" sm="8">
                    <div class="d-flex align-center">
                      <v-avatar
                        :color="settings.is_dev_mode ? 'primary' : 'grey'"
                        size="48"
                        class="mr-4"
                      >
                        <v-icon color="white" size="28">
                          mdi-code-braces
                        </v-icon>
                      </v-avatar>
                      <div>
                        <div class="text-subtitle-1 font-weight-medium">
                          {{ t`Developer Mode` }}
                        </div>
                        <div class="text-caption text--secondary">
                          {{ settings.is_dev_mode
                            ? t`Enabled - Development tools are active`
                            : t`Enable additional debugging and development tools`
                          }}
                        </div>
                      </div>
                    </div>
                  </v-col>
                  <v-col cols="12" sm="4" class="text-sm-right mt-3 mt-sm-0">
                    <v-switch
                      v-model="settings.is_dev_mode"
                      inset
                      hide-details
                      :label="settings.is_dev_mode ? 'Enabled' : 'Disabled'"
                      class="mt-0 pt-0 d-inline-flex"
                    />
                  </v-col>
                </v-row>
              </v-expand-transition>
            </v-card-text>
          </v-card>

          <v-card class="mb-4" elevation="2">
            <v-card-title class="d-flex align-center">
              <v-avatar color="info" size="36" class="mr-3">
                <v-icon color="white" size="20">
                  mdi-database-cog
                </v-icon>
              </v-avatar>
              <div>
                <div class="text-subtitle-1 font-weight-medium">
                  {{ t`Data Management` }}
                </div>
                <div class="text-caption text--secondary">
                  {{ t`Manage logs and system data` }}
                </div>
              </div>
              <v-spacer />
              <v-btn
                color="primary"
                small
                data-testid="settings-download-logs"
                @click="openLogDownload()"
              >
                <v-icon left small>
                  mdi-folder-zip
                </v-icon>
                {{ t`Download logs` }}
              </v-btn>
            </v-card-title>
            <v-divider />
            <v-card-text>
              <v-row align="center" no-gutters class="mb-4">
                <v-col cols="12" sm="6">
                  <div class="d-flex align-center">
                    <v-avatar color="info" size="48" class="mr-4">
                      <v-icon color="white" size="28">
                        mdi-file-document-multiple
                      </v-icon>
                    </v-avatar>
                    <div>
                      <div class="text-subtitle-1 font-weight-medium">
                        {{ t`System Logs` }}
                      </div>
                      <div class="text-caption text--secondary">
                        {{ t`BlueOS service logs` }}
                        <v-chip
                          v-if="log_folder_size"
                          x-small
                          class="ml-2"
                          :color="log_size_warning ? 'warning' : 'grey'"
                        >
                          {{ log_folder_size }}
                        </v-chip>
                      </div>
                    </div>
                  </div>
                </v-col>
                <v-col cols="12" sm="6" class="text-sm-right mt-3 mt-sm-0">
                  <v-btn
                    v-tooltip="t`Download logs for all BlueOS services`"
                    class="mr-2"
                    outlined
                    small
                    :disabled="deletion_in_progress"
                    @click="download_service_log_files"
                  >
                    <v-icon left small>
                      mdi-download
                    </v-icon>
                    {{ t`Download` }}
                  </v-btn>
                  <v-btn
                    v-tooltip="t`Free up space by removing old logs`"
                    outlined
                    small
                    :disabled="disable_remove || deletion_in_progress || downloading"
                    color="error"
                    @click="show_log_clear_confirm = true; pending_log_clear_type = 'service'"
                  >
                    <v-icon left small>
                      mdi-trash-can
                    </v-icon>
                    {{ t`Clear` }}
                  </v-btn>
                </v-col>
              </v-row>

              <v-expand-transition>
                <div v-if="deletion_in_progress" class="mb-4">
                  <v-progress-linear indeterminate color="primary" class="mb-2" />
                  <div class="text-caption">
                    <strong>{{ t`Deleting:` }}</strong> {{ current_deletion_path }}
                  </div>
                  <div class="text-caption text--secondary">
                    {{ t`Freed: ${formatSize(current_deletion_total_size / 1024)}` }}
                  </div>
                </div>
              </v-expand-transition>

              <v-divider class="my-4" />

              <v-row align="center" no-gutters>
                <v-col cols="12" sm="6">
                  <div class="d-flex align-center">
                    <v-avatar color="success" size="48" class="mr-4">
                      <v-icon color="white" size="28">
                        mdi-airplane
                      </v-icon>
                    </v-avatar>
                    <div>
                      <div class="text-subtitle-1 font-weight-medium">
                        {{ t`MAVLink Logs` }}
                      </div>
                      <div class="text-caption text--secondary">
                        {{ t`Autopilot flight logs` }}
                        <v-chip
                          v-if="mavlink_log_folder_size"
                          x-small
                          class="ml-2"
                          :color="mavlink_size_warning ? 'warning' : 'grey'"
                        >
                          {{ mavlink_log_folder_size }}
                        </v-chip>
                      </div>
                    </div>
                  </div>
                </v-col>
                <v-col cols="12" sm="6" class="text-sm-right mt-3 mt-sm-0">
                  <v-btn
                    v-tooltip="t`Download MAVLink logs`"
                    class="mr-2"
                    outlined
                    small
                    :disabled="deletion_in_progress"
                    @click="openLogDownload(['telemetry', 'streamed_binlogs'])"
                  >
                    <v-icon left small>
                      mdi-download
                    </v-icon>
                    {{ t`Download` }}
                  </v-btn>
                  <v-btn
                    v-tooltip="t`Free up space by removing MAVLink logs`"
                    outlined
                    small
                    :disabled="disable_remove_mavlink || deletion_in_progress"
                    color="error"
                    @click="show_log_clear_confirm = true; pending_log_clear_type = 'mavlink'"
                  >
                    <v-icon left small>
                      mdi-trash-can
                    </v-icon>
                    {{ t`Clear` }}
                  </v-btn>
                </v-col>
              </v-row>
            </v-card-text>
          </v-card>

          <v-card class="mb-4" elevation="2">
            <v-card-title class="d-flex align-center">
              <v-avatar color="warning" size="36" class="mr-3">
                <v-icon color="white" size="20">
                  mdi-wrench
                </v-icon>
              </v-avatar>
              <div>
                <div class="text-subtitle-1 font-weight-medium">
                  {{ t`System` }}
                </div>
                <div class="text-caption text--secondary">
                  {{ t`System configuration and maintenance` }}
                </div>
              </div>
            </v-card-title>
            <v-divider />
            <v-card-text>
              <v-row>
                <v-col cols="12" md="6">
                  <v-row align="center" no-gutters>
                    <v-col cols="12" sm="8">
                      <div class="d-flex align-center">
                        <v-avatar color="warning" size="48" class="mr-4">
                          <v-icon color="white" size="28">
                            mdi-wizard-hat
                          </v-icon>
                        </v-avatar>
                        <div>
                          <div class="text-subtitle-1 font-weight-medium">
                            {{ t`Configuration Wizard` }}
                          </div>
                          <div class="text-caption text--secondary">
                            {{ t`Re-run the initial vehicle setup wizard` }}
                          </div>
                        </div>
                      </div>
                    </v-col>
                    <v-col cols="12" class="mt-3">
                      <v-btn
                        v-tooltip="t`Start the configuration wizard`"
                        outlined
                        @click="enable_wizard"
                      >
                        <v-icon left>
                          mdi-wizard-hat
                        </v-icon>
                        {{ t`Run Wizard` }}
                      </v-btn>
                    </v-col>
                  </v-row>
                </v-col>
                <v-col cols="12" md="6">
                  <v-row align="center" no-gutters>
                    <v-col cols="12" sm="8">
                      <div class="d-flex align-center">
                        <v-avatar color="error" size="48" class="mr-4">
                          <v-icon color="white" size="28">
                            mdi-cog-refresh
                          </v-icon>
                        </v-avatar>
                        <div>
                          <div class="text-subtitle-1 font-weight-medium">
                            {{ t`Reset Settings` }}
                          </div>
                          <div class="text-caption text--secondary">
                            {{ t`Restore all BlueOS services to defaults` }}
                          </div>
                        </div>
                      </div>
                    </v-col>
                    <v-col cols="12" class="mt-3">
                      <v-btn
                        v-tooltip="t`Reset all BlueOS settings to factory defaults`"
                        outlined
                        color="error"
                        @click="confirm_reset_settings"
                      >
                        <v-icon left>
                          mdi-cog-refresh
                        </v-icon>
                        {{ t`Reset Settings` }}
                      </v-btn>
                    </v-col>
                  </v-row>
                </v-col>
              </v-row>
            </v-card-text>
          </v-card>
        </v-col>
      </v-row>

      <v-overlay :value="operation_in_progress" z-index="1000">
        <div class="text-center">
          <spinning-logo size="120" :subtitle="operation_description" />
        </div>
      </v-overlay>

      <v-snackbar
        v-model="show_error"
        color="error"
        timeout="5000"
        top
      >
        {{ operation_error }}
        <template #action="{ attrs }">
          <v-btn text v-bind="attrs" @click="show_error = false">
            {{ t`Close` }}
          </v-btn>
        </template>
      </v-snackbar>

      <warning-dialog
        v-model="show_reset_warning"
        :message="resetWarningMessage"
        :confirm-label="t`Yes, reset settings`"
        @confirm="onConfirmResetSettings"
      />

      <warning-dialog
        v-model="show_log_clear_confirm"
        :title="log_clear_confirm_title"
        :message="log_clear_confirm_message"
        :confirm-label="t`Clear logs`"
        @confirm="onConfirmClearLogs"
      />

      <log-download-dialog
        v-model="show_log_download_dialog"
        :initial-categories="log_download_categories"
      />

      <v-dialog width="400" :value="show_reset_dialog" persistent @input="show_reset_dialog = false">
        <v-card>
          <v-card-title class="text-h6">
            <v-icon left color="success">
              mdi-check-circle
            </v-icon>
            {{ t`Settings Reset Complete` }}
          </v-card-title>
          <v-card-text>
            {{ t`Restart the system to finish the settings reset.` }}
          </v-card-text>
          <v-card-actions>
            <v-spacer />
            <v-btn color="primary" @click="reboot_system">
              <v-icon left>
                mdi-restart-alert
              </v-icon>
              {{ t`Reboot` }}
            </v-btn>
          </v-card-actions>
        </v-card>
      </v-dialog>
    </v-container>
  </v-card>
</template>

<script lang="ts">
import Vue from 'vue'

import SpinningLogo from '@/components/common/SpinningLogo.vue'
import WarningDialog from '@/components/common/WarningDialog.vue'
import ThemeCustomization from '@/components/customization/ThemeCustomization.vue'
import LogDownloadDialog from '@/components/logs/LogDownloadDialog.vue'
import { available_languages, resolveLocale } from '@/i18n'
import Notifier from '@/libs/notifier'
import settings from '@/libs/settings'
import { OneMoreTime } from '@/one-more-time'
import bag from '@/store/bag'
import commander from '@/store/commander'
import { LogCategory, ShutdownType } from '@/types/commander'
import { commander_service } from '@/types/frontend_services'
import back_axios from '@/utils/api'
import { prettifySize } from '@/utils/helper_functions'
import { parseStreamingResponse } from '@/utils/streaming'

const notifier = new Notifier(commander_service)

export default Vue.extend({
  name: 'SettingsView',

  components: {
    LogDownloadDialog,
    ThemeCustomization,
    SpinningLogo,
    WarningDialog,
  },

  data() {
    return {
      settings,
      languages: available_languages,
      disable_remove: true,
      disable_remove_mavlink: true,
      log_folder_size: null as null | string,
      mavlink_log_folder_size: null as null | string,
      show_reset_dialog: false,
      show_reset_warning: false,
      show_log_clear_confirm: false,
      show_log_download_dialog: false,
      log_download_categories: undefined as LogCategory[] | undefined,
      pending_log_clear_type: null as null | 'service' | 'mavlink',
      show_error: false,
      operation_in_progress: false,
      operation_description: '',
      operation_error: undefined as undefined | string,
      deletion_in_progress: false,
      downloading: false,
      deletion_log_abort_controller: null as null | AbortController,
      current_deletion_path: '',
      current_deletion_size: 0,
      current_deletion_total_size: 0,
      current_deletion_status: '',
      log_size_bytes: 0,
      mavlink_size_bytes: 0,
      fetch_task: new OneMoreTime({ delay: 30000, disposeWith: this }),
    }
  },

  computed: {
    language(): string {
      return resolveLocale(this.settings.language)
    },
    resetWarningMessage(): string {
      return (
        'Resetting will restore BlueOS services to their default configurations.\n'
        + 'This action cannot be undone. Proceed?'
      )
    },
    log_clear_confirm_title(): string {
      return this.pending_log_clear_type === 'mavlink' ? 'Clear MAVLink logs?' : 'Clear system logs?'
    },
    log_clear_confirm_message(): string {
      if (this.pending_log_clear_type === 'mavlink') {
        return 'All MAVLink (autopilot flight) logs will be permanently deleted. This action cannot be undone.'
      }
      return 'All BlueOS service logs will be permanently deleted. This action cannot be undone.'
    },
    log_size_warning(): boolean {
      const one_hundred_MB = 100 * 2 ** 20
      return this.log_size_bytes >= one_hundred_MB
    },
    mavlink_size_warning(): boolean {
      const one_hundred_MB = 100 * 2 ** 20
      return this.mavlink_size_bytes >= one_hundred_MB
    },
  },

  mounted() {
    this.fetch_task.setAction(async () => {
      await this.get_log_folder_size()
      await this.get_mavlink_log_folder_size()
    })
  },

  methods: {
    openLogDownload(categories?: LogCategory[]): void {
      this.log_download_categories = categories
      this.show_log_download_dialog = true
    },
    prepare_operation(description: string): void {
      this.operation_error = undefined
      this.operation_in_progress = true
      this.operation_description = description
    },

    async setLanguage(value: string): Promise<void> {
      await settings.setLanguage(value)
    },

    formatSize(bytes: number): string {
      return prettifySize(bytes)
    },

    async download_service_log_files(): Promise<void> {
      this.downloading = true
      try {
        window.open(`${commander.API_URL}/services/download_system_logs`, '_blank')
      } finally {
        this.downloading = false
      }
    },

    async get_log_folder_size(): Promise<void> {
      await back_axios({
        url: `${commander.API_URL}/services/check_log_folder_size`,
        method: 'get',
        timeout: 30000,
      })
        .then((response) => {
          const folder_data_bytes = response.data
          const one_hundred_MB = 100 * 2 ** 20
          this.log_size_bytes = folder_data_bytes
          this.disable_remove = folder_data_bytes < one_hundred_MB
          this.log_folder_size = this.formatSize(folder_data_bytes / 1024)
        })
        .catch((error) => {
          notifier.pushBackError('GET_SERVICES_LOG_SIZE', error)
        })
    },

    async get_mavlink_log_folder_size(): Promise<void> {
      await back_axios({
        url: `${commander.API_URL}/services/check_mavlink_log_folder_size`,
        method: 'get',
        timeout: 30000,
      })
        .then((response) => {
          const folder_data_bytes = response.data
          const one_hundred_MB = 100 * 2 ** 20
          this.mavlink_size_bytes = folder_data_bytes
          this.disable_remove_mavlink = folder_data_bytes < one_hundred_MB
          this.mavlink_log_folder_size = this.formatSize(folder_data_bytes / 1024)
        })
        .catch((error) => {
          notifier.pushBackError('GET_MAVLINK_LOG_SIZE', error)
        })
    },

    confirm_reset_settings(): void {
      this.show_reset_warning = true
    },

    onConfirmResetSettings(): void {
      this.show_reset_warning = false
      this.reset_settings()
    },

    onConfirmClearLogs(): void {
      if (this.pending_log_clear_type === 'service') {
        this.remove_service_log_files()
      } else if (this.pending_log_clear_type === 'mavlink') {
        this.remove_mavlink_log_files()
      }
    },

    async reset_settings(): Promise<void> {
      this.prepare_operation('Resetting settings...')

      await back_axios({
        url: `${commander.API_URL}/settings/reset`,
        method: 'post',
        params: {
          i_know_what_i_am_doing: true,
        },
        timeout: 30000,
      })
        .then(() => {
          this.show_reset_dialog = true
        })
        .catch((error) => {
          this.operation_error = String(error)
          this.show_error = true
          notifier.pushBackError('RESET_SETTINGS_FAIL', error)
        })
      this.operation_in_progress = false
    },

    reboot_system(): void {
      commander.shutdown(ShutdownType.Reboot)
    },

    async remove_service_log_files(): Promise<void> {
      this.deletion_log_abort_controller = new AbortController()
      this.deletion_in_progress = true
      this.current_deletion_path = '...'
      this.current_deletion_size = 0
      this.current_deletion_total_size = 0
      this.current_deletion_status = 'Starting deletion...'

      try {
        await back_axios({
          url: `${commander.API_URL}/services/remove_log_stream`,
          method: 'post',
          params: {
            i_know_what_i_am_doing: true,
          },
          responseType: 'text',
          onDownloadProgress: (progressEvent) => {
            const response = progressEvent.event?.target?.response
            if (!response) {
              return
            }
            let result = parseStreamingResponse(response)
            result = result.filter((fragment) => fragment.fragment !== -1)
            const last_fragment = result.last()
            const total_deleted = result
              .reduce((acc, fragment) => acc + (JSON.parse(fragment?.data ?? '{}')?.size ?? 0), 0)

            if (last_fragment?.data) {
              try {
                const info = JSON.parse(last_fragment.data)
                this.current_deletion_path = info.path.length > 40 ? `...${info.path.slice(-35)}` : info.path
                this.current_deletion_size = info.size
                this.current_deletion_total_size = total_deleted
                this.current_deletion_status = info.success ? 'Deleting..' : 'Failed to delete file..'
              } catch (e) {
                console.error('Error parsing deletion info:', e)
              }
            }
          },
          signal: this.deletion_log_abort_controller?.signal,
        })
      } catch (error) {
        this.operation_error = String(error)
        this.show_error = true
        notifier.pushBackError('REMOVE_SERVICES_LOG_FAIL', error)
      } finally {
        this.operation_in_progress = false
        this.deletion_in_progress = false
        this.current_deletion_path = ''
        this.current_deletion_size = 0
        this.current_deletion_status = ''
        this.show_log_clear_confirm = false
        this.pending_log_clear_type = null
      }

      this.get_log_folder_size()
    },

    async remove_mavlink_log_files(): Promise<void> {
      this.deletion_log_abort_controller = new AbortController()
      this.deletion_in_progress = true
      this.current_deletion_path = '...'
      this.current_deletion_size = 0
      this.current_deletion_total_size = 0
      this.current_deletion_status = 'Starting deletion...'

      try {
        await back_axios({
          url: `${commander.API_URL}/services/remove_mavlink_log_stream`,
          method: 'post',
          params: {
            i_know_what_i_am_doing: true,
          },
          responseType: 'text',
          onDownloadProgress: (progressEvent) => {
            const response = progressEvent.event?.target?.response
            if (!response) {
              return
            }
            let result = parseStreamingResponse(response)
            result = result.filter((fragment) => fragment.fragment !== -1)
            const last_fragment = result.last()
            const total_deleted = result
              .reduce((acc, fragment) => acc + (JSON.parse(fragment?.data ?? '{}')?.size ?? 0), 0)

            if (last_fragment?.data) {
              try {
                const info = JSON.parse(last_fragment.data)
                this.current_deletion_path = info.path.length > 40 ? `...${info.path.slice(-35)}` : info.path
                this.current_deletion_size = info.size
                this.current_deletion_total_size = total_deleted
                this.current_deletion_status = info.success ? 'Deleting..' : 'Failed to delete file..'
              } catch (e) {
                console.error('Error parsing deletion info:', e)
              }
            }
          },
          signal: this.deletion_log_abort_controller?.signal,
        })
      } catch (error) {
        this.operation_error = String(error)
        this.show_error = true
        notifier.pushBackError('REMOVE_MAVLINK_LOG_FAIL', error)
      } finally {
        this.deletion_in_progress = false
        this.current_deletion_path = ''
        this.current_deletion_size = 0
        this.current_deletion_status = ''
        this.show_log_clear_confirm = false
        this.pending_log_clear_type = null
      }

      this.get_mavlink_log_folder_size()
    },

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
  },
})
</script>

<style scoped>
.theme-card {
  transition: all 0.2s ease;
  cursor: pointer;
}

.theme-card:hover {
  border-color: var(--v-primary-base) !important;
}

.theme-card.selected-card {
  border-color: var(--v-primary-base) !important;
  border-width: 2px;
}

.h-100 {
  height: 100%;
}
</style>
