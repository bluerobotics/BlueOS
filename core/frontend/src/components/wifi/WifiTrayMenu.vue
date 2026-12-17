<template>
  <div>
    <wifi-updater v-if="!wifi_service_disabled" />
    <v-menu
      v-model="menu_open"
      :close-on-content-click="false"
      nudge-left="500"
      nudge-bottom="25"
    >
      <template
        #activator="{ on, attrs }"
      >
        <v-card
          id="wifi-tray-menu-button"
          tag="button"
          type="button"
          class="px-1"
          elevation="0"
          color="transparent"
          v-bind="attrs"
          v-on="on"
          @keydown.tab.exact.native="focusMenu"
        >
          <v-icon
            v-tooltip="{
              content: wifi_service_disabled ? t`Wifi is disabled` : t`Wifi networks and hotspot`,
              bottom: true,
              offset: 5,
            }"
            color="white"
          >
            {{ wifi_icon }}
          </v-icon>
        </v-card>
      </template>
      <wifi-manager
        v-if="!wifi_service_disabled"
        ref="manager"
      />
      <v-card
        v-else
        elevation="1"
        width="500"
      >
        <v-card-title class="text-subtitle-1 pa-4">
          {{ t`Wifi is disabled via environment variable.` }} <br>
          <!-- eslint-disable-next-line vue/no-v-html, max-len -->
          <span v-html="t`Re-enable it by removing &quot;wifi&quot; from <code>BLUEOS_DISABLE_SERVICES</code> in <code>/root/.config/bootstrap/startup.json</code>`" />
        </v-card-title>
      </v-card>
    </v-menu>
  </div>
</template>

<script lang="ts">
import Vue from 'vue'

import commander from '@/store/commander'
import wifi from '@/store/wifi'
import { wifi_strenght_icon } from '@/utils/wifi'

import WifiManager from './WifiManager.vue'
import WifiUpdater from './WifiUpdater.vue'

export default Vue.extend({
  name: 'WifiTrayMenu',
  components: {
    WifiManager,
    WifiUpdater,
  },
  data() {
    return {
      menu_open: false,
      disabled_services: undefined as string[] | undefined,
    }
  },
  computed: {
    wifi_service_disabled(): boolean {
      return this.disabled_services?.includes('wifi') ?? false
    },
    wifi_icon(): string {
      if (this.wifi_service_disabled) {
        return 'mdi-wifi-cancel'
      }
      if (wifi.connectable_networks === null) {
        return 'mdi-wifi-sync'
      }
      if (wifi.current_network === null) {
        return 'mdi-wifi-off'
      }
      return wifi_strenght_icon(wifi.current_network.signal)
    },
  },
  mounted() {
    commander.getEnvironmentVariables().then((environment_variables) => {
      this.disabled_services = ((environment_variables?.BLUEOS_DISABLE_SERVICES as string) ?? '').split(',') as string[]
    })
  },
  methods: {
    focusMenu(event: KeyboardEvent): void {
      if (!this.menu_open) {
        return
      }
      // Vuetify renders the open menu outside the tray's tab order.
      const manager = this.$refs.manager as Vue | undefined
      const first_button = manager?.$el.querySelector<HTMLButtonElement>('button:not([disabled])')
      if (first_button) {
        event.preventDefault()
        first_button.focus()
      }
    },
  },
})
</script>

<style>
</style>
