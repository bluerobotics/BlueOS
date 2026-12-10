<template>
  <div class="main-container">
    <v-card data-testid="lights-config-card">
      <v-card-title> {{ t`Lights 1` }} </v-card-title>
      <v-card-text>
        {{ t`The output pin for the primary set of lights:` }}
        <v-select
          v-model="lights1_new_param"
          :items="servo_params"
          :item-text="friendlyName"
          :item-value="'name'"
          :label="t`Lights 1`"
        />
      </v-card-text>
    </v-card>
    <v-card>
      <v-card-title> {{ t`Lights 2` }} </v-card-title>
      <v-card-text>
        {{ t`The output pin for the secondary set of lights:` }}
        <v-select
          v-model="lights2_new_param"
          :items="servo_params"
          :item-text="friendlyName"
          :item-value="'name'"
          :label="t`Lights 2`"
        />
      </v-card-text>
    </v-card>
    <v-card>
      <v-card-title> {{ t`Joystick steps` }} </v-card-title>
      <v-card-text>
        {{ t`Number of button presses to step from 0% to 100% brightness:` }}
        <br>
        <!-- eslint-disable-next-line max-len -->
        {{ t`${light_steps?.value} steps result in a ${(100 / light_steps?.value).toFixed(1)}% increase per button press.` }}
        <v-text-field
          ref="steps_input"
          v-model="steps_new_value"
          :label="t`Joystick steps`"
          type="number"
          @input="setSteps"
        />
      </v-card-text>
    </v-card>
  </div>
</template>

<script lang="ts">
import mavlink2rest from '@/libs/MAVLink2Rest'
import autopilot_data from '@/store/autopilot'
import autopilot from '@/store/autopilot_manager'
import Parameter, { printParam } from '@/types/autopilot/parameter'

const DISABLED = 0

export default {
  name: 'LightsConfigration',
  data() {
    return {
      lights1_new_param: undefined as (string | undefined), // item-value must be a primitive
      lights2_new_param: undefined as (string | undefined),
      steps_new_value: 10,
    }
  },
  computed: {
    lights1_value(): number {
      return autopilot.lights1_servo_function
    },
    lights2_value(): number {
      return autopilot.lights2_servo_function
    },
    light_steps(): Parameter | undefined {
      return autopilot_data.parameter('JS_LIGHTS_STEPS')
    },
    servo_params(): Parameter[] {
      return autopilot_data.parameterRegex('SERVO[0-9]+_FUNCTION')
    },
    lights1_param(): Parameter | undefined {
      return this.servo_params.filter((param) => param.value === this.lights1_value)[0]
    },
    lights2_param(): Parameter | undefined {
      return this.servo_params.filter((param) => param.value === this.lights2_value)[0]
    },
  },
  watch: {
    steps_param(new_value: Parameter | undefined) {
      this.steps_new_value = new_value?.value ?? 0
    },
    steps_new_value(new_value: number | undefined) {
      if (new_value) {
        if (this.light_steps?.value === new_value) {
          return
        }
        mavlink2rest.setParam('JS_LIGHTS_STEPS', new_value, autopilot_data.system_id)
      }
    },

    lights1_param(new_value: Parameter | undefined) {
      this.lights1_new_param = new_value?.name
    },
    lights2_param(new_value: Parameter | undefined) {
      this.lights2_new_param = new_value?.name
    },
    lights1_new_param(new_param_name: string | undefined) {
      this.setLights(new_param_name, this.lights1_value)
    },
    lights2_new_param(new_param_name: string | undefined) {
      this.setLights(new_param_name, this.lights2_value)
    },
  },
  mounted() {
    this.lights1_new_param = this.lights1_param?.name
    this.lights2_new_param = this.lights2_param?.name
    this.steps_new_value = this.light_steps?.value ?? 0
  },
  methods: {
    setLights(new_param_name: string | undefined, lights: number) {
      if (new_param_name) {
        // reset any other parameter using lights1 to undefined
        for (const old_param of this.servo_params) {
          if (old_param.name === new_param_name) {
            continue
          }
          if (old_param.value === lights) {
            mavlink2rest.setParam(old_param.name, DISABLED, autopilot_data.system_id)
          }
        }
        mavlink2rest.setParam(new_param_name, lights, autopilot_data.system_id)
      }
    },
    friendlyName(param: Parameter): string {
      return `${param.name.replace('SERVO', 'Servo ').replace('_FUNCTION', '')} (${printParam(param)})`
    },
    setSteps() {
      const new_value = Math.min(Math.max(this.steps_new_value, 1), 10)
      this.$nextTick(() => {
        this.steps_new_value = new_value
      })
      mavlink2rest.setParam('JS_LIGHTS_STEPS', new_value, autopilot_data.system_id)
    },
  },
}
</script>
<style scoped>
.main-container {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px;
}

.main-container > * {
  flex: 1 1 300px;
}
</style>
