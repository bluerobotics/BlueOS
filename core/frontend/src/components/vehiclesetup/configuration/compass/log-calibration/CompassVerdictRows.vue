<template>
  <div>
    <div v-for="row in rows" :key="row.instance" class="d-flex align-start mb-2">
      <v-simple-checkbox
        :value="row.ticked"
        :disabled="!row.selectable"
        class="mr-2"
        @input="tick(row, $event)"
      />
      <div>
        <div class="d-flex align-center">
          <span class="font-weight-medium">{{ row.name }}</span>
          <span v-if="row.chip" class="text-caption text--secondary ml-2">{{ row.chip }}</span>
          <v-icon small :color="row.color" class="ml-3 mr-1">
            {{ row.icon }}
          </v-icon>
          <span :class="row.text_class">{{ row.label }}</span>
        </div>
        <div v-if="row.hint" class="text-body-2 text--secondary">
          {{ row.hint }}
        </div>
      </div>
    </div>
    <p v-if="hasSkipped" class="mb-2 text-body-2 text--secondary">
      {{ t`Skipped compasses keep their current settings.` }}
    </p>
    <v-dialog v-model="confirm_dialog" width="480">
      <v-card>
        <v-card-text class="pt-4">
          {{ confirm_text }}
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn text @click="confirm_dialog = false">
            {{ t`Cancel` }}
          </v-btn>
          <v-btn color="warning" @click="confirm">
            {{ t`Apply anyway` }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import { CompassRow } from './types'

export default Vue.extend({
  name: 'CompassVerdictRows',
  props: {
    rows: {
      type: Array as PropType<CompassRow[]>,
      required: true,
    },
    hasSkipped: {
      type: Boolean,
      default: false,
    },
  },
  data() {
    return {
      // compass to tick once the pilot confirms
      confirm_instance: null as number | null,
    }
  },
  computed: {
    confirm_dialog: {
      get(): boolean {
        return this.confirm_instance !== null
      },
      set(open: boolean): void {
        if (!open) {
          this.confirm_instance = null
        }
      },
    },
    confirm_text(): string {
      return this.rows.find((row) => row.instance === this.confirm_instance)?.confirm ?? ''
    },
  },
  methods: {
    tick(row: CompassRow, included: boolean): void {
      if (included && row.confirm !== null) {
        this.confirm_instance = row.instance
      } else {
        this.$emit('tick', row.instance, included)
      }
    },
    confirm(): void {
      const instance = this.confirm_instance
      this.confirm_instance = null
      if (instance !== null) {
        this.$emit('tick', instance, true)
      }
    },
  },
})
</script>
