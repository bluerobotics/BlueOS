<template>
  <v-card
    elevation="1"
    width="500"
    max-height="80vh"
  >
    <v-app-bar
      v-if="showTopBar"
      elevate-on-scroll
    >
      <v-toolbar-title>{{ t`Wifi` }}</v-toolbar-title>
      <v-spacer />
      <v-btn
        v-tooltip="t`Toggle hotspot`"
        icon
        :color="hotspot_status ? 'success' : 'gray'"
        hide-details="auto"
        :loading="hotspot_status_loading"
        :disabled="hotspot_supported === false"
        @click="handleToggleHotspot"
      >
        <v-icon>{{ hotspot_status ? 'mdi-access-point' : 'mdi-access-point-off' }}</v-icon>
      </v-btn>
      <v-btn
        v-if="hotspot_status"
        v-tooltip="t`Hotspot QR code`"
        icon
        color="primary"
        hide-details="auto"
        @click="toggleQrCodeDialog"
      >
        <v-icon>mdi-qrcode-scan</v-icon>
      </v-btn>
      <v-btn
        v-tooltip="t`Settings`"
        icon
        color="gray"
        hide-details="auto"
        @click="toggleSettingsMenu"
      >
        <v-icon>mdi-cog</v-icon>
      </v-btn>
    </v-app-bar>

    <v-alert
      v-if="rfkill_blocked"
      type="warning"
      dense
      text
      class="ma-2"
    >
      {{ rfkill_hard_blocked
        ? t`The wifi radio is blocked by hardware and cannot be unblocked from BlueOS.`
        : t`The wifi radio is blocked, so no network can be scanned or hosted.` }}
      <template
        v-if="!rfkill_hard_blocked"
        #append
      >
        <v-btn
          color="warning"
          small
          :loading="rfkill_unblocking"
          @click="unblockRfkill"
        >
          {{ t`Unblock` }}
        </v-btn>
      </template>
    </v-alert>

    <v-sheet v-if="!wifi_is_loading">
      <wifi-network-card
        v-if="current_network"
        connected
        :network="current_network"
        :ip-address="wifi_status.ip_address"
        @click="openDisconnectionDialog"
      />

      <v-sheet
        max-height="600"
        class="overflow-y-auto"
      >
        <div v-if="filtered_networks !== null">
          <v-text-field
            v-if="show_search"
            v-model="ssid_filter"
            append-icon="mdi-magnify"
            :label="t`Search`"
            single-line
            hide-details
            clearable
            class="ml-7 mr-7"
          />
          <div
            v-if="!filtered_networks.isEmpty()"
            @mouseenter="freezeNetworkOrder"
            @mouseleave="releaseNetworkOrder"
            @focusin="freezeNetworkOrder"
            @focusout="releaseNetworkOrder"
          >
            <wifi-network-card
              v-for="network in filtered_networks"
              :key="network.ssid"
              class="available-network"
              :network="network"
              @click="openConnectionDialog"
            />
          </div>
          <v-card-text
            v-else
            flat
            class="text-body-1 text-center"
          >
            <template v-if="wifi_status?.state === 'unavailable'">
              {{ t`No wifi adapter` }}
            </template>
            <template v-else>
              {{ t`No wifi networks available :(` }} <br>
              {{ t`Rescanning...` }}
            </template>
          </v-card-text>
        </div>
        <div v-else>
          <spinning-logo
            size="30%"
            :subtitle="t`Scanning for wifi networks...`"
          />
        </div>
      </v-sheet>
    </v-sheet>
    <v-sheet v-else>
      <spinning-logo
        size="30%"
        :subtitle="t`Waiting for wifi networks...`"
      />
    </v-sheet>

    <connection-dialog
      v-if="selected_network"
      v-model="show_connection_dialog"
      :network="selected_network"
      @forget="forgetNetwork"
    />

    <disconnection-dialog
      v-if="current_network"
      v-model="show_disconnection_dialog"
      :network="current_network"
      :status="wifi_status"
    />

    <wifi-settings-dialog v-model="show_settings_menu" />

    <v-dialog
      v-model="show_qr_code_dialog"
      width="300"
    >
      <v-card>
        <v-card-title class="text-h5">
          {{ t`Connect to the hotspot` }}
        </v-card-title>
        <v-card-text>
          <div class="d-flex align-center justify-center">
            <img
              :src="wifi_qr_code_img"
              width="200"
              height="200"
            >
          </div>
          <span>{{ t`Scan this QR code with your phone to connect to BlueOS's hotspot.` }}</span>
        </v-card-text>
      </v-card>
    </v-dialog>

    <WarningDialog
      v-model="show_hotspot_disconnect_warning"
      :message="
        // eslint-disable-next-line max-len
        t`This hotspot is currently being used to access BlueOS. Turning it off could prevent you from accessing your vehicle. Are you sure you want to turn it off?`
      "
      :confirm-label="t`Turn off hotspot`"
      @confirm="toggleHotspot"
    />
  </v-card>
</template>

<script lang="ts">
import { uniqBy } from 'lodash'
import { t } from 'ttag'
import Vue from 'vue'
import { generateWifiQRCode } from 'wifi-qr-code-generator'

import Notifier from '@/libs/notifier'
import beacon from '@/store/beacon'
import wifi from '@/store/wifi'
import { InterfaceType } from '@/types/beacon'
import { wifi_service } from '@/types/frontend_services'
import { Network, WifiStatus } from '@/types/wifi'
import back_axios from '@/utils/api'

import SpinningLogo from '../common/SpinningLogo.vue'
import WarningDialog from '../common/WarningDialog.vue'
import ConnectionDialog from './ConnectionDialog.vue'
import DisconnectionDialog from './DisconnectionDialog.vue'
import WifiNetworkCard from './WifiNetworkCard.vue'
import WifiSettingsDialog from './WifiSettingsDialog.vue'

const notifier = new Notifier(wifi_service)

export default Vue.extend({
  name: 'WifiManager',
  components: {
    WifiNetworkCard,
    SpinningLogo,
    WarningDialog,
    ConnectionDialog,
    DisconnectionDialog,
    WifiSettingsDialog,
  },
  props: {
    showTopBar: {
      type: Boolean,
      default: true,
    },
  },
  data() {
    return {
      selected_network: null as Network | null,
      show_connection_dialog: false,
      show_disconnection_dialog: false,
      show_hotspot_disconnect_warning: false,
      hotspot_status_loading: false,
      show_settings_menu: false,
      show_qr_code_dialog: false,
      wifi_qr_code_img: '',
      ssid_filter: undefined as string | undefined,
      frozen_networks: undefined as Network[] | undefined,
      rfkill_unblocking: false,
    }
  },
  computed: {
    wifi_is_loading(): boolean {
      return wifi.is_loading
    },
    wifi_status(): WifiStatus | null {
      return wifi.network_status
    },
    current_network(): Network | null {
      this.$emit('current-network', wifi.current_network)
      return wifi.current_network
    },
    live_networks(): Network[] {
      return uniqBy(wifi.connectable_networks, 'ssid')
        // Move known networks to the top
        .sort((a: Network, b: Network) => Number(b.saved) - Number(a.saved))
    },
    connectable_networks(): Network[] | undefined {
      const live = this.live_networks
      if (this.frozen_networks === undefined) {
        return live
      }
      const live_by_ssid = new Map(live.map((network) => [network.ssid, network]))
      const held = this.frozen_networks.map((network) => live_by_ssid.get(network.ssid) ?? network)
      const held_ssids = new Set(held.map((network) => network.ssid))
      const added = live.filter((network) => !held_ssids.has(network.ssid))
      return [...held, ...added]
    },
    filtered_networks(): Network[] | undefined {
      // eslint-disable-next-line eqeqeq
      if (this.ssid_filter == undefined || this.ssid_filter.trim() === '') {
        return this.connectable_networks ?? undefined
      }
      const filter = this.ssid_filter
      return this.connectable_networks?.filter(
        (network) => network.ssid.toLowerCase().includes(filter.toLowerCase()),
      )
    },
    hotspot_status(): boolean | null {
      return wifi.hotspot_status?.enabled ?? null
    },
    hotspot_supported(): boolean | null {
      return wifi.hotspot_status?.supported ?? null
    },
    connected_through_hotspot(): boolean {
      return beacon.available_domains.some(
        (domain) => domain.interface_type === InterfaceType.HOTSPOT
          && domain.ip === beacon.nginx_ip_address,
      )
    },
    rfkill_blocked(): boolean {
      return wifi.rfkill_status?.soft_blocked === true || wifi.rfkill_status?.hard_blocked === true
    },
    rfkill_hard_blocked(): boolean {
      return wifi.rfkill_status?.hard_blocked === true
    },
    show_search(): boolean {
      if (!this.connectable_networks) {
        return false
      }
      return this.connectable_networks.length > 12
    },
  },
  watch: {
    hotspot_status(): void {
      this.hotspot_status_loading = false
    },
  },
  mounted() {
    beacon.registerBeaconListener(this)
    // The block only changes on boot or on a user action, so there is no need to poll it
    this.fetchRfkillStatus()
  },
  methods: {
    freezeNetworkOrder(): void {
      this.frozen_networks ??= this.connectable_networks
    },
    releaseNetworkOrder(event: MouseEvent | FocusEvent): void {
      const list = event.currentTarget as HTMLElement
      const focus_target = event.type === 'focusout' ? event.relatedTarget : document.activeElement
      const focus_inside = focus_target instanceof Node && list.contains(focus_target)
      const pointer_inside = event.type === 'focusout' && list.matches(':hover')
      if (pointer_inside || focus_inside) {
        return
      }
      this.frozen_networks = undefined
    },
    forgetNetwork(network: Network): void {
      wifi.forgettNetwork(network)
    },
    openConnectionDialog(network: Network): void {
      this.selected_network = network
      this.show_connection_dialog = true
    },
    openDisconnectionDialog(): void {
      this.show_disconnection_dialog = true
    },
    toggleSettingsMenu(): void {
      this.show_settings_menu = true
    },
    async toggleQrCodeDialog(): Promise<void> {
      await this.updateQrCode()
      this.show_qr_code_dialog = true
    },
    async updateQrCode(): Promise<void> {
      if (wifi.hotspot_credentials === null) { return }
      const qrCodePromise = generateWifiQRCode({
        ssid: wifi.hotspot_credentials.ssid,
        password: wifi.hotspot_credentials.password,
        encryption: 'WPA',
        hiddenSSID: false,
        outputFormat: { type: 'image/png' },
      })
      const data = await qrCodePromise
      console.log(data)
      this.wifi_qr_code_img = data
    },
    handleToggleHotspot(): void {
      if (this.hotspot_status && this.connected_through_hotspot) {
        this.show_hotspot_disconnect_warning = true
        return
      }
      this.toggleHotspot()
    },
    async fetchRfkillStatus(): Promise<void> {
      await wifi.fetchRfkillStatus().catch((error) => {
        // Keeps the last known state: a failed request must not hide the warning of a blocked radio
        notifier.pushBackError('WIFI_RFKILL_FETCH_FAIL', error)
      })
    },
    async unblockRfkill(): Promise<void> {
      this.rfkill_unblocking = true
      await back_axios({
        method: 'post',
        url: `${wifi.API_URL}/rfkill/unblock`,
        timeout: 10000,
      })
        .then((response) => {
          wifi.setRfkillStatus(response.data)
          if (response.data.soft_blocked) {
            notifier.pushError('WIFI_RFKILL_UNBLOCK_FAIL', t`The wifi radio is still blocked.`, true)
            return
          }
          notifier.pushSuccess('WIFI_RFKILL_UNBLOCK_SUCCESS', t`Successfully unblocked the wifi radio.`)
        })
        .catch((error) => {
          notifier.pushBackError('WIFI_RFKILL_UNBLOCK_FAIL', error, true)
        })
        .finally(() => {
          this.rfkill_unblocking = false
        })
    },
    async toggleHotspot(): Promise<void> {
      this.hotspot_status_loading = true
      await back_axios({
        method: 'post',
        url: `${wifi.API_URL}/hotspot`,
        params: { enable: !this.hotspot_status },
        timeout: 20000,
      })
        .then(() => {
          notifier.pushSuccess('HOTSPOT_STATUS_TOGGLE_SUCCESS', t`Successfully toggled hotspot state.`)
        })
        .catch((error) => {
          notifier.pushBackError('HOTSPOT_STATUS_TOGGLE_FAIL', error, true)
          this.hotspot_status_loading = false
        })
        // Starting the hotspot is what fails on a blocked radio
        .finally(() => {
          this.fetchRfkillStatus()
        })
    },
  },
})
</script>
