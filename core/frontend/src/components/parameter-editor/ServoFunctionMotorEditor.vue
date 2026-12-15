<template>
  <div>
    <v-row class="mb-4">
      <v-col cols="6">
        <span class="text-h6">{{ t`PWM Type` }}</span>
      </v-col>
      <v-col cols="6">
        <inline-parameter-editor
          :auto-set="true"
          :label="mot_pwm_type_param?.name"
          :param="mot_pwm_type_param"
        />
      </v-col>
    </v-row>
    <v-row class="mb-4">
      <v-col cols="6">
        <span class="text-h6">{{ t`Reverse Direction` }}</span>
      </v-col>
      <v-col cols="6">
        <inline-parameter-editor
          :auto-set="true"
          :label="reverse_direction_param?.name"
          :param="reverse_direction_param"
        />
      </v-col>
    </v-row>

    <servo-function-range-editor
      v-if="mot_pwm_type_is_supported"
      :param="param"
      :min-param="min_param"
      :trim-param="trim_param"
      :max-param="max_param"
      :show-trim="show_trim"
      :title="shared_min_max_param ? 'Shared Motor Configuration' : 'Motor Configuration'"
      :tooltip="tooltip"
    />
    <v-alert
      v-else
      type="warning"
      class="mb-4"
    >
      {{ t`PWM type is not supported by BlueOS.` }}
    </v-alert>
  </div>
</template>

<script lang="ts">
import Vue from 'vue'

import autopilot from '@/store/autopilot'
import autopilot_manager from '@/store/autopilot_manager'
import { FirmwareVehicleType } from '@/types/autopilot'
import Parameter from '@/types/autopilot/parameter'
import { MotorPwmType } from '@/types/autopilot/servo-function'

import InlineParameterEditor from './InlineParameterEditor.vue'
import ServoFunctionRangeEditor from './ServoFunctionRangeEditor.vue'

export default Vue.extend({
  name: 'ServoFunctionMotorEditor',
  components: {
    InlineParameterEditor,
    ServoFunctionRangeEditor,
  },
  props: {
    param: {
      type: Object as () => Parameter,
      required: true,
    },
  },
  computed: {
    tooltip(): string {
      return this.show_trim
        ? 'Adjust the minimum, trim, and maximum PWM values for this motor'
        : 'Adjust the minimum, and maximum PWM values for all motors'
    },
    is_sub(): boolean {
      return autopilot_manager.firmware_vehicle_type === FirmwareVehicleType.ArduSub
    },
    function_name(): string | undefined {
      return this.param.options?.[this.param.value]
    },
    motor_number(): number | undefined {
      const motor_number = this.function_name?.match(/\d+/)?.[0]
      if (!motor_number) return undefined
      return parseInt(motor_number, 10)
    },
    shared_min_max_param(): boolean {
      return this.mot_pwm_type === MotorPwmType.Normal
    },
    show_trim(): boolean {
      return !this.is_sub || this.mot_pwm_type === MotorPwmType.PWMAngle
    },
    trim_param(): Parameter | undefined {
      if (this.mot_pwm_type === MotorPwmType.PWMAngle) {
        return autopilot.parameter(`SERVO${this.motor_number}_TRIM`)
      }
      return undefined
    },
    max_param(): Parameter | undefined {
      if (this.mot_pwm_type === MotorPwmType.PWMAngle) {
        return this.getParamByType('_MAX')
      }
      return autopilot.parameter('MOT_PWM_MAX')
    },
    min_param(): Parameter | undefined {
      if (this.mot_pwm_type === MotorPwmType.PWMAngle) {
        return this.getParamByType('_MIN')
      }
      return autopilot.parameter('MOT_PWM_MIN')
    },
    mot_pwm_type_param(): Parameter | undefined {
      return autopilot.parameter('MOT_PWM_TYPE')
    },
    mot_pwm_type(): MotorPwmType {
      const value = this.mot_pwm_type_param?.value as unknown as MotorPwmType
      return value ?? MotorPwmType.Normal
    },
    mot_pwm_type_is_supported(): boolean {
      return this.mot_pwm_type === MotorPwmType.Normal || this.mot_pwm_type === MotorPwmType.PWMAngle
    },
    reverse_direction_param(): Parameter | undefined {
      if (this.mot_pwm_type === MotorPwmType.PWMAngle) {
        return this.getParamByType('_REVERSED')
      }
      if (this.mot_pwm_type === MotorPwmType.Normal) {
        return autopilot.parameter(`MOT_${this.motor_number}_DIRECTION`)
      }
      return undefined
    },
  },
  methods: {
    getParamByType(type: string): Parameter | undefined {
      if (!this.param?.name) return undefined
      const name = this.param.name.replace('_FUNCTION', type)
      return autopilot.parameter(name)
    },
  },
})
</script>
