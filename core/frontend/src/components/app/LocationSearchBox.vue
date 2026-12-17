<template>
  <v-autocomplete
    :key="box_key"
    :items="results"
    :search-input.sync="query"
    :loading="loading"
    :hide-no-data="!query || loading"
    :menu-props="menu_props"
    item-text="entry.place"
    placeholder="Search BlueOS"
    append-icon=""
    return-object
    no-filter
    hide-details
    dense
    rounded
    solo-inverted
    flat
    prepend-inner-icon="mdi-magnify"
    class="location-search mx-2"
    @focus="load"
    @change="open"
  >
    <template #item="{ item }">
      <v-list-item-avatar size="32" color="primary">
        <v-icon small dark>
          {{ item.entry.path ? 'mdi-application-outline' : 'mdi-dock-top' }}
        </v-icon>
      </v-list-item-avatar>
      <v-list-item-content>
        <v-list-item-title>
          <span class="text--secondary">{{ parent(item.entry.place) }}</span>
          <span class="font-weight-medium">{{ name(item.entry.place) }}</span>
        </v-list-item-title>
        <v-list-item-subtitle>{{ item.entry.description }}</v-list-item-subtitle>
      </v-list-item-content>
    </template>
    <template #no-data>
      <v-list-item>
        <v-list-item-content>
          <v-list-item-subtitle>No place matches "{{ query }}"</v-list-item-subtitle>
        </v-list-item-content>
      </v-list-item>
    </template>
  </v-autocomplete>
</template>

<script lang="ts">
import Vue from 'vue'

import openLocation from '@/libs/location-search/open'
import { LocationSearch, Result } from '@/libs/location-search/search'
import { StaticEmbedder } from '@/libs/location-search/static-embedding'
import { locations } from '@/router/routes'

const assets = `${import.meta.env.BASE_URL}assets/location-search`
let search: Promise<LocationSearch> | undefined
// Weaker results are mostly noise, they are still logged
const min_score = 0.5

async function loadSearch(): Promise<LocationSearch> {
  try {
    return new LocationSearch(locations, await StaticEmbedder.load(assets))
  } catch (error) {
    console.warn('Failed to load the location search model, using only lexical search:', error)
    return new LocationSearch(locations)
  }
}

export default Vue.extend({
  name: 'LocationSearchBox',
  data() {
    return {
      query: '' as string | null,
      results: [] as Result[],
      // A new key gives a new empty box, Vuetify would otherwise put the place name of the result back in it
      box_key: 0,
      loading: false,
      menu_props: {
        offsetY: true, left: true, nudgeBottom: 8, minWidth: 420, maxWidth: 420, contentClass: 'location-search-menu',
      },
    }
  },
  watch: {
    async query(value: string | null) {
      if (!value || !search) {
        this.results = []
        return
      }
      const found = (await search).search(value, 8)
      console.debug('location-search:', value, found.map(
        (result) => `${result.entry.place} (${(result.score * 100).toFixed(1)}%)`,
      ))
      this.results = found.filter((result) => result.score >= min_score)
    },
  },
  methods: {
    // "Vehicle Setup › Configure › Power" shows "Vehicle Setup › Configure › " muted and "Power" in bold
    parent(place: string): string {
      return place.slice(0, place.length - this.name(place).length)
    },
    name(place: string): string {
      return place.replace(/.*› /, '')
    },
    async load() {
      if (search) return
      this.loading = true
      search = loadSearch()
      await search.finally(() => { this.loading = false })
    },
    async open(result: Result | null) {
      if (!result) return
      this.box_key += 1
      this.query = null
      this.results = []
      await openLocation(result.entry, this.$router)
    },
  },
})
</script>

<style>
.location-search {
  max-width: 280px;
}

.location-search-menu {
  border-radius: 12px !important;
}

.location-search-menu .v-list-item {
  min-height: 56px;
}
</style>
