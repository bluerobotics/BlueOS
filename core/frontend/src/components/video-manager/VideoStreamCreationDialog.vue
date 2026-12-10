<template>
  <v-dialog
    data-testid="video-stream-creation-dialog"
    width="500"
    :value="show"
    @input="showDialog"
  >
    <v-card>
      <v-card-title>
        {{ t`Stream creation` }}
      </v-card-title>

      <v-card-text class="d-flex flex-column pb-0">
        <v-form
          ref="form"
          lazy-validation
        >
          <v-text-field
            v-model="stream_name"
            :counter="100"
            :label="t`Stream nickname`"
            :rules="[validate_required_field]"
          />

          <v-select
            v-model="selected_encode"
            :items="available_encodes"
            :label="t`Encoding`"
            :disabled="is_redirect_source"
            :rules="[validate_required_field]"
            @change="change_endpoints_from_encode($event)"
          />
          <v-select
            v-model="selected_size"
            :items="available_sizes"
            :label="size_selector_label"
            :disabled="!selected_format || is_redirect_source"
            :rules="[validate_not_null]"
          />
          <v-select
            v-model="selected_interval"
            :items="available_framerates"
            :label="framerate_selector_label"
            :disabled="!selected_size || is_redirect_source"
            :rules="[validate_not_null]"
          />

          <div
            v-for="(endpoint, index) in stream_endpoints"
            :key="index"
            class="endpoint-row d-flex justify-space-between align-center"
          >
            <v-select
              :items="availableStreamTypes(endpoint)"
              :value="selectedStreamType(endpoint)"
              class="endpoint-protocol mr-10"
              @change="set_default_address_for_stream(index, $event)"
            >
              <template #item="{ item }">
                <v-tooltip :disabled="!item.pirate" bottom>
                  <template #activator="{ on, attrs }">
                    <div
                      style="width: 100%;"
                      v-bind="attrs"
                      v-on="on"
                    >
                      <v-list-item-content>
                        <v-list-item-title
                          :style="item.pirate ? 'color: var(--v-warning-base);' : ''"
                          v-text="item.text"
                        />
                      </v-list-item-content>
                    </div>
                  </template>
                  <span>{{ item.desc }}</span>
                </v-tooltip>
              </template>
            </v-select>
            <v-text-field
              v-model="stream_endpoints[index]"
              :label="t`Stream endpoint`"
              :rules="[validate_required_field, is_valid_schema, is_endpoint_combining_correct, no_repetitions]"
              @change="validateForm"
            />
            <v-btn
              v-if="stream_endpoints.length > 1"
              color="fail"
              rounded
              small
              icon
              @click="removeEndpoint(index)"
            >
              <v-icon>mdi-close-thick</v-icon>
            </v-btn>
            <v-btn
              v-if="(index + 1) === stream_endpoints.length"
              color="primary"
              rounded
              small
              icon
              @click="addNewEndpoint"
            >
              <v-icon>mdi-plus-thick</v-icon>
            </v-btn>
          </div>

          <v-expansion-panels
            v-if="settings.is_pirate_mode"
          >
            <v-expansion-panel>
              <v-expansion-panel-header>
                {{ t`Extra configuration` }}
              </v-expansion-panel-header>
              <v-expansion-panel-content>
                <v-checkbox
                  v-model="is_thermal"
                  :label="t`Thermal camera`"
                />
                <v-checkbox
                  v-model="is_disable_lazy"
                  :label="t`Disable Lazy`"
                />
                <v-checkbox
                  v-model="is_disable_mavlink"
                  :label="t`Disable Mavlink`"
                />
                <v-checkbox
                  v-model="is_disable_thumbnails"
                  :label="t`Disable Thumbnails`"
                />
                <v-checkbox
                  v-model="is_disable_zenoh"
                  :label="t`Disable Zenoh`"
                />
              </v-expansion-panel-content>
            </v-expansion-panel>
          </v-expansion-panels>

          <v-divider class="ma-3" />

          <p
            v-if="device.name === 'Fake source'"
            class="text-caption"
          >
            <!-- eslint-disable-next-line max-len -->
            {{ t`Be aware that "Fake source" streams consume a lot of computing power. If you just need it for connection tests we recommend you to use small resolutions and low framerates.` }}
          </p>
        </v-form>
        <v-alert
          v-if="is_mjpg_or_raw_encode"
          type="warning"
          dense
        >
          <!-- eslint-disable-next-line max-len -->
          {{ t`This stream uses MJPEG or uncompressed video. Cockpit can't play these formats, and they require more network bandwidth. We recommend switching to H.264 or H.265.` }}
        </v-alert>
      </v-card-text>
      <v-card-actions
        class="pt-1"
      >
        <v-btn
          color="primary"
          @click="showDialog(false)"
        >
          {{ t`Cancel` }}
        </v-btn>

        <v-spacer />

        <v-btn
          color="primary"
          @click="createStream"
        >
          {{ finishButtonText }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { PropType } from 'vue'

import settings from '@/libs/settings'
import beacon from '@/store/beacon'
import {
  CreatedStream, Device, Format, FrameInterval, Size, StreamPrototype, StreamType, VideoCaptureType,
  VideoEncodeTypeEnum,
} from '@/types/video'
import { VForm } from '@/types/vuetify'
import {
  isNotEmpty,
  isRtspAddress,
  isRtspVariantAddress,
  isUdpAddress,
} from '@/utils/pattern_validators'

export default Vue.extend({
  name: 'VideoStreamCreationDialog',
  model: {
    prop: 'show',
    event: 'visibilityChange',
  },
  props: {
    show: {
      type: Boolean,
      default: false,
    },
    device: {
      type: Object as PropType<Device>,
      required: true,
    },
    finishButtonText: {
      type: String,
      required: false,
      default: t`Create`,
    },
    stream: {
      type: Object as PropType<StreamPrototype>,
      required: false,
      default() {
        return {
          name: `Stream ${this.device.source}`,
          encode: undefined,
          dimensions: undefined,
          interval: undefined,
          endpoints: [''],
          thermal: false,
          disable_lazy: false,
          disable_mavlink: false,
          disable_thumbnails: false,
          disable_zenoh: false,
        }
      },
    },
  },
  data() {
    const format_match = this.device.formats
      .find((format) => format.encode === this.stream.encode)
    const size_match = format_match?.sizes
      .find((size) => size.width === this.stream.dimensions?.width && size.height === this.stream.dimensions?.height)

    return {
      stream_name: this.stream.name,
      selected_encode: this.stream.encode,
      selected_size: size_match || null,
      selected_interval: this.stream.interval,
      stream_endpoints: this.stream.endpoints,
      is_thermal: this.stream.thermal,
      is_disable_lazy: this.stream.disable_lazy,
      is_disable_mavlink: this.stream.disable_mavlink,
      is_disable_thumbnails: this.stream.disable_thumbnails,
      is_disable_zenoh: this.stream.disable_zenoh,
      settings,
    }
  },
  computed: {
    form(): VForm {
      return this.$refs.form as VForm
    },
    format_required(): boolean {
      return !this.is_redirect_source
    },
    is_redirect_source(): boolean {
      return this.device.name === 'Redirect source'
    },
    is_mjpg_or_raw_encode(): boolean {
      return typeof this.selected_encode === 'string'
        && ![VideoEncodeTypeEnum.H264, VideoEncodeTypeEnum.H265].includes(this.selected_encode)
    },
    created_stream(): (CreatedStream | null) {
      if (this.format_required && (this.selected_encode === null
        || this.selected_size === null
        || this.selected_interval === null
        || this.stream_name === '')) {
        return null
      }
      return {
        name: this.stream_name,
        source: this.device.source,
        stream_information: {
          endpoints: this.stream_endpoints,
          configuration: {
            type: this.device.source === 'Redirect' ? VideoCaptureType.Redirect : VideoCaptureType.Video,
            encode: this.selected_encode,
            height: this.selected_size?.height,
            width: this.selected_size?.width,
            frame_interval: this.selected_interval,
          },
          extended_configuration: {
            thermal: this.is_thermal,
            disable_lazy: this.is_disable_lazy,
            disable_mavlink: this.is_disable_mavlink,
            disable_thumbnails: this.is_disable_thumbnails,
            disable_zenoh: this.is_disable_zenoh,
          },
        },
      }
    },
    size_selector_label(): string {
      return this.selected_format ? 'Size' : 'Choose an encoding to show available sizes...'
    },
    framerate_selector_label(): string {
      return this.selected_size ? 'Framerate' : 'Choose a size to show available framerates...'
    },
    selected_format(): (Format | null) {
      if (this.selected_encode === null) {
        return null
      }
      const match_format = this.device.formats.find((format) => format.encode === this.selected_encode)
      return match_format === undefined ? null : match_format
    },
    available_encodes(): {text: string, value: VideoEncodeTypeEnum}[] {
      // Filter out any unknown encode types
      const supported_formats = this.device.formats.filter((format) => typeof format.encode === 'string')
      return supported_formats.map((format) => ({
        text: format.encode as VideoEncodeTypeEnum, value: format.encode as VideoEncodeTypeEnum,
      }))
    },
    available_sizes(): {text: string, value: Size}[] {
      if (this.selected_format === null) {
        return []
      }
      return this.selected_format.sizes
        .map((size) => ({ text: `${size.width} x ${size.height}`, value: size }))
        .sort((a, b) => a.value.width - b.value.width)
        .reverse()
    },
    available_framerates(): {text: string, value: FrameInterval}[] {
      if (this.selected_size === null) {
        return []
      }
      return this.selected_size.intervals
        .map((interval) => ({ text: `${Math.round(interval.denominator / interval.numerator)} FPS`, value: interval }))
        .sort((a, b) => a.value.numerator - b.value.numerator)
    },
    user_ip_address(): string {
      return beacon.client_ip_address
    },
    vehicle_ip_address(): string {
      return beacon.nginx_ip_address
    },
    sanitized_stream_name(): string {
      return this.stream_name.replace(/[^a-z0-9]/gi, '_').toLowerCase()
    },
  },
  watch: {
    show(newVal: boolean) {
      if (newVal) {
        this.resetFormFromStream()
      }
    },
  },
  mounted() {
    this.set_default_configurations()
  },
  methods: {
    resetFormFromStream(): void {
      const format_match = this.device.formats
        .find((format) => format.encode === this.stream.encode)
      const size_match = format_match?.sizes
        .find((size) => size.width === this.stream.dimensions?.width
          && size.height === this.stream.dimensions?.height)

      this.stream_name = this.stream.name
      this.selected_encode = this.stream.encode
      this.selected_size = size_match || null
      this.selected_interval = this.stream.interval
      this.stream_endpoints = this.stream.endpoints
      this.is_thermal = this.stream.thermal
      this.is_disable_lazy = this.stream.disable_lazy
      this.is_disable_mavlink = this.stream.disable_mavlink
      this.is_disable_thumbnails = this.stream.disable_thumbnails
      this.is_disable_zenoh = this.stream.disable_zenoh
      this.set_default_configurations()
    },
    validate_required_field(input: string | null): (true | string) {
      if (!this.format_required) {
        return true
      }
      return input !== null && isNotEmpty(input) ? true : 'Required field.'
    },
    validate_not_null(input: string | null): (true | string) {
      if (!this.format_required) {
        return true
      }
      return input !== null ? true : 'Required field.'
    },

    is_valid_schema(input: string): (true | string) {
      return isUdpAddress(input)
        || isRtspAddress(input)
        || isRtspVariantAddress(input)
        ? true
        : 'Invalid UDP/RTSP stream endpoint.'
    },
    is_endpoint_combining_correct(): (true | string) {
      const rtsp_endpoints = this.stream_endpoints.filter(isRtspAddress)
      const udp_endpoints = this.stream_endpoints.filter(isUdpAddress)
      if (rtsp_endpoints.length > 1) {
        return 'You can only have one RTSP endpoint.'
      }
      if (rtsp_endpoints.length > 0 && udp_endpoints.length > 0) {
        return 'You cannot mix UDP and RTSP endpoints.'
      }
      return true
    },
    no_repetitions(input: string): (true | string) {
      if (this.stream_endpoints.filter((x) => x === input).length > 1) {
        return 'Streams must be unique'
      }
      return true
    },
    validateForm(): boolean {
      return this.form.validate()
    },
    createStream(): boolean | string {
      // Validate form before proceeding with API request
      if (!this.validateForm()) {
        return false
      }

      if (this.created_stream === null) {
        return false
      }
      this.$emit('streamChange', this.created_stream)
      this.showDialog(false)
      return true
    },
    addNewEndpoint() {
      this.validateForm()
      this.stream_endpoints.push('')
      this.set_default_address_for_stream(this.stream_endpoints.length - 1, StreamType.UDP)
      this.validateForm()
    },
    removeEndpoint(index: number) {
      this.validateForm()
      this.stream_endpoints.splice(index, 1)
      this.validateForm()
    },
    showDialog(state: boolean) {
      this.$emit('visibilityChange', state)
    },
    selectedStreamType(endpoint: string): StreamType {
      if (endpoint.startsWith('rtspu://')) return StreamType.RTSPU
      if (endpoint.startsWith('rtsp://')) return StreamType.RTSP
      if (endpoint.startsWith('rtspt://')) return StreamType.RTSPT
      if (endpoint.startsWith('rtsph://')) return StreamType.RTSPH
      if (endpoint.startsWith('udp265://')) return StreamType.UDP265
      return StreamType.UDP
    },
    availableStreamTypes(endpoint: string): {text: StreamType, pirate: boolean, desc?: string}[] {
      const selected = this.selectedStreamType(endpoint)

      const protocols = [
        { text: StreamType.RTSP, pirate: false },
        { text: StreamType.UDP, pirate: false },
        { text: StreamType.UDP265, pirate: false },
      ]

      const pirateModeProtocols = [
        { text: StreamType.RTSPU, pirate: true, desc: 'Enables RTSP through UDP and UDP Multicast only' },
        { text: StreamType.RTSPT, pirate: true, desc: 'Enables RTSP through TCP only' },
        { text: StreamType.RTSPH, pirate: true, desc: 'Enables RTSP through TCP tunneled via HTTP' },
      ]

      if (settings.is_pirate_mode) {
        protocols.push(...pirateModeProtocols)
      }

      // In case a pirate mode protocol was selected but user changed to normal mode
      if (!protocols.some((p) => p.text === selected)) {
        protocols.push(
          pirateModeProtocols.find((p) => p.text === selected) ?? { text: selected, pirate: false },
        )
      }

      return protocols
    },
    change_endpoints_from_encode(encode: VideoEncodeTypeEnum) {
      this.stream_endpoints = this.stream_endpoints.map((endpoint) => {
        if (encode === VideoEncodeTypeEnum.H264) {
          if (endpoint.includes('udp265://')) {
            return endpoint.replace('udp265://', 'udp://')
          }
        }

        if (encode === VideoEncodeTypeEnum.H265) {
          if (endpoint.includes('udp://')) {
            return endpoint.replace('udp://', 'udp265://')
          }
        }
        return endpoint
      })
    },
    set_default_address_for_stream(index: number, stream_type: StreamType) {
      switch (stream_type) {
        case StreamType.UDP:
          if (!this.stream_endpoints[index].includes('udp://')) {
            // Vue.set() forces the update of a nested property
            Vue.set(this.stream_endpoints, index, `udp://${this.user_ip_address}:${5600 + 2 * index}`)
          }
          break
        case StreamType.UDP265:
          if (!this.stream_endpoints[index].includes('udp265://')) {
            // Vue.set() forces the update of a nested property
            Vue.set(this.stream_endpoints, index, `udp265://${this.user_ip_address}:${5600 + 2 * index}`)
          }
          break
        case StreamType.RTSP:
        case StreamType.RTSPU:
        case StreamType.RTSPT:
        case StreamType.RTSPH:
          {
            const rtsp_prefix = stream_type.toLowerCase()
            if (!this.stream_endpoints[index].includes(`${rtsp_prefix}://`)) {
              // Vue.set() forces the update of a nested property
              Vue.set(
                this.stream_endpoints,
                index,
                `${rtsp_prefix}://${this.vehicle_ip_address}:8554/video_${this.sanitized_stream_name}`,
              )
            }
          }
          break
        default:
          break
      }
    },
    set_default_configurations() {
      const is_fake = this.device.name.toLowerCase().startsWith('fake')

      if (this.selected_encode === undefined) {
        const default_encode = this.available_encodes.first()

        if (default_encode !== undefined) {
          this.selected_encode = default_encode.value
        }
      }

      if (this.selected_size === null) {
        const default_size = is_fake ? this.available_sizes.last() : this.available_sizes.first()

        if (default_size !== undefined) {
          this.selected_size = default_size.value
        }
      }

      if (this.selected_interval === undefined) {
        const default_interval = is_fake ? this.available_framerates.last() : this.available_framerates.first()

        if (default_interval !== undefined) {
          this.selected_interval = default_interval.value
        }
      }

      // Set default address if stream has no endpoints
      if (!this.device.name.toLocaleLowerCase().startsWith('redirect') && this.stream_endpoints[0].isEmpty()) {
        this.set_default_address_for_stream(0, StreamType.UDP)
      }
    },
  },
})
</script>
<style scoped>
.endpoint-protocol {
  width: 20%;
}

/* A fifth of a 600px dialog is readable, a fifth of a phone is not, and it
   starves the endpoint field beside it too */
@media (max-width: 600px) {
  .endpoint-row {
    flex-wrap: wrap;
  }

  .endpoint-protocol {
    width: 100%;
    margin-right: 0 !important;
  }
}
</style>
