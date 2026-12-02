import {
  Action, getModule, Module, Mutation, VuexModule,
} from 'vuex-module-decorators'

import Notifier from '@/libs/notifier'
import store from '@/store'
import { EthernetInterface } from '@/types/ethernet'
import { ethernet_service } from '@/types/frontend_services'
import { PrimaryInterfaces } from '@/types/primary-interfaces'
import back_axios from '@/utils/api'

const notifier = new Notifier(ethernet_service)

@Module({
  dynamic: true,
  store,
  name: 'ethernet',
})

class EthernetStore extends VuexModule {
  API_URL = '/cable-guy/v1.0'

  available_interfaces: EthernetInterface[] = []

  primary_interfaces: PrimaryInterfaces = { ethernet: null, wifi: null }

  updating_interfaces = true

  @Mutation
  setUpdatingInterfaces(updating: boolean): void {
    this.updating_interfaces = updating
  }

  @Mutation
  setPrimaryInterfaces(primary_interfaces: PrimaryInterfaces): void {
    this.primary_interfaces = primary_interfaces
  }

  @Mutation
  setInterfaces(ethernet_interfaces: EthernetInterface[]): void {
    this.available_interfaces = ethernet_interfaces
    this.updating_interfaces = false
  }

  @Action
  async refreshPrimaryInterfaces(): Promise<void> {
    await back_axios({
      method: 'get',
      url: `${this.API_URL}/primary_interfaces`,
      timeout: 10000,
    })
      .then((response) => {
        this.context.commit('setPrimaryInterfaces', response.data)
      })
      .catch((error) => {
        notifier.pushBackError('PRIMARY_INTERFACES_FETCH_FAIL', error)
      })
  }
}

export { EthernetStore }

const ethernet: EthernetStore = getModule(EthernetStore)
export default ethernet
