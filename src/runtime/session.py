"""Bind the per-desktop scheduler to a Timer epoch and a single game window."""
from __future__ import annotations

import time
import uuid

import win32gui
import win32process

from src import game_client
from src.logic.ws_time_source import get_ws_time_source

READS = frozenset({"battle.metrics", "battle.state", "battle.commands", "battle.events"})
WRITES = frozenset({"battle.submit", "battle.run_until", "battle.update", "battle.cancel"})


class ControlSession:
    """The desktop owns one instance. MCP stdio restarts leave command state intact."""

    def __init__(self, control):
        self.control = control
        self._token = uuid.uuid4().hex
        self._runtime = None

    def invalidate(self, reason):
        self._token = uuid.uuid4().hex
        if self._runtime is not None:
            self._runtime.invalidate(reason)

    def close(self):
        if self._runtime is not None:
            self._runtime.close()

    def busy(self):
        return self._runtime is not None and self._runtime.busy()

    def clock(self):
        """Lightweight scheduler callback. Never take the input lock, print a window or encode JPEG."""
        ws = get_ws_time_source()
        client = game_client.TARGET
        sample = ws.sample()
        state = dict(clock_valid=False, generation=None, frame=None, session_id=None,
                     state=None, paused=None, stage=None, foreground=None)
        if not ws.v2 or not sample:
            return state
        if sample.source not in (("pc",) if client == "pc" else ("guest", "host")):
            return state
        try:
            hwnd = game_client.get_handle()
            if not hwnd:
                return state
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            parent = hwnd if client == "pc" else game_client.get_parent_handle()
        except (RuntimeError, OSError, win32gui.error):
            return state
        stage = (ws.topic("stage", sample) or {}).get("stage")
        state.update(
            session_id=sample.session, generation=f"{self._token}.{sample.epoch}.{client}.{pid}.{hwnd}",
            frame=sample.frame, seconds=sample.seconds, state=sample.state, source=sample.source,
            real_play_time=sample.real_play_time, clock_seq=sample.clock_seq,
            pause_seq=sample.pause_seq, scale_seq=sample.scale_seq,
            paused=sample.paused, time_scale=sample.time_scale, speed_level=sample.speed_level,
            frame_consistent=sample.frame_consistent, sample_age_ms=round((time.monotonic()-sample.received)*1000, 2),
            stage=stage, foreground=win32gui.GetForegroundWindow() == parent,
            clock_valid=True,
        )
        return state

    def state(self):
        from src.axis.live_battle import snapshot
        status = self.control.status()
        clock = self.clock()
        details = snapshot() if clock["clock_valid"] else {}
        if (details.get("session_id") != clock["session_id"] or not clock["clock_valid"]
                or details.get("source") != clock.get("source")):
            details = {}
        queue = dict(commands=[], revision=0, events=[], cursor=0, active_id=None)
        if self._runtime is not None:
            queue = self._runtime.snapshot()
            recent = self._runtime.dispatch("battle.events", cursor=max(0, queue["cursor"]-20), limit=20)
            queue["events"] = recent["events"]
        return {**details, **clock, **queue, **status,
                "battle_events": details.get("events", []),
                "manual_busy": self.control.manual_busy(),
                "queue_busy": queue.get("busy", False)}

    def dispatch(self, name, **args):
        if name == "battle.state":
            return self.state()
        if name == "battle.metrics":
            ws = get_ws_time_source()
            clock = self.clock()
            sample = ws.sample()
            if (not sample or not clock["clock_valid"] or args.get("session_id") != clock["session_id"]
                    or args.get("generation") != clock["generation"] or sample.session != clock["session_id"]):
                raise RuntimeError("战局变化，不能跨代次读取观测")
            after = args.get("after_frame", -1)
            if type(after) is not int or after < -1:
                raise ValueError("无效的观测起点")
            rows = ws.metrics.samples(sample, after)
            if self.clock()["generation"] != clock["generation"]:
                raise RuntimeError("观测期间战局变化")
            return dict(session_id=sample.session, generation=clock["generation"], samples=rows)
        if name not in READS | WRITES:
            raise ValueError("未知调度命令")
        control = self.control
        # Only admission shares the desktop ownership gate. No long poll or
        # physical input holds it, so cancellation and emergency stop stay live.
        with control.ownership:
            control._check()
            if self._runtime is None:
                from src.runtime.scheduler import BattleRuntime
                self._runtime = BattleRuntime(self.clock, self._execute)
            runtime = self._runtime
            if name in WRITES:
                if control.manual_busy():
                    raise RuntimeError("请先结束手动录制或回放")
                if name in ("battle.submit", "battle.run_until"):
                    if control.lock.locked() and not runtime.busy():
                        raise RuntimeError("当前有同步操作正在执行")
                    if game_client.TARGET == "pc" and control.mode != "touch":
                        raise RuntimeError("PC 实时调度需要启用后台触控")
                return runtime.dispatch(name, **args)
        return runtime.dispatch(name, **args)

    def _execute(self, command, check, phase):
        from src.runtime.precision import execute_scheduled
        control = self.control
        ws = get_ws_time_source()

        def checkpoint():
            control._check()
            check()
            ws.check_bound_input()
            live = self.clock()
            if (not live["clock_valid"] or live["generation"] != command["generation"]
                    or live["session_id"] != command["session_id"] or live["state"] != "playing"):
                raise RuntimeError("战局、窗口或时钟已变化")
            stage = live.get("stage") or {}
            if command["practice_only"] and stage.get("isPractice") is not True:
                raise RuntimeError("Timer 未确认当前为演习")
            if game_client.TARGET == "pc" and live["foreground"]:
                raise RuntimeError("后台触控要求方舟不在前台")

        with control.lock:
            with ws.battle(game_client.TARGET):
                checkpoint()
                if control.manual_busy():
                    raise RuntimeError("桌面正在手动操作")
                control.observation = None
                try:
                    return execute_scheduled(control, command, checkpoint, phase)
                finally:
                    control.observation = None
