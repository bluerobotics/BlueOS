import {
  Action, getModule, Mutation, VuexModule,
} from 'vuex-module-decorators'

import store from '@/store'
import {
  Network, NetworkCredentials, RfkillStatus, SavedNetwork, WifiStatus, HotspotStatus
} from '@/types/wifi'
import back_axios from '@/utils/api'
import { DynamicModule as Module } from '@/utils/vuex'
import { sorted_networks } from '@/utils/wifi'

@Module({
  dynamic: true,
  store,
  name: 'wifi',
})

class WifiStore extends VuexModule {
  API_URL = '/wifi-manager/v1.0'

  current_network: Network | null = null

  available_networks: Network[] | null = null

  saved_networks: SavedNetwork[] | null = null

  network_status: WifiStatus | null = null

  hotspot_status: HotspotStatus | null = null

  smart_hotspot_status: boolean | null = null

  hotspot_credentials: NetworkCredentials | null = null

  rfkill_status: RfkillStatus | null = null

  is_loading: boolean = true

  @Mutation
  setCurrentNetwork(network: Network | null): void {
    this.current_network = network
  }

  @Mutation
  setAvailableNetworks(available_networks: Network[] | null): void {
    this.is_loading = false
    this.available_networks = available_networks
  }

  @Mutation
  forgettNetwork(network: Network): void {
    // remove network from saved_networks
    if (this.saved_networks !== null) {
      this.saved_networks = this.saved_networks.filter(
        (saved_network: SavedNetwork) => saved_network.ssid !== network.ssid,
      )
    }
    // find network in available_networks and set saved to false
    if (this.available_networks !== null) {
      const available_networks = this.available_networks.find(
        (available_network: Network) => available_network.ssid === network.ssid,
      )
      if (available_networks) {
        available_networks.saved = false
      }
    }
  }

  @Mutation
  setSavedNetworks(saved_networks: SavedNetwork[] | null): void {
    this.saved_networks = saved_networks
  }

  @Mutation
  setNetworkStatus(status: WifiStatus | null): void {
    this.network_status = status
  }

  @Mutation
  setHotspotStatus(status: HotspotStatus | null): void {
    this.hotspot_status = status
  }

  @Mutation
  setSmartHotspotStatus(status: boolean | null): void {
    this.smart_hotspot_status = status
  }

  @Mutation
  setHotspotCredentials(credentials: NetworkCredentials | null): void {
    this.hotspot_credentials = credentials
  }

  @Mutation
  setRfkillStatus(status: RfkillStatus | null): void {
    this.rfkill_status = status
  }

  @Action
  async fetchRfkillStatus(): Promise<RfkillStatus> {
    const response = await back_axios({ method: 'get', url: `${this.API_URL}/rfkill`, timeout: 10000 })
    this.setRfkillStatus(response.data)
    return response.data
  }

  @Mutation
  setLoading(loading: boolean): void {
    this.is_loading = loading
  }

  get connectable_networks(): Network[] | null {
    if (this.available_networks === null) {
      return null
    }
    return sorted_networks(this.available_networks
      .filter((network: Network) => network.ssid !== this.current_network?.ssid))
  }
}

export { WifiStore }

const wifi: WifiStore = getModule(WifiStore)
export default wifi
