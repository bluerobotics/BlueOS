<template>
  <v-card
    data-testid="system-network-card"
    class="ma-3"
    min-width="340"
  >
    <v-list-item two-line>
      <v-list-item-content>
        <v-list-item-title class="text-h6">
          {{ network.name }} {{ network.is_loopback ? '(loopback)' : '' }}
        </v-list-item-title>
        <v-list-item-subtitle v-if="network.description">
          {{ t`Description: ${network.description}` }}
        </v-list-item-subtitle>
      </v-list-item-content>
    </v-list-item>

    <v-card-text class="pa-0">
      <v-col
        align="h-center"
        class="pa-0"
      >
        <v-col
          v-for="(ip, i) in network.ips"
          :key="i"
          class="pa-0 text-h6 text-center"
          :style="ip.includes(':') && !show_ipv6 ? 'cursor: pointer; filter:blur(0.5em)' : ''"
          @click="show_ipv6 = true"
        >
          {{ ip }}
        </v-col>
      </v-col>
    </v-card-text>

    <v-list-item>
      <v-list-item-icon>
        <v-icon>
          mdi-network
        </v-icon>
      </v-list-item-icon>
      <v-list-item-subtitle>
        {{ network.is_up ? c('network-interface').t`Enabled` : c('network-interface').t`Disabled` }}
      </v-list-item-subtitle>
    </v-list-item>

    <v-list-item>
      <v-list-item-icon>
        <v-icon>
          mdi-badge-account-horizontal
        </v-icon>
      </v-list-item-icon>
      <v-list-item-subtitle>{{ t`MAC:` }}</v-list-item-subtitle>
      <v-list-item-subtitle
        class="text-right"
        :style="show_mac ? '' : 'cursor: pointer; filter:blur(0.5em)'"
        @click="show_mac = true"
      >
        {{ network.mac }}
      </v-list-item-subtitle>
    </v-list-item>

    <v-list-item>
      <v-list-item-icon>
        <v-icon>
          mdi-package-down
        </v-icon>
      </v-list-item-icon>
      <v-list-item-subtitle>{{ t`Packets received:` }}</v-list-item-subtitle>
      <v-list-item-subtitle class="text-right">
        {{ t`${network.packets_received} / ${network.total_packets_received} total` }}
      </v-list-item-subtitle>
    </v-list-item>

    <v-list-item>
      <v-list-item-icon>
        <v-icon>
          mdi-package-up
        </v-icon>
      </v-list-item-icon>
      <v-list-item-subtitle>{{ t`Packets transmitted:` }}</v-list-item-subtitle>
      <v-list-item-subtitle class="text-right">
        {{ t`${network.packets_transmitted} / ${network.total_packets_transmitted} total` }}
      </v-list-item-subtitle>
    </v-list-item>

    <v-list-item>
      <v-list-item-icon>
        <v-icon>
          mdi-cloud-download
        </v-icon>
      </v-list-item-icon>
      <v-list-item-subtitle>{{ t`Bytes received:` }}</v-list-item-subtitle>
      <v-list-item-subtitle class="text-right">
        {{ t`${formatSize(network.received_B)} / ${formatSize(network.total_received_B)} total` }}
      </v-list-item-subtitle>
    </v-list-item>

    <v-list-item>
      <v-list-item-icon>
        <v-icon>
          mdi-cloud-upload
        </v-icon>
      </v-list-item-icon>
      <v-list-item-subtitle>{{ t`Bytes transmitted:` }}</v-list-item-subtitle>
      <v-list-item-subtitle class="text-right">
        {{ t`${formatSize(network.transmitted_B)} / ${formatSize(network.total_transmitted_B)} total` }}
      </v-list-item-subtitle>
    </v-list-item>
  </v-card>
</template>

<script lang="ts">
import { PropType } from 'vue'

import { Network } from '@/types/system-information/system'
import { prettifySize } from '@/utils/helper_functions'

export default {
  name: 'NetworkCard',
  props: {
    network: {
      type: Object as PropType<Network>,
      required: true,
    },
  },
  data() {
    return {
      show_mac: false,
      show_ipv6: false,
    }
  },
  methods: {
    formatSize(bytes: number): string {
      return prettifySize(bytes / 1024)
    },
  },
}
</script>

<style scoped>
/* Vuetify gives every subtitle flex: 1 1 100%, so a label and its value split the row in half and
   both get ellipsised. Size them to their text and let the value wrap to its own line instead. */
.v-list-item {
  flex-wrap: wrap;
  column-gap: 8px;
}

.v-list-item__subtitle {
  flex: 0 1 auto;
}

.v-list-item__subtitle.text-right {
  margin-left: auto;
}
</style>
