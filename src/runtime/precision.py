"""Execution on the scheduler's single input thread. All deadlines use Timer fixedFrame."""
from __future__ import annotations

import time

from src.axis.live_battle import LiveBattle, find_card, project, skill_ready
from src.axis.playback_controller import PlaybackController, PrecisePauseError, read_pause_icon
from src.cache import OPERATOR_MAPPING
from src.config import GameRatioConfig
from src.runtime import pause_evidence as evidence
from src.logic.event_timing import timing

SLOW_LEAD = 10
PAUSE_LEAD = 5
DEPLOY_SETTLE_SECONDS = 1.7
PAUSE_POINT = tuple(round(v * size) for v, size in zip(GameRatioConfig.PAUSE_BUTTON_RATIO, (1280, 720)))


def _slow(sample):
    return sample.time_scale is not None and abs(sample.time_scale - .2) < .01


def _selected_unit(io, action):
    unit = io.unit_at(action["tile"])
    if action.get("operator") and action["operator"] != unit.get("name"):
        raise RuntimeError("目标格上的干员不符合指令")
    return unit


def _prepare_selection(io, action, image):
    """Resolve an actual operator, never tap an arbitrary point on an empty bar."""
    if action["kind"] in ("skill", "retreat"):
        unit = _selected_unit(io, action)
        return project(io.map_code, action["tile"], False), unit
    if action.get("slow_tile"):
        io.unit_at(action["slow_tile"])
        return project(io.map_code, action["slow_tile"], False), None
    name = action.get("slow_operator") or action.get("operator")
    if name:
        return find_card(image, name), None

    sample = io.check()
    characters = io.ws.topic("characters", sample) or {}
    if io.map_code:
        for unit in characters.get("items", []):
            pos = unit.get("position") or {}
            if (unit.get("alive") is True and unit.get("name") in OPERATOR_MAPPING
                    and type(pos.get("row")) is int and type(pos.get("col")) is int):
                tile = chr(65 + pos["row"]) + str(pos["col"] + 1)
                return project(io.map_code, tile, False), None
    stage = io.ws.topic("stage", sample) or {}
    for member in stage.get("squad") or []:
        name = member.get("charName")
        if name in OPERATOR_MAPPING:
            try:
                return find_card(image, name), None
            except RuntimeError:
                continue
    raise RuntimeError("无可核实的减速干员，请指定 slow_tile 或 slow_operator")


class _Precision:
    def __init__(self, io, command, phase):
        self.io = io
        self.phase = phase
        self.command = command
        self.action = command["action"]
        self.kind = self.action["kind"]
        self.slow_lead = command.get("slow_lead", SLOW_LEAD)
        self.target = command["target_frame"]
        self.first = self.target - command.get("early_frames", 0)
        self.last = self.target + command.get("late_frames", 0)
        self.selected = None
        self.slowed = False
        self.guard = None
        self.report = dict(target_frame=self.target, slow_lead=self.slow_lead, operations=io.operations, step_frames=[],
                           slow_trigger_frame=None, slow_confirmed_frame=None, pause_trigger_frame=None)

    def sample(self):
        sample = self.io.check()
        budget = .65 if sample.paused is True else .3
        if sample.frame_consistent is False or time.monotonic() - sample.received > budget:
            raise RuntimeError("定帧需要新鲜且一致的 Timer 时钟")
        return sample

    def tick(self):
        # New frames, stop requests and rescheduling all have bounded wake latency.
        self.io.ws.wait_for_update(.008)
        return self.sample()

    def hud(self):
        return read_pause_icon(self.io.frame(), fast=True)

    def tap(self, point):
        self.io.gesture(point, duration=30, settle=0, fast=True)

    def clock_tap(self, sample):
        # Only paired 0.2x toggles can skip a screen read. A missing signal
        # requires visual verification, never an inferred pause state.
        if not self.slowed or sample.frame_consistent is not True:
            return False
        if not ((sample.paused is True and sample.time_scale == 0)
                or (sample.paused is False and _slow(sample))):
            return False
        return self.io.timer_toggle(PAUSE_POINT, sample)

    def await_pause(self, before):
        """A single toggle. Do not retry it if the HUD and Timer disagree."""
        deadline = time.monotonic() + .9
        while time.monotonic() < deadline:
            # After an input, a partially populated or delayed Timer packet
            # is not authorization for a new toggle. Wait for fresh evidence.
            now = self.io.check()
            if (now.received > before.received and now.paused is True
                    and now.frame_consistent is not False and time.monotonic()-now.received < .65
                    and ((self.slowed and now.frame < self.first and now.time_scale == 0
                          and now.frame_consistent is True) or self.hud())):
                confirmed = self.sample()
                if evidence.paused(now) and evidence.difference(now, confirmed) is None:
                    return confirmed
            self.io.ws.wait_for_update(.008)
        raise PrecisePauseError("暂停图标与 Timer 未同时确认，未重复切换")

    def resume(self, paused, *, pulse=False):
        self.phase("resuming")
        if not (pulse and self.clock_tap(paused)):
            visible = self.hud()
            current = self.sample()
            if not visible or evidence.difference(paused, current):
                raise PrecisePauseError("恢复前暂停状态变化")
            self.tap(PAUSE_POINT)
        deadline = time.monotonic() + .9
        while time.monotonic() < deadline:
            now = self.io.check()
            if now.frame_consistent is False or time.monotonic()-now.received > .3:
                self.io.ws.wait_for_update(.008)
                continue
            # While slowed one tick can last ~167 ms. Start the next guarded
            # pause as soon as Timer sees the resumed 0.2× state, even if the
            # counter has not advanced yet. The paired pause checks progress.
            if pulse and now.received > paused.received and now.paused is False and _slow(now):
                return now
            if now.frame > paused.frame and now.paused is False:
                return now
            self.io.ws.wait_for_update(.008)
        raise PrecisePauseError("恢复后未确认帧推进，未重复切换")

    def note_slow(self, sample):
        if sample.paused is False and _slow(sample) and not self.slowed:
            if self.report["slow_confirmed_frame"] is None:
                self.report["slow_confirmed_frame"] = sample.frame
            self.slowed = True

    def pause(self, now):
        self.phase("pausing")
        if now.paused is True:
            raise PrecisePauseError("发现意外暂停，未执行切换")
        before = self.sample()
        if before.paused is not False:
            raise PrecisePauseError("Timer 未确认正在运行，未执行切换")
        if not _slow(before):
            self.slowed = False
        self.note_slow(before)
        if self.report["pause_trigger_frame"] is None:
            self.report["pause_trigger_frame"] = before.frame
            self.report["clock_evidence"] = {"trigger": evidence.snapshot(before)}
        if not self.clock_tap(before):
            if self.hud() or self.sample().paused is not False:
                raise PrecisePauseError("发现意外暂停，未执行切换")
            self.tap(PAUSE_POINT)
        return self.await_pause(before)

    def approach(self, now):
        """Preselect at T-10 or earlier from recent measured latency. At T-5 pause even if slowdown was never confirmed."""
        point = unit = None
        if now.frame < self.target - PAUSE_LEAD and not _slow(now):
            point, unit = _prepare_selection(self.io, self.action, self.io.frame())
        self.phase("waiting_slow")
        now = self.sample()
        progress, last_frame = time.monotonic(), now.frame

        def advance():
            nonlocal progress, last_frame
            sample = self.tick()
            if sample.frame != last_frame:
                progress, last_frame = time.monotonic(), sample.frame
            if time.monotonic() - progress > 1.0:
                raise PrecisePauseError("等待目标帧时 Timer 未推进")
            return sample

        while now.frame < self.target - self.slow_lead:
            if now.paused is True:
                raise PrecisePauseError("等待减速时游戏意外暂停")
            now = advance()

        if point and not _slow(now) and now.frame < self.target - PAUSE_LEAD:
            self.phase("selecting")
            if now.paused is not False:
                raise PrecisePauseError("预选前未确认正在运行")
            self.report["slow_trigger_frame"] = now.frame
            self.tap(point)
            self.selected = unit
            now = self.sample()

        self.phase("slowing")
        while True:
            self.note_slow(now)
            if now.frame >= self.target - PAUSE_LEAD:
                break
            if now.paused is True:
                raise PrecisePauseError("减速期间游戏意外暂停")
            now = advance()
        if not _slow(now):
            self.slowed = False
        return self.pause(now)

    def step(self, paused):
        """Observe the delta after each pulse. Never assume a pulse advanced one tick."""
        while paused.frame < self.first:
            if not self.slowed or self.target - paused.frame > PAUSE_LEAD:
                break
            self.phase("stepping")
            previous = paused.frame
            running = self.resume(paused, pulse=True)
            paused = self.pause(running)
            self.report["step_frames"].append(paused.frame)
            if paused.frame <= previous:
                break
            if not _slow(running):
                self.slowed = False
        return paused

    def settle_deploy(self, paused):
        """Let selection and pause transitions settle without sending input or reading images."""
        self.phase("settling")
        started = time.monotonic()
        last = paused
        count = 0
        record = self.report.setdefault("clock_evidence", {})
        while time.monotonic() - started < 4:
            self.io.ws.wait_for_update(.03)
            now = self.io.check()
            change = evidence.difference(last, now)
            if change in ("binding_changed", "frame_advanced", "frame_regressed", "sample_identity_changed"):
                record.update(code=change, before=evidence.snapshot(last), blocked=evidence.snapshot(now))
                raise PrecisePauseError("等待部署期间目标帧已变化或采样代次失效")
            stale = time.monotonic() - now.received > .35
            if change or stale:
                count = 0
            if not evidence.newer(last, now):
                continue
            last = now
            if change not in (None, "change_sequence_changed") or stale:
                continue
            count += 1
            if count >= 6 and now.received - paused.received >= DEPLOY_SETTLE_SECONDS:
                self.report.update(settle_samples=count, settle_ms=round((now.received-paused.received)*1000))
                return now
        record.update(code="pause_not_stable", before=evidence.snapshot(paused), blocked=evidence.snapshot(last))
        raise PrecisePauseError("未收到连续稳定的同帧暂停样本，未开始部署")

    def commit(self, paused):
        """No further time advancement is allowed while applying the final gesture."""
        self.io.expected_pause = paused.frame
        if self.kind == "deploy" and self.slowed:
            paused = self.settle_deploy(paused)
        self.guard = self.io.pause_guard = evidence.PauseGuard(paused, self.report)
        self.guard.verify(paused)

        def verify():
            if not self.hud():
                raise PrecisePauseError("目标帧暂停图标已变化")
            self.io.before_input()

        verify()
        name = self.action.get("operator")
        if self.kind in ("skill", "retreat"):
            if not self.slowed or self.selected is None:
                return "selection_required"
            current = _selected_unit(self.io, self.action)
            if (not current.get("id") or current.get("id") != self.selected.get("id")
                    or current.get("name") != self.selected.get("name")):
                raise RuntimeError("预选期间目标干员已变化")
            name = current.get("name")
            if self.kind == "skill" and not skill_ready(current):
                return "skill_not_ready"
        self.phase("executing")
        before = self.io.events()
        self.io.dispatch_action(self.action, verify)
        self.phase("verifying")
        verify()
        event = self.io.confirm(self.action, name, before)
        self.report["event"] = event
        frame = self.report["event_frame"] = (event or {}).get("frame")
        self.report["event_frame_source"] = (event or {}).get("frameSource")
        self.report["observed_frame"] = self.sample().frame
        self.report["timing"] = "unverified"
        if not event:
            return "input_sent"
        if timing(event) == "exact":
            self.report["timing"] = "exact"
            self.report["event_frame_error"] = frame - self.target
            if not self.first <= frame <= self.last:
                # Effect happened, but outside the deadline. Never submit it again.
                return "missed"
        elif timing(event) == "estimated":
            self.report["timing"] = "estimated"
        return "verified"

    def run(self):
        self.phase("preparing")
        self.report["requested_frame"] = self.sample().frame
        image_paused = self.hud()
        initial = self.sample()
        if initial.paused is not None and image_paused != initial.paused:
            raise PrecisePauseError("画面暂停状态与 Timer 不一致")
        if initial.frame > self.last:
            return dict(self.report, result="missed", observed_frame=initial.frame,
                        frame_error=initial.frame-self.target, paused=image_paused)
        if image_paused:
            if not evidence.paused(initial):
                initial = self.await_pause(initial)
            if initial.frame < self.first and self.command.get("run_until"):
                paused = self.approach(self.resume(initial))
            else:
                paused = initial
        else:
            paused = self.approach(initial)
        paused = self.step(paused)
        self.report.update(confirmed_frame=paused.frame, paused_frame=paused.frame,
                           frame_error=paused.frame-self.target, paused=True)
        record = self.report.setdefault("clock_evidence", {})
        record["confirmed"] = evidence.snapshot(paused)
        if paused.frame < self.first:
            record["code"] = "slow_unconfirmed" if not self.slowed else "step_stalled"
            return dict(self.report, result="early_hold", reason=record["code"])
        if paused.frame > self.last:
            record["code"] = "target_passed"
            return dict(self.report, result="missed", reason=record["code"])
        self.report["result"] = "verified" if self.kind == "pause" else self.commit(paused)
        return self.report


def execute_scheduled(control, command, check, phase):
    """The caller owns one uninterrupted clock binding and the input lock."""
    action = command["action"]
    io = LiveBattle(control, command["session_id"], action.get("map_code"),
                    checkpoint=check, practice_only=command.get("practice_only", True))
    check()
    if command.get("target_frame") is None:
        phase("executing")
        report = PlaybackController().execute_bound(io, action)
    else:
        if action["kind"] not in ("pause", "deploy", "skill", "retreat"):
            raise ValueError("不支持的定帧指令")
        handler = _Precision(io, command, phase)
        try:
            report = handler.run()
        except (PrecisePauseError, RuntimeError, OSError) as exc:
            # Preserve partial steps and submitted gestures if a later read fails.
            if handler.guard is not None:
                handler.guard.follow_up(io)
                if io.operations and not handler.guard.blocked:
                    handler.guard.record.update(code="final_check_failed", before=evidence.snapshot(handler.guard.last))
            if io.operations or handler.report.get("clock_evidence", {}).get("code"):
                return dict(handler.report, result="needs_observation", reason=str(exc))
            raise
    if (report["result"] == "verified" and report["paused"]
            and command.get("after") == "resume" and action["kind"] != "pause"):
        phase("resuming")
        io.expected_pause = None
        io.pause_guard = None
        resumed = PlaybackController().execute_bound(io, {"kind": "resume"})
        report["paused"] = resumed["paused"]
        report["resumed_frame"] = resumed["confirmed_frame"]
    return report
