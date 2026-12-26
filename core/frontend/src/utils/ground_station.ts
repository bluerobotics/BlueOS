import type { Header, Package } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest'
import { MAVLinkType, MavType } from '@/libs/MAVLink2Rest/mavlink2rest-ts/messages/mavlink2rest-enum'

const HEARTBEAT_TIMEOUT_MS = 3000
const CONTROL_TIMEOUT_MS = 1000

interface Sample {
  source: Header
  time: number
}

export default class GroundStationActivity {
  private heartbeat?: Sample

  private control?: Sample & { target: number }

  receive({ header, message }: Package, vehicle_id: number, now: number): void {
    if (message.type === MAVLinkType.HEARTBEAT && message.mavtype?.type === MavType.MAV_TYPE_GCS) {
      this.heartbeat = { source: header, time: now }
    }
    if (message.type === MAVLinkType.MANUAL_CONTROL && message.target === vehicle_id) {
      this.control = { source: header, time: now, target: vehicle_id }
    }
  }

  status(vehicle_id: number, now: number): { heartbeat?: Header, control?: Header } {
    const { heartbeat, control } = this
    return {
      heartbeat: heartbeat && now - heartbeat.time < HEARTBEAT_TIMEOUT_MS ? heartbeat.source : undefined,
      control: control?.target === vehicle_id && now - control.time < CONTROL_TIMEOUT_MS ? control.source : undefined,
    }
  }
}
