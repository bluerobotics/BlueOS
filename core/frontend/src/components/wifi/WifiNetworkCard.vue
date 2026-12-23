<template>
  <v-sheet
    class="network-card d-flex align-center"
    :color="connected ? 'primary' : ''"
  >
    <v-row
      tag="button"
      type="button"
      class="network-card-button d-flex align-center pa-0 ma-0 text-left"
      @click="emitClick"
    >
      <v-col tag="span" :cols="1" />

      <v-col
        tag="span"
        :cols="7"
        class="d-flex flex-column justify-center"
      >
        <span>{{ network_name }}</span>
        <span
          v-if="ipAddress !== ''"
          class="text-subtitle-2"
        >
          {{ ipAddress }}
        </span>
      </v-col>

      <v-col tag="span" :cols="1">
        <v-icon class="d-flex flex-justify-center">
          {{ network_saved_icon }}
        </v-icon>
      </v-col>

      <v-col tag="span" :cols="1">
        <v-icon class="d-flex flex-justify-center">
          {{ network_protection_icon }}
        </v-icon>
      </v-col>

      <v-col tag="span" :cols="1">
        <v-icon class="d-flex flex-justify-center">
          {{ signal_strength_icon }}
        </v-icon>
      </v-col>

      <v-col tag="span" :cols="1" />
    </v-row>
    <v-btn
      v-if="ipAddress"
      v-tooltip="t`Copy IP address`"
      absolute
      right
      icon
      small
      @click="copyIpAddress"
    >
      <v-icon>
        mdi-content-copy
      </v-icon>
    </v-btn>
  </v-sheet>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import { copyToClipboard } from '@/cosmos'
import { Network } from '@/types/wifi'
import { wifi_strenght_icon } from '@/utils/wifi'

export default Vue.extend({
  name: 'WifiNetworkCard',
  props: {
    connected: {
      type: Boolean,
      default: false,
      required: false,
    },
    network: {
      type: Object as PropType<Network>,
      required: true,
    },
    ipAddress: {
      type: String,
      default: '',
      required: false,
    },
  },
  computed: {
    network_saved_icon(): string {
      return this.network.saved ? 'mdi-content-save' : ''
    },
    network_name(): string {
      if (this.network.ssid === null || this.network.ssid === '') {
        return '[HIDDEN SSID]'
      }
      return this.network.ssid
    },
    network_protection_icon(): string {
      return this.network.locked ? 'mdi-lock' : 'mdi-lock-open-outline'
    },
    signal_strength_icon(): string {
      return wifi_strenght_icon(this.network.signal)
    },
  },
  methods: {
    async copyIpAddress(): Promise<void> {
      await copyToClipboard(this.ipAddress)
    },
    emitClick(): void {
      this.$emit('click', this.network)
    },
  },
})
</script>

<style>
  .network-card {
    position: relative;
  }

  .network-card-button {
    width: 100%;
  }

  .network-card-button:focus-visible {
    outline: 2px solid currentcolor;
    outline-offset: -2px;
  }

  .network-card:hover {
    cursor: pointer;
    background-color: #2174aa;
  }
</style>
