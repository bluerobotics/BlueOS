<template>
  <v-dialog
    :value="value"
    max-width="600"
    @input="emitInput"
  >
    <v-card data-testid="log-download-dialog">
      <v-card-title>
        <v-icon left>
          mdi-folder-zip
        </v-icon>
        {{ t`Download logs` }}
      </v-card-title>
      <v-card-text>
        <div
          v-for="category in visible_categories"
          :key="category.id"
          class="mb-3"
        >
          <div class="d-flex align-center">
            <v-checkbox
              :input-value="selected.includes(category.id)"
              :label="category.title"
              :data-testid="`log-download-category-${category.id}`"
              class="mt-0 pt-0"
              hide-details
              dense
              @change="setSelected(category.id, $event)"
            />
            <v-spacer />
            <v-chip
              x-small
              class="ml-2"
              :data-testid="`log-download-estimate-${category.id}`"
            >
              <v-progress-circular
                v-if="loading"
                indeterminate
                size="10"
                width="2"
              />
              <template v-else>
                {{ estimate(category.id) }}
              </template>
            </v-chip>
          </div>
          <div class="text-caption text--secondary category-details">
            {{ category.description }}
          </div>
          <div
            v-if="latest(category.id)"
            class="text-caption text--secondary category-details"
            :data-testid="`log-download-latest-${category.id}`"
          >
            {{ latest(category.id) }}
          </div>
          <div
            v-if="category.id === 'autopilot' && is_serial_board"
            class="text-caption warning--text category-details"
            data-testid="log-download-serial-hint"
          >
            {{ t`This flight controller keeps .BIN logs on its own SD card.` }}
            {{ t`Download them with a ground station over MAVLink.` }}
          </div>
        </div>

        <div class="text-subtitle-2 mt-4 mb-2">
          {{ t`Time range` }}
        </div>
        <v-btn-toggle
          v-model="range"
          mandatory
          dense
          color="primary"
          class="flex-wrap"
        >
          <v-btn
            v-for="option in range_options"
            :key="option.value"
            :value="option.value"
            small
          >
            {{ option.text }}
          </v-btn>
        </v-btn-toggle>
        <v-text-field
          v-if="range === 'custom'"
          v-model="custom_since"
          type="date"
          :label="t`Modified since`"
          min="1970-01-01"
          :max="today"
          class="mt-4"
          dense
          outlined
          hide-details
        />

        <v-alert
          v-if="autopilot_logs_look_old"
          type="warning"
          class="mt-4 mb-0"
          dense
          outlined
          data-testid="log-download-hidden-autopilot"
        >
          {{ hidden_autopilot_text }}
          {{ t`Vehicle clocks without internet may be wrong, so recent logs can look old.` }}
          <div class="mt-2">
            <v-btn
              small
              outlined
              color="warning"
              data-testid="log-download-include-all-time"
              @click="range = 'all'"
            >
              {{ t`Switch time range to All time` }}
            </v-btn>
          </div>
        </v-alert>
        <div
          v-else-if="hidden_autopilot_logs > 0"
          class="mt-4 text-caption text--secondary"
          data-testid="log-download-hidden-autopilot"
        >
          {{ hidden_autopilot_text }}
        </div>
        <v-alert
          v-if="error || download_error"
          type="error"
          class="mt-4 mb-0"
          dense
          outlined
          data-testid="log-download-error"
        >
          {{ error || download_error }}
        </v-alert>
        <div
          v-if="!error"
          class="mt-4 text-body-2"
          data-testid="log-download-total"
        >
          {{ total_text }}
        </div>
      </v-card-text>
      <v-card-actions>
        <v-btn
          v-if="!on_log_browser"
          text
          data-testid="log-download-browse"
          @click="openLogBrowser"
        >
          <v-icon left>
            mdi-file-tree
          </v-icon>
          {{ t`Browse individual logs` }}
        </v-btn>
        <v-spacer />
        <v-btn
          text
          @click="emitInput(false)"
        >
          {{ t`Cancel` }}
        </v-btn>
        <v-btn
          color="primary"
          data-testid="log-download-confirm"
          :disabled="!can_download"
          :loading="checking"
          @click="download"
        >
          <v-icon left>
            mdi-download
          </v-icon>
          {{ t`Download` }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import { format, subDays } from 'date-fns'
import { msgid, ngettext, t } from 'ttag'
import Vue, { PropType } from 'vue'

import autopilot from '@/store/autopilot_manager'
import commander, { logsDownloadUrl } from '@/store/commander'
import { SERIAL_PLATFORMS } from '@/types/autopilot'
import { LogCategory, LogsQuery, LogsSummary } from '@/types/commander'
import { getErrorMessage } from '@/types/common'
import back_axios from '@/utils/api'
import { prettifySize } from '@/utils/helper_functions'

type Range = 'day' | 'week' | 'month' | 'all' | 'custom'

interface DialogCategory {
  id: LogCategory
  title: string
  description: string
}

const LOG_BROWSER_PATH = '/vehicle/logs'
const DEFAULT_CATEGORIES: LogCategory[] = ['autopilot', 'system']
const DAY_SECONDS = 24 * 60 * 60
const RANGE_SECONDS: Partial<Record<Range, number>> = {
  day: DAY_SECONDS,
  week: 7 * DAY_SECONDS,
  month: 30 * DAY_SECONDS,
}

function formatLogDate(unix_seconds: number): string {
  const date = new Date(unix_seconds * 1000)
  return format(date, date.getFullYear() === new Date().getFullYear() ? 'MMM d, HH:mm' : 'MMM d yyyy, HH:mm')
}

export default Vue.extend({
  name: 'LogDownloadDialog',
  props: {
    value: {
      type: Boolean,
      required: true,
    },
    // Preselected when the dialog opens; categories hidden for having no files are left out
    initialCategories: {
      type: Array as PropType<LogCategory[]>,
      default: () => DEFAULT_CATEGORIES,
    },
  },
  data() {
    const categories: DialogCategory[] = [
      {
        id: 'autopilot',
        title: t`Autopilot logs (.BIN)`,
        description: t`Flight logs recorded by the autopilot. Usually what developers ask for.`,
      },
      {
        id: 'telemetry',
        title: t`Telemetry logs (.tlog)`,
        description: t`MAVLink telemetry recorded by BlueOS (only when telemetry logging is enabled).`,
      },
      {
        id: 'streamed_binlogs',
        title: t`MAVLink-streamed binlogs`,
        description: t`Autopilot logs streamed over MAVLink, when LOG_BACKEND_TYPE includes MAVLink.`,
      },
      {
        id: 'system',
        title: t`BlueOS system logs`,
        description: t`Service logs and host diagnostics (journal, dmesg, USB devices).`,
      },
    ]
    return {
      categories,
      range_options: [
        { value: 'day', text: t`Last 24 hours` },
        { value: 'week', text: t`Last 7 days` },
        { value: 'month', text: t`Last 30 days` },
        { value: 'all', text: t`All time` },
        { value: 'custom', text: t`Custom` },
      ] as { value: Range, text: string }[],
      selected: [...DEFAULT_CATEGORIES],
      range: 'week' as Range,
      custom_since: format(subDays(new Date(), 7), 'yyyy-MM-dd'),
      today: format(new Date(), 'yyyy-MM-dd'),
      summary: null as LogsSummary | null,
      loading: false,
      checking: false,
      error: null as string | null,
      download_error: null as string | null,
      summary_request: 0,
    }
  },
  computed: {
    on_log_browser(): boolean {
      return this.$route.path === LOG_BROWSER_PATH
    },
    is_serial_board(): boolean {
      const platform = autopilot.current_board?.platform
      return platform !== undefined && SERIAL_PLATFORMS.includes(platform)
    },
    has_streamed_binlogs(): boolean {
      return (this.summary?.streamed_binlogs.total_files ?? 0) > 0
    },
    visible_categories(): DialogCategory[] {
      return this.categories.filter((category) => category.id !== 'streamed_binlogs' || this.has_streamed_binlogs)
    },
    active_categories(): LogCategory[] {
      return this.visible_categories
        .map((category) => category.id)
        .filter((category) => this.selected.includes(category))
    },
    custom_since_valid(): boolean {
      // The vehicle rejects negative unix times; NaN fails this comparison too
      return this.range !== 'custom' || new Date(`${this.custom_since}T00:00:00`).getTime() >= 0
    },
    total_files(): number {
      return this.active_categories.reduce((total, category) => total + (this.summary?.[category].files ?? 0), 0)
    },
    total_bytes(): number {
      return this.active_categories.reduce((total, category) => total + (this.summary?.[category].bytes ?? 0), 0)
    },
    total_text(): string {
      if (this.active_categories.isEmpty()) {
        return t`Select at least one kind of log to download.`
      }
      if (!this.custom_since_valid) {
        return t`Pick a valid date.`
      }
      if (this.loading || !this.summary) {
        return t`Estimating download size...`
      }
      const files = this.total_files
      const size = prettifySize(this.total_bytes / 1024)
      const total = ngettext(msgid`${files} file, ~${size}`, `${files} files, ~${size}`, files)
      return this.active_categories.includes('system') ? `${total} ${t`plus fresh host diagnostics`}` : total
    },
    hidden_autopilot_logs(): number {
      const summary = this.summary?.autopilot
      if (!summary || this.loading || this.range === 'all' || !this.active_categories.includes('autopilot')) {
        return 0
      }
      return summary.total_files - summary.files
    },
    // No autopilot log in range while older ones exist is what a vehicle clock set in the past looks like
    autopilot_logs_look_old(): boolean {
      return this.hidden_autopilot_logs > 0 && this.summary?.autopilot.files === 0
    },
    hidden_autopilot_text(): string {
      const count = this.hidden_autopilot_logs
      return ngettext(
        msgid`${count} older autopilot log is outside this range.`,
        `${count} older autopilot logs are outside this range.`,
        count,
      )
    },
    can_download(): boolean {
      if (this.active_categories.isEmpty() || this.loading || this.checking || !this.custom_since_valid) {
        return false
      }
      // Host diagnostics are generated on download, so system logs are never empty
      return this.active_categories.includes('system') || !this.summary || this.total_files > 0
    },
  },
  watch: {
    value(open: boolean): void {
      if (open) {
        this.onOpen()
      }
    },
    range(): void {
      this.fetchSummary()
    },
    custom_since(): void {
      this.fetchSummary()
    },
    is_serial_board(serial: boolean): void {
      if (serial) {
        this.setSelected('autopilot', false)
      }
    },
  },
  mounted() {
    if (this.value) {
      this.onOpen()
    }
  },
  methods: {
    emitInput(state: boolean): void {
      this.$emit('input', state)
    },
    onOpen(): void {
      this.today = format(new Date(), 'yyyy-MM-dd')
      this.download_error = null
      // Serial boards keep their .BIN logs on the board itself, so the folder is usually empty
      this.selected = this.initialCategories
        .filter((category) => category !== 'autopilot' || !this.is_serial_board)
      if (autopilot.current_board === null) {
        this.fetchBoard()
      }
      this.fetchSummary()
    },
    fetchBoard(): void {
      // Only used for the serial board hint, so failures are not worth a global notification
      back_axios({ method: 'get', url: `${autopilot.API_URL}/board`, timeout: 30000 })
        .then((response) => autopilot.setCurrentBoard(response.data))
        .catch(() => undefined)
    },
    openLogBrowser(): void {
      this.emitInput(false)
      this.$router.push(LOG_BROWSER_PATH)
    },
    setSelected(category: LogCategory, checked: boolean): void {
      this.download_error = null
      this.selected = checked
        ? [...this.selected, category]
        : this.selected.filter((selected_category) => selected_category !== category)
    },
    timeQuery(): Pick<LogsQuery, 'since' | 'max_age'> {
      if (this.range === 'custom') {
        return { since: new Date(`${this.custom_since}T00:00:00`).getTime() / 1000 }
      }
      // Relative ranges are resolved by the vehicle, whose clock also dated the log files
      const max_age = RANGE_SECONDS[this.range]
      return max_age === undefined ? {} : { max_age }
    },
    estimate(category: LogCategory): string {
      const summary = this.summary?.[category]
      if (!summary) {
        return '-'
      }
      const { files } = summary
      const size = prettifySize(summary.bytes / 1024)
      return ngettext(msgid`${files} file · ${size}`, `${files} files · ${size}`, files)
    },
    latest(category: LogCategory): string | null {
      const newest = this.summary?.[category].newest
      if (newest === undefined || newest === null) {
        return null
      }
      const date = formatLogDate(newest)
      return t`Latest: ${date} (vehicle clock)`
    },
    async fetchSummary(): Promise<void> {
      if (!this.value) {
        return
      }
      this.summary_request += 1
      const request = this.summary_request
      this.error = null
      this.download_error = null
      if (!this.custom_since_valid) {
        this.summary = null
        this.loading = false
        return
      }
      this.loading = true
      try {
        const summary = await commander.getLogsSummary({
          categories: this.categories.map((category) => category.id),
          ...this.timeQuery(),
        })
        if (request === this.summary_request) {
          this.summary = summary
        }
      } catch (error) {
        if (request === this.summary_request) {
          this.summary = null
          this.error = t`Could not estimate log sizes: ${getErrorMessage(error)}`
        }
      } finally {
        if (request === this.summary_request) {
          this.loading = false
        }
      }
    },
    async download(): Promise<void> {
      const query: LogsQuery = { categories: this.active_categories, ...this.timeQuery() }
      this.checking = true
      this.download_error = null
      try {
        await commander.checkLogsDownload(query)
      } catch (error) {
        this.download_error = t`Could not download logs: ${getErrorMessage(error)}`
        return
      } finally {
        this.checking = false
      }
      // Popup blockers drop window.open after an await, a download link is not a popup
      const link = document.createElement('a')
      link.href = logsDownloadUrl(query)
      link.download = ''
      link.click()
      this.emitInput(false)
    },
  },
})
</script>

<style scoped>
.category-details {
  margin-left: 32px;
}
</style>
