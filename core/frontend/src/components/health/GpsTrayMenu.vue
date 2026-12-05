<template>
  <v-menu
    :close-on-content-click="false"
    nudge-left="275"
    nudge-bottom="25"
  >
    <template
      #activator="{ on, attrs }"
    >
      <v-card
        elevation="0"
        color="transparent"
        v-bind="attrs"
        v-on="on"
      >
        <v-badge
          v-if="gps_connected"
          v-tooltip="tooltip"
          :content="satellites_number"
          :value="satellites_number"
          :color="number_color"
          :dot="!mouse_hover"
          v-bind="attrs"
          class="mr-2"
          overlap
          v-on="on"
        >
          <v-icon
            :color="icon_color"
            @mouseover="mouse_hover = true"
            @mouseleave="mouse_hover = false"
          >
            mdi-satellite-variant
          </v-icon>
        </v-badge>
      </v-card>
    </template>
    <v-card
      elevation="1"
      width="275"
    >
      <v-container>
        <v-alert
          v-if="position_missing"
          type="warning"
          dense
          text
        >
          <div>{{ t`Autopilot has no valid position estimate` }}</div>
          <div>{{ t`Check the EKF position source, origin and position stream rate` }}</div>
        </v-alert>
        <div>
          <table
            v-for="(item, index) in values"
            :key="`${item.name}-${index}`"
            style="width: 100%"
          >
            <tr v-tooltip="item.tooltip">
              <td>
                <v-icon
                  size="large"
                  v-text="item.icon"
                />
                {{ item.name }}:
              </td>
              <td class="value">
                {{ item.value }}
                <v-btn
                  v-if="item?.link"
                  width="18"
                  class="mr-0 pr-0 ml-1"
                  icon
                  :href="item.link"
                  target="_blank"
                >
                  <v-icon size="x-large" color="primary">
                    {{ item.link_icon }}
                  </v-icon>
                </v-btn>
              </td>
            </tr>
          </table>
        </div>
      </v-container>
    </v-card>
  </v-menu>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { markRaw } from 'vue'

import mavlink2rest from '@/libs/MAVLink2Rest'
import Listener from '@/libs/MAVLink2Rest/Listener'
import { GpsFixType } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import {
  GlobalPositionInt,
  Gps2Raw,
  GpsRawInt,
} from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-message'
import { OneMoreTime } from '@/one-more-time'
import autopilot_data from '@/store/autopilot'
import type { EkfStatus } from '@/utils/gps_position'
import { ekf_position_missing, fresh_ekf_status } from '@/utils/gps_position'

const POSITION_GRACE_PERIOD_MS = 5000
// Resolution of the reactive clock and of the shared fix timestamps
const CLOCK_RESOLUTION_MS = 1000

interface GpsFix {
  instance: number
  first_seen: Date
  last_seen: Date
}

// GLOBAL_POSITION_INT is vehicle wide, GPS instances share their fix to warn only once
const shared = Vue.observable({
  fixes: {} as Record<number, GpsFix>,
})

function update_shared_fix(instance: number, has_fix: boolean, date: Date, max_age_ms: number): void {
  const fix = shared.fixes[instance]
  const age = fix ? date.getTime() - fix.last_seen.getTime() : Infinity
  if (!has_fix) {
    Vue.delete(shared.fixes, instance)
  } else if (age > max_age_ms) {
    Vue.set(shared.fixes, instance, { instance, first_seen: date, last_seen: date })
  } else if (age >= CLOCK_RESOLUTION_MS) {
    // Avoids re-rendering both trays on every frame, in place is fine since Vue.set made the fix reactive
    fix.last_seen = date
  }
}

function fixes_seen_within(now: Date, max_age_ms: number): GpsFix[] {
  return Object.values(shared.fixes).filter((fix) => now.getTime() - fix.last_seen.getTime() <= max_age_ms)
}

export default Vue.extend({
  name: 'GpsTrayMenu',
  props: {
    instance: {
      type: Number,
      required: true,
    },
  },
  data() {
    return {
      mouse_hover: false,
      time_limit_message: 20000,
      mount_date: new Date(),
      now: new Date(),
      clock_task: new OneMoreTime({ delay: CLOCK_RESOLUTION_MS, disposeWith: this }),
      last_message_date: undefined as undefined | Date,
      last_position_date: undefined as undefined | Date,
      gps_detected: false,
      global_position_int: undefined as undefined | GlobalPositionInt,
      ekf_status_report: undefined as undefined | EkfStatus,
      ekf_status_date: undefined as undefined | Date,
      gps_raw_int: undefined as undefined | GpsRawInt,
      listeners: [] as Listener[],
    }
  },
  computed: {
    values():
      Array<
        {
          name: string,
          value: string,
          tooltip?: string,
          icon: string,
          link?: string,
          link_icon?: string
        }> {
      if (!this.gps_raw_int) {
        return []
      }
      const values = [
        {
          name: 'Position',
          value: `${this.latitude.toFixed(2)}º / ${this.longitude.toFixed(2)}º`,
          tooltip: t`Position coordinates`,
          icon: 'mdi-map-marker',
          link: this.map_link,
          link_icon: 'mdi-map-search',
        },
        {
          name: 'Altitude',
          value: `${(this.gps_raw_int.alt / 1000).toFixed(2)} m`,
          tooltip: t`Altitude estimate`,
          icon: 'mdi-arrow-collapse-up',
        },
        {
          name: 'Satellites',
          value: `${this.satellites_number}`,
          tooltip: t`Satellites in view`,
          icon: 'mdi-satellite-variant',
        },
        {
          name: 'Fix',
          value: `${this.connection_description}`,
          tooltip: t`Connection type and status`,
          icon: 'mdi-crosshairs-gps',
        },
        {
          name: 'HDOP',
          value: `${(this.gps_raw_int.eph / 100).toFixed(2)}`,
          tooltip: t`Horizontal position uncertainty`,
          icon: 'mdi-arrow-left-right',
        },
        {
          name: 'VDOP',
          value: `${(this.gps_raw_int.epv / 100).toFixed(2)}`,
          tooltip: t`Vertical position uncertainty`,
          icon: 'mdi-arrow-up-down',
        },
        {
          name: 'PDOP',
          value: `${(((this.gps_raw_int.epv / 100) ** 2 + (this.gps_raw_int.eph / 100) ** 2) ** 0.5).toFixed(2)}`,
          tooltip: t`Combined 3D position uncertainty`,
          icon: 'mdi-map-marker-radius',
        },
      ]

      if (this.gps_raw_int?.h_acc) {
        values.push(
          {
            name: 'HACC',
            value: `${(this.gps_raw_int.h_acc / 1000).toFixed(2)} m`,
            tooltip: t`Horizontal Accuracy`,
            icon: 'mdi-arrow-expand-horizontal',
          },
          {
            name: 'VACC',
            value: `${(this.gps_raw_int.v_acc / 1000).toFixed(2)} m`,
            tooltip: t`Vertical Accuracy`,
            icon: 'mdi-arrow-expand-vertical',
          },
        )
      }
      if (this.gps_raw_int?.yaw !== 0) {
        values.push(
          {
            name: 'Yaw',
            value: `${(this.gps_raw_int.yaw / 100).toFixed(2)}º`,
            tooltip: t`Yaw`,
            icon: 'mdi-compass',
          },
        )
      }

      return values
    },
    gps_connected(): boolean {
      if (this.last_message_date === undefined) {
        return false
      }

      if (this.last_message_date.getTime() + this.time_limit_message < this.now.getTime()) {
        return false
      }

      return this.gps_detected
    },
    connection_description(): string {
      switch (this.gps_raw_int?.fix_type?.type) {
        case GpsFixType.GPS_FIX_TYPE_NO_GPS:
          return 'No GPS connection'
        case GpsFixType.GPS_FIX_TYPE_NO_FIX:
          return 'GPS connected, but no position fix'
        case GpsFixType.GPS_FIX_TYPE_2D_FIX:
          return '2D GPS fix'
        case GpsFixType.GPS_FIX_TYPE_3D_FIX:
          return '3D GPS fix'
        case GpsFixType.GPS_FIX_TYPE_DGPS:
          return 'DGPS/SBAS aided 3D position'
        case GpsFixType.GPS_FIX_TYPE_RTK_FLOAT:
          return 'RTK float, 3D position'
        case GpsFixType.GPS_FIX_TYPE_RTK_FIXED:
          return 'RTK fixed, 3D position'
        case GpsFixType.GPS_FIX_TYPE_STATIC:
          return 'Static fixed, 3D position'
        case GpsFixType.GPS_FIX_TYPE_PPP:
          return 'PPP, 3D position'
        default:
          return 'Unknown'
      }
    },
    number_color(): string {
      if (this.has_fix) {
        return this.position_missing ? 'warning' : 'success'
      }
      switch (this.gps_raw_int?.fix_type?.type) {
        case GpsFixType.GPS_FIX_TYPE_NO_FIX:
          return 'warning'
        case GpsFixType.GPS_FIX_TYPE_2D_FIX:
          return 'warning'
        default:
          return 'error'
      }
    },
    has_fix(): boolean {
      switch (this.gps_raw_int?.fix_type?.type) {
        case GpsFixType.GPS_FIX_TYPE_3D_FIX:
        case GpsFixType.GPS_FIX_TYPE_DGPS:
        case GpsFixType.GPS_FIX_TYPE_RTK_FLOAT:
        case GpsFixType.GPS_FIX_TYPE_RTK_FIXED:
        case GpsFixType.GPS_FIX_TYPE_STATIC:
        case GpsFixType.GPS_FIX_TYPE_PPP:
          return true
        default:
          return false
      }
    },
    position_missing(): boolean {
      // Cockpit draws the vehicle from GLOBAL_POSITION_INT, the EKF estimate, not from the raw GPS
      if (!this.has_fix) {
        return false
      }
      const { now } = this
      const fixes = fixes_seen_within(now, this.time_limit_message)
      // Lowest instance number with a recent fix owns the warning, integer keys iterate in ascending order
      if (fixes[0]?.instance !== this.instance) {
        return false
      }
      // EKF needs some time after the fix to converge and set its origin
      const first_fix = Math.min(...fixes.map((fix) => fix.first_seen.getTime()))
      if (now.getTime() - first_fix < POSITION_GRACE_PERIOD_MS) {
        return false
      }
      // Before the first GLOBAL_POSITION_INT, a slow stream gets the same time as an established one
      const last_position_date = this.last_position_date ?? this.mount_date
      if (now.getTime() - last_position_date.getTime() > this.time_limit_message) {
        return true
      }
      const ekf_status = fresh_ekf_status(this.ekf_status_report, this.ekf_status_date, now, this.time_limit_message)
      return ekf_position_missing(this.global_position_int, ekf_status)
    },
    tooltip(): string {
      const { connection_description: description, satellites_number: satellites } = this
      if (!this.position_missing) {
        return t`${description} (Number of satellites: ${satellites})`
      }
      return t`${description} (Number of satellites: ${satellites}). Autopilot has no valid position estimate`
    },
    icon_color(): string {
      return this.position_missing ? 'warning' : 'white'
    },
    satellites_number(): number {
      return this.gps_raw_int?.satellites_visible || 0
    },
    latitude(): number {
      return (this.gps_raw_int?.lat ?? 0) / 1E7
    },
    longitude(): number {
      return (this.gps_raw_int?.lon ?? 0) / 1E7
    },
    map_link(): string {
      const zoom = 16
      const marker = `lat=${this.latitude}&lon=${this.longitude}`
      const map = `${zoom}/${this.latitude}/${this.longitude}&layers=N`
      return `https://www.openstreetmap.org/note/new?${marker}#map=${map}`
    },
  },
  mounted() {
    // Message timeouts need a reactive clock to expire when telemetry stops
    this.clock_task.setAction(() => {
      this.now = new Date()
    })
    // markRaw: Listener → Endpoint.latestData must not be deep-observed per GPS frame.
    this.listeners.push(
      markRaw(mavlink2rest.startListening('GLOBAL_POSITION_INT').setCallback((message) => {
        if (message?.header.system_id !== autopilot_data.system_id || message?.header.component_id !== 1) {
          return
        }

        this.last_message_date = new Date()
        this.last_position_date = this.last_message_date
        this.global_position_int = message?.message as GlobalPositionInt
      }).setFrequency(0)),
    )

    this.listeners.push(
      markRaw(mavlink2rest.startListening('EKF_STATUS_REPORT').setCallback((message) => {
        if (message?.header.system_id !== autopilot_data.system_id || message?.header.component_id !== 1) {
          return
        }

        this.ekf_status_report = message?.message as EkfStatus
        this.ekf_status_date = new Date()
      }).setFrequency(0)),
    )

    const message_name = this.instance === 1 ? 'GPS_RAW_INT' : 'GPS2_RAW'
    this.listeners.push(
      markRaw(mavlink2rest.startListening(message_name).setCallback((message) => {
        if (message?.header.system_id !== autopilot_data.system_id || message?.header.component_id !== 1) {
          return
        }

        this.last_message_date = new Date()
        this.gps_raw_int = message?.message as GpsRawInt | Gps2Raw
        this.gps_detected = this.gps_raw_int?.fix_type?.type !== GpsFixType.GPS_FIX_TYPE_NO_GPS
        update_shared_fix(this.instance, this.has_fix, this.last_message_date, this.time_limit_message)
      }).setFrequency(0)),
    )
  },
  beforeDestroy() {
    this.listeners.forEach((listener) => listener.discard())
  },
})
</script>

<style scoped>
div.number-marker {
  position: relative;
  top: -10px;
  right: -20px;
  width: 15px;
  height: 15px;
  opacity: 0.7;
}

div.number-marker.v-icon {
  font-size: 10px;
}

.value {
  text-align: right;
}
</style>
