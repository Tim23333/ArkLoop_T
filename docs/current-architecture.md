# ArkLoop Current Architecture

The desktop hosts the live battle console, MCP scheduler and legacy
recording and playback. See [real-time control](realtime-control.md) and
[PC verification](mcp-pc.md) and [forecast integration](forecast-loop.md). Timer v2 provides the live battle clock.
Cost-bar calibration, cost-bar tick detection and offline video recognition
are legacy paths and should not be reintroduced into the application flow.

## Runtime Flow

```text
ui/src React app
  -> pywebview API
  -> src/desktop services
      -> recorder/backend.py for live recording
      -> src/axis/axis_runner.py for playback
      -> src/axis/playback_controller.py for precise playback state
      -> timeline/config/resource services for app data
  -> src/game_client.py selects src/mumu or src/pc_client.py for capture and input
  -> src/maa + recorder/action_recognizer.py for recognition
  -> src/logic/ws_time_source.py for frame_count
```

The MCP adapter in `scripts/arkloop_mcp.py` connects to the desktop via
`src/desktop/control_pipe.py`. `GameControl.dispatch` routes scheduled requests to
`src/runtime/session.py`. The desktop owns one `BattleRuntime` queue. A single
worker executes commands through `precision.py` and `LiveBattle`. Immediate
commands retain the synchronous path. Both share one input lock and are
mutually exclusive with recording and playback. State, tickets and events
are available independently of the screenshot and input paths.

## Timing Model

The desktop client subscribes to Timer v2 battle updates at up to 60 Hz.
Only the absolute fixedFrame is used for scheduling. Legacy flat feeds use
frame_count. Paused status can be unknown and never replaces the MAA play-icon
check. Playback pins a clock epoch during action execution. Reconnects, session
or source changes and invalid samples invalidate that epoch. The timeline JSON format is frame-based:

```json
{
  "settings": {
    "map_code": "1-7",
    "max_tick": 30
  },
  "actions": [
    {"frame": 120, "action_type": "部署", "oper": "Example", "pos": "C3"}
  ]
}
```

`max_tick` is retained only for legacy JSON compatibility when old cycle/tick
files are loaded. It is not derived from calibration files.

## Backend Boundaries

- `scripts/arkloop_webview.py` is the desktop composition root: window
  creation, API exposure, recording/playback lifecycle, and shutdown wiring.
- `src/axis/axis_runner.py` selects and prepares the next timeline action.
- `src/axis/playback_controller.py` exclusively owns pause, frame stepping,
  action dispatch, resume, breakpoint pause, and stop handling.
- `src/desktop/config_service.py` owns `config.json` and WS restart behavior.
- `src/desktop/timeline_service.py` owns timeline CRUD, presets, pins,
  import/export, loading, appending, and breakpoint persistence.
- `src/desktop/resource_service.py` owns maps, operators, avatars, and grid
  screenshots.
- `src/desktop/state_publisher.py` owns the 60 Hz frontend publish loop for
  WS game time, WS status, live state, and live axis updates.

## Frontend Boundaries

- `ui/src/App.tsx` should stay as a composition shell.
- Backend calls live in `ui/src/hooks/useBackend.ts`.
- Timeline file state, transport state, and edit state live in focused hooks.
- Components render state and emit callbacks; they should not own backend
  orchestration directly.

## Removed Legacy Areas

- Cost-bar calibration scripts and detector code.
- Offline video scanner and offline axis writer.
- The old calibration overlay app.
- Tesseract pause-detection path used only by offline scanning.
- The JSON/Excel execute-only CLI and Excel COM execution layer.
