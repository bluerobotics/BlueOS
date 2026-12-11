import Vue, { AsyncComponent, Component, defineAsyncComponent } from 'vue'
import VueRouter, { RouteConfig } from 'vue-router'

import ExtensionView from '../views/ExtensionView.vue'
import Main from '../views/MainView.vue'
import PageNotFound from '../views/PageNotFound.vue'
import { RouteName, routes } from './routes'

Vue.use(VueRouter)

// Every route in routes.ts needs a component here, TypeScript fails otherwise
const components: Record<RouteName, Component | AsyncComponent> = {
  Main,
  Autopilot: defineAsyncComponent(() => import('../views/Autopilot.vue')),
  'Vehicle Setup': defineAsyncComponent(() => import('../views/VehicleSetupView.vue')),
  Pings: defineAsyncComponent(() => import('../views/Pings.vue')),
  'Log Browser': defineAsyncComponent(() => import('../views/LogView.vue')),
  Endpoints: defineAsyncComponent(() => import('../views/EndpointView.vue')),
  'File Browser': defineAsyncComponent(() => import('../views/FileBrowserView.vue')),
  Disk: defineAsyncComponent(() => import('../views/Disk.vue')),
  Terminal: defineAsyncComponent(() => import('../views/TerminalView.vue')),
  'Version Chooser': defineAsyncComponent(() => import('../views/VersionChooser.vue')),
  'Video Manager': defineAsyncComponent(() => import('../views/VideoManagerView.vue')),
  Bridges: defineAsyncComponent(() => import('../views/BridgesView.vue')),
  'NMEA Injector': defineAsyncComponent(() => import('../views/NMEAInjectorView.vue')),
  'Available Services': defineAsyncComponent(() => import('../views/AvailableServicesView.vue')),
  'System Information': defineAsyncComponent(() => import('../views/SystemInformationView.vue')),
  'Mavlink Inspector': defineAsyncComponent(() => import('../views/MavlinkInspectorView.vue')),
  'Network Test': defineAsyncComponent(() => import('../views/NetworkTestView.vue')),
  'Bag editor': defineAsyncComponent(() => import('../views/BagEditorView.vue')),
  Extensions: ExtensionView,
  'Named Extensions (wildcard)': ExtensionView,
  'Named Extensions': ExtensionView,
  'Named Extensions (v2)': ExtensionView,
  'Extension Manager': defineAsyncComponent(() => import('../views/ExtensionManagerView.vue')),
  'Parameter Editor': defineAsyncComponent(() => import('../views/ParameterEditorView.vue')),
  Settings: defineAsyncComponent(() => import('../views/SettingsView.vue')),
  404: PageNotFound,
}

const router = new VueRouter({
  mode: 'history',
  base: import.meta.env.BASE_URL,
  routes: routes.map(({ path, name }): RouteConfig => ({ path, name, component: components[name] })),
})

export default router
