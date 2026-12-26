<template>
  <v-menu
    :close-on-content-click="false"
    offset-y
    left
  >
    <template #activator="{ on, attrs }">
      <v-btn
        v-tooltip="summary"
        icon
        small
        :aria-label="summary"
        v-bind="attrs"
        v-on="on"
      >
        <v-badge
          :value="!!status.control"
          color="success"
          dot
          overlap
        >
          <v-icon>{{ status.heartbeat ? 'mdi-controller' : 'mdi-controller-off' }}</v-icon>
        </v-badge>
      </v-btn>
    </template>

    <v-card>
      <v-list dense>
        <v-list-item>
          <v-list-item-content>
            <v-list-item-title>{{ heartbeat_status }}</v-list-item-title>
            <v-list-item-subtitle v-if="status.heartbeat">
              {{ source(status.heartbeat) }}
            </v-list-item-subtitle>
          </v-list-item-content>
        </v-list-item>
        <v-list-item>
          <v-list-item-content>
            <v-list-item-title>{{ control_status }}</v-list-item-title>
            <v-list-item-subtitle v-if="status.control">
              {{ source(status.control) }}
            </v-list-item-subtitle>
          </v-list-item-content>
        </v-list-item>
      </v-list>
    </v-card>
  </v-menu>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { markRaw } from 'vue'

import mavlink2rest from '@/libs/MAVLink2Rest'
import type Listener from '@/libs/MAVLink2Rest/Listener'
import type { Header } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest'
import { MAVLinkType } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'
import { OneMoreTime } from '@/one-more-time'
import autopilot_data from '@/store/autopilot'
import GroundStationActivity from '@/utils/ground_station'

export default Vue.extend({
  name: 'GroundStationTrayMenu',
  data() {
    return {
      activity: markRaw(new GroundStationActivity()),
      now: performance.now(),
      clock: new OneMoreTime({ delay: 250 }),
      listeners: [] as Listener[],
    }
  },
  computed: {
    status(): ReturnType<GroundStationActivity['status']> {
      return this.activity.status(autopilot_data.system_id, this.now)
    },
    heartbeat_status(): string {
      return this.status.heartbeat ? t`Ground station heartbeat detected` : t`No ground station heartbeat`
    },
    control_status(): string {
      return this.status.control ? t`Receiving manual control` : t`No manual control for this vehicle`
    },
    summary(): string {
      return `${this.heartbeat_status} · ${this.control_status}`
    },
  },
  mounted() {
    // Limit updates to four per second even when the joystick sends packets faster
    this.clock.setAction(() => {
      this.now = performance.now()
    })
    for (const type of [MAVLinkType.HEARTBEAT, MAVLinkType.MANUAL_CONTROL]) {
      const listener = mavlink2rest.startListening(type).setCallback((packet) => {
        this.activity.receive(packet, autopilot_data.system_id, performance.now())
      }).setFrequency(0)
      this.listeners.push(markRaw(listener))
    }
  },
  beforeDestroy() {
    this.clock.stop()
    this.listeners.forEach((listener) => listener.discard())
  },
  methods: {
    source({ system_id, component_id }: Header): string {
      return t`System ${system_id}, component ${component_id}`
    },
  },
})
</script>
