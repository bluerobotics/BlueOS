<template>
  <v-sheet
    shaped
    class="pa-6 d-flex flex-column align-center"
  >
    <v-icon
      size="100"
    >
      {{ avatar }}
    </v-icon>
    <v-list dense>
      <v-list-item
        v-for="(item, i) in info"
        :key="i"
        selectable
      >
        <v-list-item-content>
          <v-list-item-title v-text="item.title" />
          <v-list-item-subtitle v-text="item.value" />
        </v-list-item-content>
      </v-list-item>
    </v-list>
  </v-sheet>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue from 'vue'

import commander from '@/store/commander'
import system_information, { FetchType } from '@/store/system-information'

export default Vue.extend({
  name: 'Processes',
  data() {
    return {
      timer_unix: 0,
      timer_model: 0,
    }
  },
  computed: {
    info(): Record<string, unknown>[] | undefined {
      const info = system_information.system?.info
      const unix_time_seconds = system_information.system?.unix_time_seconds
      if (!info || !unix_time_seconds) {
        return undefined
      }
      const os = commander.osRelease
      // eslint-disable-next-line no-nested-ternary
      const os_type = os?.name
        ? os.os_version
          ? `${os.name} ${os.os_version}`
          : os.name
        : `${info.system_name} ${info.os_version}`

      return [
        {
          title: t`OS Type`, value: os_type,
        },
        {
          title: t`Kernel`, value: `${info.kernel_version}`,
        },
        {
          title: t`Model`,
          value: `${system_information.model?.model ?? 'Unknown Model'} `
            + `- ${system_information.model?.arch ?? 'Unknown Architecture'} `
            + `(${system_information.model?.cpu_name ?? 'Unknown CPU'})`,
        },
        {
          title: t`Hostname`, value: `${info.host_name}`,
        },
        {
          title: t`Time`, value: new Date(unix_time_seconds * 1000).toTimeString(),
        },
      ]
    },
    avatar(): string | undefined {
      const system_name = commander.osRelease?.name
        ? commander.osRelease.name
        : system_information.system?.info.system_name
      const map = [
        { os: 'debian', icon: 'mdi-debian' },
        { os: 'raspbian', icon: 'mdi-debian' },
        { os: 'arch', icon: 'mdi-arch' },
        { os: 'ubuntu', icon: 'mdi-ubuntu' },
        { os: 'nixos', icon: 'mdi-nix' },
        { os: 'apple', icon: 'mdi-apple' },
        { os: 'windows', icon: 'mdi-microsoft-windows' },
        { os: '', icon: 'mdi-linux' },
      ]

      return system_name
        ? map.find((item) => system_name.toLowerCase().includes(item.os))?.icon
        : 'mdi-help-circle'
    },
  },
  mounted() {
    commander.fetchOsRelease()
    this.timer_unix = setInterval(() => {
      system_information.fetchSystemInformation(FetchType.SystemUnixTimeSecondsType)
    }, 1000)
    this.timer_model = setInterval(() => system_information.fetchSystemInformation(FetchType.ModelType), 1000)
  },
  beforeDestroy() {
    clearInterval(this.timer_unix)
    clearInterval(this.timer_model)
  },
})
</script>
