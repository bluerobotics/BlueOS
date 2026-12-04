<template>
  <div>
    <v-btn text x-small color="primary" class="text-none" @click="open = !open">
      {{ use_other_text }}
    </v-btn>
    <v-expand-transition>
      <v-simple-table v-if="open" dense class="mt-2 nowrap-table">
        <thead>
          <tr>
            <th>{{ header_text }}</th>
            <th>{{ t`Length` }}</th>
            <th />
            <th />
          </tr>
        </thead>
        <tbody>
          <tr v-for="dive in choices" :key="dive.path">
            <td>{{ dive.date }}</td>
            <td>{{ dive.duration }}</td>
            <td :class="dive.hint_class">
              {{ dive.hint }}
            </td>
            <td class="text-right">
              <v-btn x-small :disabled="dive.selected" @click="use(dive.path)">
                {{ dive.selected ? t`In use` : t`Use` }}
              </v-btn>
            </td>
          </tr>
        </tbody>
      </v-simple-table>
    </v-expand-transition>
  </div>
</template>

<script lang="ts">
import Vue, { PropType } from 'vue'

import { runHeader, RunNoun, useOtherText } from '@/libs/magfit/wording'

import { DiveChoice } from './types'

export default Vue.extend({
  name: 'DivePicker',
  props: {
    choices: {
      type: Array as PropType<DiveChoice[]>,
      required: true,
    },
    noun: {
      type: String as PropType<RunNoun>,
      required: true,
    },
  },
  data() {
    return {
      open: false,
    }
  },
  computed: {
    use_other_text(): string {
      return useOtherText(this.noun)
    },
    header_text(): string {
      return runHeader(this.noun)
    },
  },
  methods: {
    use(path: string): void {
      this.open = false
      this.$emit('use', path)
    },
  },
})
</script>

<style scoped>
.nowrap-table th,
.nowrap-table td {
  white-space: nowrap;
}
</style>
