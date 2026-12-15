from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from src.logic.ws_time_source import get_ws_time_source


def start_state_publisher(
    *,
    get_backend: Callable[[], Any],
    push_event: Callable[[str, Any], None],
    push_state: Callable[[], None],
) -> threading.Thread:
    """Publish WS game time and recording state to the frontend at UI cadence."""

    def _run() -> None:
        last_axis_len: int = 0
        last_ws_status: Optional[Dict[str, Any]] = None
        slow_counter = 0
        while True:
            time.sleep(0.016)  # 16 ms, ~60 Hz
            try:
                try:
                    status = get_ws_time_source().status()
                    push_event("game_time", {key: status[key] for key in
                                            ("frame_count", "game_time", "connected", "mem_ok")})
                    ws_view = {k: v for k, v in status.items() if k not in ("frame_count", "game_time")}
                    if ws_view != last_ws_status:
                        push_event("ws_status", status)
                        last_ws_status = ws_view
                except Exception:
                    pass

                backend = get_backend()
                if backend is None:
                    continue
                slow_counter += 1
                if slow_counter >= 3:
                    slow_counter = 0
                    push_state()
                    axis = backend.get_axis()
                    if len(axis) != last_axis_len:
                        push_event("axis", axis)
                        last_axis_len = len(axis)
            except Exception:
                pass

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread
