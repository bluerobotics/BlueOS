<template>
  <v-sheet
    class="my-4 pa-4 py-sm-0"
    :elevation="$vuetify.breakpoint.xs ? 1 : 0"
  >
    <div class="d-flex flex-column align-center flex-sm-row">
      <div class="d-flex">
        <v-list-item-avatar>
          <v-icon :class="current ? 'green' : 'grey'">
            {{ remote ? 'mdi-earth' : '' }}
            {{ displayIcon }}
          </v-icon>
        </v-list-item-avatar>

        <div>
          <p
            class="text-body-1 ma-0"
            v-text="displayTag"
          />
          <p
            v-if="settings.is_pirate_mode"
            class="text-caption text--secondary ma-0"
            v-text="`${image.sha ? shortSha(image.sha) : 'N/A'} - ${asTimeAgo(image.last_modified)}`"
          />
          <p
            v-else
            class="text-caption text--secondary ma-0"
            v-text="`${asTimeAgo(image.last_modified)}`"
          />
          <p
            class="text-caption text--secondary ma-0"
            v-text="image.repository"
          />
        </div>
      </div>
      <v-spacer />
      <div class="d-flex flex-wrap justify-center align-center my-2">
        <v-btn
          v-if="showDocsLink"
          v-tooltip="t`Documentation for this version`"
          icon
          :href="docsUrl"
          target="_blank"
          rel="noopener noreferrer"
        >
          <v-icon>mdi-book-open-variant</v-icon>
        </v-btn>
        <v-btn
          v-if="showReleaseNotes && !notesExpanded"
          key="show-notes"
          class="mx-2 my-1"
          text
          @click="notesExpanded = true"
        >
          <v-icon left>
            mdi-list-box-outline
          </v-icon>
          {{ t`What's new?` }}
        </v-btn>
        <v-alert
          v-if="upToDate && !settings.is_pirate_mode"
          class="mx-2 my-1"
          dense
          text
          type="success"
        >
          {{ t`Up to date` }}
        </v-alert>
        <v-alert
          v-if="settings.is_pirate_mode && current"
          class="mx-2 my-1"
          dense
          text
          type="success"
        >
          {{ t`Running` }}
        </v-alert>
        <div v-if="working">
          <spinning-logo
            size="30px"
          />
        </div>
        <v-btn
          v-if="newStableAvailable"
          color="primary"
          class="mx-2 my-1"
          @click="$emit('pull-and-apply', `${image.repository}:${newStableAvailable}`)"
          v-text="`Upgrade to ${newStableAvailable}`"
        />
        <v-btn
          v-if="current && updateAvailable"
          color="primary"
          class="mx-2 my-1 scroll-container"
          width="195"
          :disabled="working"
          @click="$emit('pull-and-apply', `${image.repository}:${image.tag}`)"
        >
          <div class="scroll-text">
            {{ t`Update to latest ${image.tag}` }}
          </div>
        </v-btn>
        <v-btn
          v-if="showBootstrapUpdate"
          color="warning"
          class="mx-2 my-1"
          :disabled="working"
          dark
          @click="bootstrapDialog = true"
        >
          {{ t`Update Bootstrap` }}
        </v-btn>
        <WarningDialog
          v-if="showBootstrapUpdate"
          v-model="bootstrapDialog"
          :message="t`Updating bootstrap is only recommended between stable versions.`"
          :confirm-label="t`Yes, update bootstrap`"
          :cancel-label="t`Abort`"
          confirm-color="primary"
          @confirm="updateBootstrap"
        />
        <v-btn
          v-if="newBetaAvailable"
          color="primary"
          class="mx-2 my-1"
          :disabled="working"
          @click="$emit('pull-and-apply', `${image.repository}:${newBetaAvailable}`)"
          v-text="`Upgrade to ${newBetaAvailable}`"
        />
        <v-btn
          v-if="showCommit"
          v-tooltip="t`Saves the container filesystem as a new image`"
          color="primary"
          class="mx-2 my-1"
          :disabled="working"
          @click="$emit('commit', `${image.repository}:${image.tag}`)"
          v-text="t`Commit`"
        />
        <v-btn
          v-if="!current && !remote && imageCanBeDeleted()"
          color="error"
          class="mx-2 my-1"
          :disabled="working"
          @click="$emit('delete', `${image.repository}:${image.tag}`)"
          v-text="t`Delete`"
        />
        <v-btn
          v-if="!current && !remote"
          color="primary"
          class="mx-2 my-1"
          :disabled="working"
          @click="$emit('apply', `${image.repository}:${image.tag}`)"
          v-text="t`Apply`"
        />
        <v-btn
          v-if="showPullButton"
          color="primary"
          class="mx-2 my-1"
          :disabled="working"
          @click="$emit('pull-and-apply', `${image.repository}:${image.tag}`)"
          v-text="t`Download and Apply`"
        />
        <v-btn
          v-if="showReleaseNotes && notesExpanded"
          key="hide-notes"
          v-tooltip="t`Hide release notes`"
          icon
          @click="notesExpanded = false"
        >
          <v-icon>mdi-chevron-up</v-icon>
        </v-btn>
      </div>
    </div>
    <release-notes
      v-if="showReleaseNotes && notesExpanded"
      :key="image.tag"
      class="pb-4"
      :repository="image.repository"
      :tag="image.tag"
    />
  </v-sheet>
</template>

<script lang="ts">
import { formatDistanceToNow } from 'date-fns'
import Vue, { PropType } from 'vue'

import WarningDialog from '@/components/common/WarningDialog.vue'
import settings from '@/libs/settings'
import helper from '@/store/helper'
import { Dictionary } from '@/types/common'
import { InternetConnectionState } from '@/types/helper'
import {
  getDocsUrl, getFactoryVersion, isOfficialRepository, isSemVer, repositoryNamespace,
  stripDockerHubRegistry,
} from '@/utils/version_chooser'

import SpinningLogo from '../common/SpinningLogo.vue'
import ReleaseNotes from './ReleaseNotes.vue'

export default Vue.extend({
  name: 'VersionCard',
  components: {
    ReleaseNotes,
    SpinningLogo,
    WarningDialog,
  },
  props: {
    current: {
      type: Boolean,
      default: false,
    },
    bootstrapVersion: {
      type: String as PropType<string | undefined>,
      default: undefined,
    },
    latestStable: {
      type: String as PropType<string | undefined>,
      default: undefined,
    },
    upToDate: {
      type: Boolean,
      default: false,
    },
    loading: {
      type: Boolean,
      default: false,
    },
    newStableAvailable: {
      type: String,
      default: '',
    },
    newBetaAvailable: {
      type: String,
      default: '',
    },
    updateAvailable: {
      type: Boolean,
      default: false,
    },
    image: {
      type: Object as PropType<Dictionary<string>>,
      default() { return {} },
    },
    remote: {
      type: Boolean,
      default: false,
    },
    showPullButton: {
      type: Boolean,
      default: false,
    },
    enableDelete: {
      type: Boolean,
      default: true,
    },
    deleting: {
      type: Boolean,
      default: false,
    },
    updating: {
      type: Boolean,
      default: false,
    },
    allImagesLoaded: {
      type: Boolean,
      default: false,
    },
  },
  data() {
    return {
      bootstrapDialog: false,
      notesExpanded: false,
      settings,
      factoryVersion: '',
    }
  },
  computed: {
    working(): boolean {
      return this.loading || this.deleting || this.updating
    },
    isFromBR(): boolean {
      return isOfficialRepository(this.image.repository)
    },
    // Podman reports the bootstrap image qualified with its registry, so both sides drop it before comparing
    expectedBootstrapImage(): string {
      return `${repositoryNamespace(this.image.repository)}/blueos-bootstrap:${this.image.tag}`
    },
    hasInternet(): boolean {
      return helper.has_internet !== InternetConnectionState.OFFLINE
        && helper.has_internet !== InternetConnectionState.UNKNOWN
    },
    showBootstrapUpdate(): boolean {
      if (!this.bootstrapVersion || !this.hasInternet) {
        return false
      }
      return this.settings.is_pirate_mode && this.current
        && !this.updateAvailable && this.isFromBR && this.allImagesLoaded
        && stripDockerHubRegistry(this.bootstrapVersion) !== this.expectedBootstrapImage
    },
    showCommit(): boolean {
      return this.settings.is_dev_mode && this.current && !this.remote
    },
    showReleaseNotes(): boolean {
      return this.isFromBR && this.hasInternet && isSemVer(this.image.tag)
    },
    docsTag(): string {
      return this.image.tag === 'factory' ? this.factoryVersion : this.image.tag
    },
    // Branch builds and custom tags are not documented anywhere, unlike releases and master
    showDocsLink(): boolean {
      return isSemVer(this.docsTag) || this.docsTag === 'master'
    },
    docsUrl(): string {
      return getDocsUrl(this.docsTag, this.latestStable)
    },
    displayTag(): string {
      if (this.image.tag === 'factory') {
        return this.factoryVersion ? `factory [${this.factoryVersion}]` : 'factory'
      }
      return this.image.tag
    },
    displayIcon(): string {
      if (this.image.tag === 'factory') {
        return 'mdi-factory'
      }
      return this.current ? 'mdi-checkbox-blank-circle' : 'mdi-checkbox-blank-circle-outline'
    },
  },
  async mounted() {
    this.factoryVersion = await getFactoryVersion()
  },
  methods: {
    asTimeAgo(value: string) {
      return formatDistanceToNow(new Date(Date.parse(value)), { addSuffix: true })
    },
    shortSha(value: string) {
      if (value === null) {
        return 'Unknown'
      }
      return value.replace('sha256:', '').substring(0, 8)
    },
    imageCanBeDeleted() {
      return (this.image.tag !== 'factory' || !isOfficialRepository(this.image.repository))
        && !this.deleting && this.enableDelete
    },
    updateBootstrap() {
      this.bootstrapDialog = false
      this.$emit('update-bootstrap', `bluerobotics/blueos-bootstrap:${this.image.tag}`)
    },
  },
})
</script>
