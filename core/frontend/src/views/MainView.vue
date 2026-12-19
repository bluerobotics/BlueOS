<template>
  <v-container>
    <v-row
      class="mb-6 mt-6"
      justify="center"
      no-gutters
    >
      <v-alert
        v-if="!has_internet"
        border="top"
        colored-border
        type="info"
        elevation="2"
        dismissible
      >
        <h3>{{ t`Welcome to BlueOS!` }}</h3>
        <!-- eslint-disable-next-line vue/no-v-html, max-len -->
        <span v-html="t`Before you start, we highly recommend <a href='https://blueos.cloud/docs/stable/usage/getting-started/#connect-internet' target='_blank'>connecting to the internet</a> and performing a <a href='https://blueos.cloud/docs/stable/usage/getting-started/#select-version' target='_blank'>system update to the latest available BlueOS version</a>.`" />
      </v-alert>
      <component :is="health_test" />
    </v-row>
    <div class="grid-holder">
      <div class="app-grid">
        <div
          v-for="({
            icon, title, text, route, component: Component, props, style,
          }, i) in apps"
          :key="i"
          class="app-grid-item"
          :style="{
            'grid-column': `span ${Math.max(1, Math.ceil((apps[i].size?.w || 1) * 12))}`,
            'grid-row': `span ${Math.max(1, Math.ceil((apps[i].size?.h || 1) * 4))}`,
          }"
        >
          <v-card
            class="px-3 rounded-xl app-card d-flex flex-column"
            :href="route"
          >
            <div class="card-header">
              <v-theme-provider dark>
                <v-row
                  class="py-3 px-3 d-flex justify-space-between flex-nowrap"
                >
                  <v-card-title
                    class="text-subtitle-2 font-weight-bold"
                    style="word-break: break-word;"
                    v-text="title"
                  />
                  <v-avatar
                    class="mt-2"
                    color="primary"
                    size="30"
                  >
                    <v-icon
                      v-text="icon"
                    />
                  </v-avatar>
                </v-row>
              </v-theme-provider>
              <v-card-text
                class="subtitle-1 text-justify-start text-clamp pt-0 pb-0"
                v-text="text"
              />
            </div>
            <div class="flex-grow-1 component-container">
              <component
                :is="Component"
                v-bind="props || {}"
                :style="style || {}"
              />
            </div>
          </v-card>
        </div>
      </div>
    </div>
  </v-container>
</template>

<script lang="ts">
import { t } from 'ttag'
import Vue, { defineAsyncComponent } from 'vue'

import SelfHealthTestDocker from '@/components/health/SelfHealthTest.vue'
import GenericViewer from '@/components/vehiclesetup/viewers/GenericViewer.vue'
import VideoThumbnail from '@/components/video-manager/VideoThumbnail.vue'
import { OneMoreTime } from '@/one-more-time'
import ethernet from '@/store/ethernet'
import helper from '@/store/helper'
import mavlink from '@/store/mavlink'
import video from '@/store/video'
import { InternetConnectionState } from '@/types/helper'
import { StreamStatus } from '@/types/video'
import mavlink_store_get from '@/utils/mavlink'
import { useGenerations } from '@/utils/updates_backend'
import CPUUsage from '@/widgets/CpuPie.vue'
import Networking from '@/widgets/Networking.vue'

interface Orientation {
  roll: number
  pitch: number
  yaw: number
}

interface AppItem {
  icon?: string
  title?: string
  text?: string
  route?: string
  component: typeof Vue
  size?: {
    w: number
    h: number
  }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  props?: Record<string, any>
  style?: Record<string, string>
}

// On request, so the generation-based health test is a chunk a vehicle without
// a NixOS host never fetches. A static import would ship it everywhere.
const SelfHealthTestNixos = defineAsyncComponent(
  () => import('@/components/health/SelfHealthTestNixos.vue'),
)

export default Vue.extend({
  name: 'MainView',
  components: {
    SelfHealthTestDocker,
    SelfHealthTestNixos,
    GenericViewer,
  },
  data() {
    return {
      windowHeight: window.innerHeight,
      windowWidth: window.innerWidth,
      fetch_streams_task: new OneMoreTime({ delay: 10000, disposeWith: this }),
      fetch_primary_interfaces_task: new OneMoreTime({ delay: 10000, disposeWith: this }),
      lastOrientation: { roll: 0, pitch: 0, yaw: 0 } as Orientation,
    }
  },
  computed: {
    health_test(): typeof Vue {
      return useGenerations() ? SelfHealthTestNixos : SelfHealthTestDocker
    },
    apps(): AppItem[] {
      return [
        ...this.baseApps,
        ...this.networkWidgets,
        ...this.videoStreamWidgets,
      ]
    },
    baseApps(): AppItem[] {
      return [
        {
          icon: 'mdi-view-dashboard',
          title: t`Digital Twin`,
          route: '#',
          component: GenericViewer,
          size: {
            w: 0.4,
            h: 1.2,
          },
          style: {
            maxHeight: '300px',
          },
          props: {
            autorotate: false,
            cameracontrols: false,
            orientation: this.orientation,
          },
        },
        {
          icon: 'mdi-cpu-64-bit',
          title: t`System Information`,
          component: CPUUsage,
          size: {
            w: 0.4,
            h: 0.8,
          },
          props: {
            mode: 'graph',
          },
        },
      ]
    },
    networkWidgets(): AppItem[] {
      const { ethernet: ethernet_name, wifi: wifi_name } = ethernet.primary_interfaces
      const widgets: AppItem[] = []
      if (ethernet_name) {
        widgets.push({
          icon: 'mdi-ethernet',
          title: t`Ethernet Status`,
          component: Networking,
          size: {
            w: 0.1,
            h: 0.4,
          },
          props: {
            interface: ethernet_name,
          },
        })
      }
      if (wifi_name) {
        widgets.push({
          icon: 'mdi-wifi',
          title: t`WiFi Status`,
          component: Networking,
          size: {
            w: 0.1,
            h: 0.4,
          },
          props: {
            interface: wifi_name,
          },
        })
      }
      return widgets
    },
    videoStreamWidgets(): AppItem[] {
      return this.video_streams.reduce<AppItem[]>((widgets, stream) => {
        const source = this.streamSource(stream)
        if (!source) {
          return widgets
        }

        widgets.push({
          icon: stream.running ? 'mdi-video-check' : 'mdi-video-off',
          title: stream.video_and_stream.name,
          route: '/vehicle/video-manager',
          component: VideoThumbnail,
          size: {
            w: 0.4,
            h: 1.2,
          },
          props: {
            source,
            register: stream.running,
            width: '100%',
          },
          style: {
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
          },
        })

        return widgets
      }, [])
    },
    video_streams(): StreamStatus[] {
      return video.available_streams
    },
    has_internet(): boolean {
      return helper.has_internet !== InternetConnectionState.OFFLINE
    },
    attitudeMessage(): Orientation | undefined {
      return mavlink_store_get(mavlink, 'ATTITUDE.messageData.message') as Orientation | undefined
    },
    orientation(): string {
      const { roll, pitch, yaw } = this.lastOrientation
      return `${roll}rad ${-pitch}rad ${-yaw}rad`
    },
  },
  watch: {
    attitudeMessage(msg: Orientation | undefined): void {
      if (!msg) return
      const { roll, pitch, yaw } = msg
      const last = this.lastOrientation
      // Only update if any axis changed by more than 3 degrees
      const threshold = 3 * (Math.PI / 180)
      if (Math.abs(roll - last.roll) > threshold
        || Math.abs(pitch - last.pitch) > threshold
        || Math.abs(yaw - last.yaw) > threshold) {
        this.lastOrientation = { roll, pitch, yaw }
      }
    },
  },
  mounted() {
    window.addEventListener('resize', this.handleResize)
    this.handleResize()
    mavlink.subscribeMessageRefreshRate({ messageName: 'ATTITUDE', refreshRate: 10 })
    this.fetch_streams_task.setAction(video.fetchStreams)
    this.fetch_primary_interfaces_task.setAction(ethernet.refreshPrimaryInterfaces)
  },
  beforeDestroy() {
    window.removeEventListener('resize', this.handleResize)
    mavlink.unsubscribeMessageRefreshRate({ messageName: 'ATTITUDE', refreshRate: 10 })
  },
  methods: {
    handleResize() {
      this.windowHeight = window.innerHeight
      this.windowWidth = window.innerWidth
    },
    streamSource(stream: StreamStatus): string | undefined {
      const source = stream.video_and_stream.video_source
      if ('Local' in source) {
        return source.Local.device_path
      }
      if ('Redirect' in source) {
        return source.Redirect.source.Redirect
      }
      if ('Onvif' in source) {
        return source.Onvif.source.Onvif
      }
      if ('Gst' in source) {
        return source.Gst.source.Fake
      }
      return undefined
    },
  },
})
</script>

<style scoped>
.rounded-card {
  border-radius: 50px;
}

div.pirate-marker {
  position: absolute;
  width: 35px;
  right: 0;
  top: 0;
  opacity: 0.7;
}

div.pirate-marker.v-icon {
  font-size: 10px;
}

.text-clamp {
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.grid-holder {
  padding: 10px;
}

.app-grid {
  display: grid;
  grid-template-columns: repeat(12, 1fr);
  grid-auto-rows: 60px;
  gap: 8px;
  width: 100%;
}

@media (max-width: 1280px) {
  .app-grid {
    grid-template-columns: repeat(10, 1fr);
  }
}

@media (max-width: 960px) {
  .app-grid {
    grid-template-columns: repeat(5, 1fr);
  }
}

.app-grid-item {
  min-width: 0;
  min-height: 0;
  width: 100%;
  height: 100%;
}

.app-card {
  width: 100%;
  height: 100%;
  transition: transform 0.3s;
  display: flex;
  flex-direction: column;
}

.app-card:hover {
  transform: translateY(-5px);
}

.card-header {
  flex-shrink: 0;
}

.component-container {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  position: relative;
  display: flex;
  flex-direction: column;
}

.component-container > * {
  flex: 1;
  min-height: 0;
  height: 100%;
}

@media (max-width: 677px) {
  .app-grid {
    display: flex;
    flex-direction: column;
    align-items: center;
  }

  .app-grid-item {
    width: 100%;
    max-width: 280px;
  }
}
</style>
