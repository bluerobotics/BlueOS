import {
  Action, getModule, Mutation, VuexModule,
} from 'vuex-module-decorators'

import store from '@/store'
import bag from '@/store/bag'
import {
  Network, NetworkCredentials, SavedNetwork, WifiStatus, HotspotStatus
} from '@/types/wifi'
import { DynamicModule as Module } from '@/utils/vuex'
import { sorted_networks } from '@/utils/wifi'

const SELECTED_INTERFACE_PATH = 'wifi/selected_interface'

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

  hotspot_interface: string | null = null

  interfaces: string[] = []

  interface_statuses: Record<string, WifiStatus> = {}

  // Cards hosting the hotspot on their own, which cannot be used as clients
  hosting_interfaces: string[] = []

  // null means the backend's default interface
  selected_interface: string | null = null

  is_loading: boolean = true

  @Mutation
  setWifiInterfaces(interfaces: string[]): void {
    this.interfaces = interfaces
  }

  @Mutation
  setHostingInterfaces(interfaces: string[]): void {
    this.hosting_interfaces = interfaces
  }

  @Mutation
  setInterfaceStatuses(statuses: Record<string, WifiStatus>): void {
    this.interface_statuses = statuses
  }

  @Mutation
  setSelectedInterface(selected_interface: string | null): void {
    if (selected_interface === this.selected_interface) {
      return
    }
    this.selected_interface = selected_interface
    this.network_status = null
    this.current_network = null
    this.available_networks = null
    this.is_loading = true
  }

  @Action
  async loadSelectedInterface(): Promise<void> {
    const data = await bag.getData(SELECTED_INTERFACE_PATH)
    // undefined means Bag could not be reached; leave the selection unset for this session
    if (data === undefined || data === null) {
      return
    }
    const name = data.interface
    this.setSelectedInterface(typeof name === 'string' && name !== '' ? name : null)
  }

  @Action
  async selectInterface(selected_interface: string | null): Promise<void> {
    await bag.setData(SELECTED_INTERFACE_PATH, { interface: selected_interface })
    this.setSelectedInterface(selected_interface)
  }

  @Mutation
  setHotspotInterface(hotspot_interface: string | null): void {
    this.hotspot_interface = hotspot_interface
  }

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
  setLoading(loading: boolean): void {
    this.is_loading = loading
  }

  get interface_params(): { interface?: string } {
    return this.selected_interface === null ? {} : { interface: this.selected_interface }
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
