"""Timer v2 battle client with a separate legacy flat-feed adapter."""

from __future__ import annotations

import json
import math
from contextlib import contextmanager
from dataclasses import dataclass, replace
from urllib.parse import urlsplit
import threading
import time
from typing import Any, Dict, Optional, Tuple

from src.logger import logger
from src.logic.timer_metrics import TimerMetrics

try:
    import websocket  # from the `websocket-client` package
except Exception as exc:  # pragma: no cover - optional dependency
    websocket = None  # type: ignore[assignment]
    logger.warning(f"websocket-client unavailable: {exc}; WS time source disabled")

__all__ = ["WSTimeSource", "get_ws_time_source", "DEFAULT_WS_URL"]

DEFAULT_WS_URL = "ws://127.0.0.1:8765/v2/game"


@dataclass(frozen=True, slots=True)
class ClockSample:
    frame: int
    seconds: float
    session: str
    source: str | None
    paused: bool | None
    state: str | None
    received: float
    epoch: int
    time_scale: float | None = None
    speed_level: int | None = None
    frame_consistent: bool | None = None
    real_play_time: float | None = None
    clock_seq: int | None = None
    pause_seq: int | None = None
    scale_seq: int | None = None
    sampled_at: float | None = None
    policy_generation: int | None = None


def _counter(record, key):
    value = record.get(key) if isinstance(record, dict) else None
    return value if type(value) is int and value >= 0 else None


def _current(data: dict, key: str):
    states = data.get("fieldStates", {})
    if not isinstance(states, dict):
        return None
    record = states.get("battle." + key)
    if record is not None and (not isinstance(record, dict) or record.get("collectionState") != "current"):
        return None
    return data.get(key)


def _clock(data: dict, session: str, v2: bool):
    if not isinstance(data, dict) or data.get("connected") is not True:
        return None
    if v2:
        meta = data.get("meta", {})
        if (not isinstance(meta, dict) or meta.get("sessionId") not in (None, session)
                or meta.get("collectionState") not in (None, "current")
                or data.get("configured") is False or _current(data, "connected") is not True):
            return None
        frame, seconds = _current(data, "fixedFrame"), _current(data, "gameTime")
    else:
        frame, seconds = data.get("frame_count"), data.get("game_time")
    if (type(frame) is not int or frame < 0 or type(seconds) not in (float, int)
            or not 0 <= seconds < math.inf):
        return None
    return frame, seconds


class WSTimeSource:
    """One receiver publishes immutable samples. Control never uses stale frames."""

    def __init__(self, url: str = DEFAULT_WS_URL) -> None:
        self.url = url
        self._updates = threading.Condition()
        self._version = 0
        self._waiter = threading.local()
        self._connected = False
        self._ever_received = False
        self._sample: ClockSample | None = None
        self._sequence = -1
        self._epoch = 0
        self.metrics = TimerMetrics()
        self._binding = threading.local()
        self._rollback: tuple | None = None
        self._topics = {}
        self._rate = None
        # ── WS lifecycle ──────────────────────────────────────────────
        self._ws: Optional[Any] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self, url: Optional[str] = None) -> "WSTimeSource":
        """Start the background connect/reconnect thread.

        ``url`` overrides the configured URL.  Calling ``start`` on an already
        running source with the same URL is a no-op; with a different URL the
        connection is restarted.
        """
        if websocket is None:
            logger.error("Cannot start WSTimeSource: websocket-client not installed")
            return self
        if self._thread is not None and self._thread.is_alive():
            if not url or self.url == url:
                return self
            # URL changed: stop the old loop and reconnect below.
            self.stop()

        self._stop = threading.Event()
        if url:
            self.url = url
        self._ws = websocket.WebSocketApp(
            self.url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._thread = threading.Thread(target=self._run, args=(self._ws, self._stop), daemon=True)
        self._thread.start()
        logger.info(f"WSTimeSource connecting to {self.url}")
        return self

    def stop(self) -> None:
        """Stop the background thread and close the socket."""
        self._stop.set()
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._ws = None
        self._disconnect()
        logger.info("WSTimeSource stopped")

    def _run(self, socket, stop) -> None:
        while not stop.is_set():
            try:
                socket.run_forever(ping_interval=0)
            except Exception as exc:
                logger.warning(f"WSTimeSource run_forever exited: {exc}")
            if socket is self._ws:
                self._disconnect()
            stop.wait(0.25)

    # ------------------------------------------------------------------
    # WebSocketApp callbacks (run in the background recv thread)
    # ------------------------------------------------------------------
    @property
    def v2(self) -> bool:
        return urlsplit(self.url).path.rstrip("/").endswith("/v2/game")

    def _invalidate(self) -> None:
        self._epoch += 1
        self._sample = None
        self.metrics.clear()
        self._topics = {}
        self._notify_update()

    def _disconnect(self) -> None:
        self._connected = False
        self._invalidate()

    def _on_open(self, socket: Any) -> None:
        if socket is not self._ws or self._stop.is_set():
            socket.close()
            return
        self._sequence = -1
        self._rollback = self._rate = None
        self._invalidate()
        self._connected = True
        logger.info(f"WSTimeSource connected to {self.url}")

    def _on_close(self, socket: Any, *args: Any) -> None:
        if socket is self._ws:
            self._disconnect()

    def _on_error(self, socket: Any, exc: Any) -> None:
        if socket is self._ws:
            self._disconnect()
            logger.warning(f"WSTimeSource error: {exc}")

    def _on_message(self, socket: Any, message: Any) -> None:
        if socket is not self._ws or not self._connected or self._stop.is_set():
            return
        try:
            packet = json.loads(message)
        except (ValueError, TypeError):
            return
        if not isinstance(packet, dict):
            return
        session, data = "legacy", packet
        if self.v2:
            seq = packet.get("sequence")
            if packet.get("schemaVersion") != 2 or type(seq) is not int or seq <= self._sequence:
                return
            self._sequence = seq
            kind, data = packet.get("type"), packet.get("data")
            if kind == "game.ready":
                socket.send(json.dumps({"type": "subscribe", "requestId": "arkloop-clock",
                                        "topics": {"battle": {"rateHz": 60}, "stage": {"rateHz": 2},
                                                   "stage_global": {"rateHz": 10},
                                                   "characters": {"rateHz": 10}, "enemies": {"rateHz": 10},
                                                   "deploy": {"rateHz": 5}}}))
                return
            if kind == "subscription.updated" and isinstance(data, dict):
                topics = data.get("topics")
                if isinstance(topics, dict) and isinstance(topics.get("battle"), dict):
                    self._rate = topics["battle"].get("effectiveRateHz")
                return
            if kind == "stage_global.updated" and isinstance(data, dict):
                self.metrics.add(packet.get("sessionId"), data, self._sample)
                return
            if kind in ("stage.updated", "characters.updated", "enemies.updated", "deploy.updated"):
                if isinstance(data, dict) and packet.get("sessionId"):
                    key = kind.split(".")[0]
                    now = time.monotonic()
                    if key == "stage" and self._same_stage_delta(packet["sessionId"], data, now):
                        # An identity-only refresh is not a new full snapshot.
                        # Keep the original source frame and expiry unchanged.
                        return
                    self._topics[key] = (packet["sessionId"], now, data)
                return
            if kind != "battle.updated":
                return
            session = packet.get("sessionId")
            if not isinstance(session, str) or not session:
                self._invalidate()
                return
        elif "type" in packet or not ({"frame_count", "game_time", "connected"} & packet.keys()):
            return
        clock = _clock(data, session, self.v2)
        if clock is None:
            self._invalidate()
            return
        frame, seconds = clock
        source = _current(data, "clockSource")
        paused = _current(data, "isPaused")
        old = self._sample
        now = time.monotonic()
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        sequence = _counter(meta, "clockSampleSeq")
        policy = _counter(meta, "policyGeneration")
        stamp = meta.get("sampledAt", data.get("sampledAt"))
        if type(stamp) not in (int, float) or not 0 <= stamp < math.inf:
            stamp = None
        if (old and (old.session, old.source, old.policy_generation) == (session, source, policy)
                and sequence is not None and old.clock_seq is not None and sequence <= old.clock_seq):
            # A resent WebSocket envelope cannot refresh the age of a clock sample.
            return
        if old:
            if ((session, source, policy) != (old.session, old.source, old.policy_generation)
                    or now - old.received >= 2):
                self._epoch += 1
                self.metrics.clear()
                self._topics = {}
            elif frame < old.frame:
                self._invalidate()
                self._rollback = (session, source, frame)
                return
        elif self._rollback is not None and (session, source) == self._rollback[:2] and frame < self._rollback[2]:
            self._rollback = (session, source, frame)
            return
        self._rollback = None
        scale = _current(data, "timeScale")
        speed = _current(data, "speedLevel")
        consistent = _current(data, "frameConsistent")
        play_time = _current(data, "realPlayTime") if self.v2 else None
        fields = data.get("fieldStates")
        fields = fields if isinstance(fields, dict) else {}
        play_meta = fields.get("battle.realPlayTime")
        if (not isinstance(play_meta, dict) or play_meta.get("sourceFrame") != frame
                or type(play_time) not in (int, float) or not 0 <= play_time < math.inf):
            play_time = None
        candidate = ClockSample(
            frame, seconds, session, source, paused if isinstance(paused, bool) else None,
            _current(data, "state"), now, self._epoch,
            float(scale) if type(scale) in (float, int) and 0 <= scale < math.inf else None,
            speed if type(speed) is int and speed >= 0 else None,
            consistent if isinstance(consistent, bool) else None, play_time, sequence,
            _counter(fields.get("battle.isPaused"), "changeSeq"),
            _counter(fields.get("battle.timeScale"), "changeSeq"), stamp, policy,
        )
        if (old and candidate.epoch == old.epoch and sequence is None and stamp is not None
                and candidate == replace(old, received=now)):
            return
        self._sample = candidate
        self._ever_received = True
        self._notify_update()

    def _same_stage_delta(self, session, data, received):
        stage = data.get("stage")
        sample = self._sample
        if (not sample or session != sample.session or not isinstance(stage, dict)
                or set(stage) != {"levelId"} or not stage["levelId"] or data.get("fieldStates")):
            return False
        meta = data.get("meta") or {}
        if not isinstance(meta, dict) or meta.get("collectionState") != "current":
            return False
        if meta.get("sessionId") != session or meta.get("captureSource") not in (None, sample.source):
            return False
        last = self.topic("stage", sample)
        if not last:
            return False
        original = last.get("stage") or {}
        return (original.get("levelId") == stage["levelId"]
                and type(original.get("isPractice")) is bool
                and received - self._topics["stage"][1] < 2.0)

    def topic(self, name: str, sample: ClockSample, max_age: float = 2.0):
        item = self._topics.get(name)
        if item is None or item[0] != sample.session or time.monotonic() - item[1] > max_age:
            return None
        meta = item[2].get("meta") or {}
        if (not isinstance(meta, dict) or meta.get("sessionId") not in (None, sample.session)
                or meta.get("collectionState") not in (None, "current")):
            return None
        return item[2]

    def sample(self, max_age: float = 2.0) -> ClockSample | None:
        sample = self._sample
        if self._connected and sample and time.monotonic() - sample.received < max_age:
            return sample
        return None

    def require_sample(self) -> ClockSample:
        sample = self.sample()
        if sample is None:
            raise RuntimeError("Timer 时钟断开、失效或超时，已停止操作")
        if getattr(self._binding, "epoch", sample.epoch) != sample.epoch:
            raise RuntimeError("Timer 已切换战局、来源或连接，需重新开始操作")
        return sample

    def check_bound_input(self) -> None:
        if hasattr(self._binding, "epoch"):
            self.require_sample()

    def target_sample(self, target: str) -> ClockSample:
        sample = self.require_sample()
        if self.v2 and sample.source not in (("pc",) if target == "pc" else ("guest", "host")):
            raise RuntimeError("Timer 时钟来源与游戏客户端不匹配，请检查 clockSource 发布设置")
        return sample

    @contextmanager
    def battle(self, target: str):
        """Pin a control thread to one uninterrupted clock and platform."""
        sample = self.target_sample(target)
        previous = getattr(self._binding, "epoch", None)
        self._binding.epoch = sample.epoch
        try:
            yield sample
        finally:
            if previous is None:
                del self._binding.epoch
            else:
                self._binding.epoch = previous

    def latest(self) -> Tuple[int, float, bool]:
        sample = self.sample()
        return (sample.frame, sample.seconds, True) if sample else (0, 0.0, False)

    def is_connected(self) -> bool:
        return self._connected

    @property
    def ever_received(self) -> bool:
        return self._ever_received

    def is_fresh(self, max_age: float = 2.0) -> bool:
        return self.sample(max_age) is not None

    def wait_connected(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while not self.is_fresh() and time.monotonic() < deadline:
            if self._stop.wait(0.05):
                break
        return self.is_fresh()

    def _notify_update(self) -> None:
        with self._updates:
            self._version += 1
            self._updates.notify_all()

    def wait_for_update(self, timeout: float = 0.01) -> bool:
        """Each consumer observes its own cursor. Same-frame changes count too."""
        with self._updates:
            seen = getattr(self._waiter, "seen", 0)
            changed = self._updates.wait_for(lambda: self._version != seen, timeout)
            self._waiter.seen = self._version
            return changed

    def get_game_time(self) -> int:
        return self.require_sample().frame

    def status(self) -> Dict[str, Any]:
        s = self.sample()
        return {
            "connected": self._connected, "transport_connected": self._connected,
            "mem_ok": s is not None, "url": self.url, "ever_received": self._ever_received,
            "frame_count": s.frame if s else None, "game_time": s.seconds if s else None,
            "session_id": s.session if s else None, "clock_source": s.source if s else None,
            "real_play_time": s.real_play_time if s else None,
            "paused": s.paused if s else None, "battle_state": s.state if s else None,
            "time_scale": s.time_scale if s else None, "speed_level": s.speed_level if s else None,
            "protocol": "v2" if self.v2 else "legacy", "rate_hz": self._rate,
        }


# ---------------------------------------------------------------------------
# Process-wide singleton
# ---------------------------------------------------------------------------
_singleton: Optional[WSTimeSource] = None
_singleton_lock = threading.Lock()


def get_ws_time_source() -> WSTimeSource:
    """Return (creating if needed) the process-wide WSTimeSource singleton."""
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = WSTimeSource(DEFAULT_WS_URL)
        return _singleton
