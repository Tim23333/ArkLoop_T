"""Game-time reader backed by the WebSocket time source.

``get_game_time()`` returns the current absolute ``frame_count`` from the WS
feed. All timing uses the raw frame count directly; legacy cycle/tick values are converted at JSON load time.
"""

from __future__ import annotations

from typing import Callable, Optional

from src.logger import logger
from src.logic.ws_time_source import get_ws_time_source

# Optional observer notified of every ``get_game_time`` reading. Playback uses
# it to check timeline breakpoints inside controller wait loops.
_game_time_observer: Optional[Callable[[int], None]] = None


def set_game_time_observer(callback: Optional[Callable[[int], None]]) -> None:
    """Register (or clear with ``None``) a hook called on each game-time read."""
    global _game_time_observer
    _game_time_observer = callback


def get_game_time() -> int:
    """Return current absolute ``frame_count`` from the WS time feed.

    Raises if the active battle clock is unavailable or stale.

    This is a snapshot read — no lock, no contention with the recv thread.
    """
    ws = get_ws_time_source()
    frame = ws.get_game_time()

    observer = _game_time_observer
    if observer is not None:
        try:
            observer(int(frame))
        except Exception:
            logger.debug("game-time observer failed", exc_info=True)

    return int(frame)


def wait_for_game_time_update(timeout: float = 0.01) -> bool:
    """Block until the WS feed delivers a new frame or *timeout* elapses.

    Returns True if fresh data arrived, False on timeout.
    Use this in frame-stepping loops instead of ``time.sleep`` to react
    to new frames immediately rather than polling at a fixed interval.
    """
    ws = get_ws_time_source()
    return ws.wait_for_update(timeout=timeout)
