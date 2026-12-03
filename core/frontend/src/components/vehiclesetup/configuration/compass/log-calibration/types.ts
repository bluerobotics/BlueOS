export interface CompassRow {
  instance: number
  name: string
  chip: string | null
  selectable: boolean
  ticked: boolean
  // What ticking it needs the pilot to confirm (its verdict is needs-data), null if nothing
  confirm: string | null
  label: string
  icon: string
  color: string | undefined
  text_class: string
  hint: string | null
}

// A compass whose orientation the pilot chooses, with what each choice gives
export interface OrientationRow {
  instance: number
  text: string
  keep: string
  change: string
}

export interface DiveChoice {
  path: string
  date: string
  duration: string
  hint: string
  hint_class: string
  selected: boolean
}
