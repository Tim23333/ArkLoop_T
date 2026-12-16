export interface ControlStatus {
  avatar_mode?: 'gpu' | 'cpu'
  enabled: boolean
  client: 'pc' | 'mumu'
  input: string
  helper: boolean
  busy: boolean
}

export type RuntimeAction = 'pause' | 'resume' | 'deploy' | 'skill' | 'retreat'
export interface Command {
  command_id: string
  session_id: string
  generation: string
  revision: number
  action: {
    kind: RuntimeAction
    operator?: string
    tile?: string
    direction?: string
  }
  run_until: boolean
  target_frame: number | null
  accepted_frame: number
  status: string
  phase?: string
  result?: {
    result?: string
    confirmed_frame?: number
    frame_error?: number
    slow_confirmed_frame?: number
    step_frames?: number[]
    paused_frame?: number
    event_frame?: number
    event_frame_source?: string
    event?: { frame?: number | null; frameSource?: string }
    reason?: string
  } | null
  error?: string | null
}

export interface RuntimeEvent {
  session_id: string
  generation: string
  seq: number
  command_id: string
  status: string
  phase?: string
  frame?: number
}

export interface Unit {
  id: string
  name: string
  alive: boolean
  position?: { row: number; col: number }
  hp?: number
  maxHp?: number
  sp?: number
  maxSp?: number
  skill?: { ready?: boolean; casting?: boolean; current_sp?: number; max_sp?: number }
}

export interface RuntimeState extends ControlStatus {
  session_id?: string | null
  generation?: string
  clock_valid: boolean
  manual_busy?: boolean
  squad?: { charName: string }[]
  frame?: number
  seconds?: number
  paused?: boolean | null
  state?: string
  stage?: { code?: string; name?: string; isPractice?: boolean }
  time_scale?: number | null
  speed_level?: number | null
  foreground?: boolean | null
  characters?: Unit[]
  commands: Command[]
  events: RuntimeEvent[]
  battle_events?: { charName?: string; opName?: string; frame?: number | null; frameSource?: string }[]
}
