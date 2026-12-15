"""Offline PC frame scheduling. Never connects to the timer or game."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.runtime import precision
from src.axis.live_battle import LiveBattle


class ClockGame:
    """Each tick publishes the next frame. A pause may travel zero or more frames."""

    def __init__(self, frame=1188, paused=False, slowdown=.2, pause_delays=(1, 1, 1, 1, 1)):
        self.frame_number = frame
        self.paused = paused
        self.speed = 1.0
        self.slowdown = slowdown
        self.pause_delays = iter(pause_delays)
        self.received = time.monotonic()
        self.expected_pause = None
        self.operations = []
        self.inputs = []
        self.effects = []
        self.ws = self
        self.hook = lambda: None
        self.jump = {}
        self.event = {"opName": "SPAWN", "frame": None}
        self.unit = {"name": "风笛", "id": "1", "sp": 40, "maxSp": 40}
        self.map_code = "1-7"

    def check(self):
        self.hook()
        return SimpleNamespace(frame=self.frame_number, paused=self.paused,
                               time_scale=0 if self.paused else self.speed,
                               frame_consistent=True, received=self.received, sampled_at=self.received)

    def wait_for_update(self, _timeout):
        if not self.paused:
            self.frame_number += self.jump.get(self.frame_number, 1)
        self.received += .001

    def frame(self):
        return self.paused

    def timer_toggle(self, point, before):
        self.gesture(point, duration=30, settle=0, fast=True)
        return True

    def gesture(self, point, *, duration, settle, fast):
        assert fast and not settle
        if point == precision.PAUSE_POINT:
            self.inputs.append(("resume" if self.paused else "pause", self.frame_number))
            if not self.paused:
                self.frame_number += next(self.pause_delays)
            self.paused = not self.paused
        else:
            self.inputs.append(("select", self.frame_number))
            self.speed = self.slowdown
        self.received += .001

    def before_input(self):
        assert self.check().frame == self.expected_pause

    def unit_at(self, _):
        return dict(self.unit)

    def events(self):
        return []

    def dispatch_action(self, action, verify):
        verify()
        self.effects.append((action["kind"], self.frame_number))

    def confirm(self, action, name, before):
        return self.event


class TestPrecision(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(precision, "DEPLOY_SETTLE_SECONDS", 0))
        self.enterContext(patch.object(precision, "read_pause_icon", side_effect=lambda image, fast: image))
        self.enterContext(patch.object(precision, "find_card", return_value=(330, 651)))
        self.enterContext(patch.object(precision, "project", return_value=(170, 210)))
        self.phases = []

    def execute(self, game, kind="deploy", **kwargs):
        action = dict(kind=kind, tile="D2", map_code="1-7")
        if kind == "deploy":
            action.update(operator="风笛", direction="右")
        if kind == "pause":
            action.update(slow_tile="D3")
        cmd = dict(action=action, session_id="demo", target_frame=1200, **kwargs)
        with patch.object(precision, "LiveBattle", return_value=game):
            return precision.execute_scheduled(None, cmd, game.hook, self.phases.append)

    def test_preselect_ten_pause_five_and_step_to_target(self):
        game = ClockGame()
        result = self.execute(game)
        self.assertEqual(game.inputs[:2], [("select", 1190), ("pause", 1195)])
        self.assertEqual(result["step_frames"], [1197, 1198, 1199, 1200])
        self.assertEqual(result["slow_confirmed_frame"], 1190)
        self.assertEqual(result["paused_frame"], 1200)
        self.assertEqual(game.effects, [("deploy", 1200)])
        self.assertEqual(result["result"], "verified")
        self.assertIsNone(result["event_frame"])
        self.assertEqual(result["timing"], "unverified")

    def test_exact_event_outside_window_stops_without_retry(self):
        game = ClockGame()
        game.event.update(frame=1202, frameSource="timerCacheExact")
        result = self.execute(game, after="resume")
        self.assertEqual(result["result"], "missed")
        self.assertEqual(result["event_frame_error"], 2)
        self.assertEqual(game.effects, [("deploy", 1200)])
        self.assertTrue(game.paused)

    def test_interpolation_does_not_certify_exact_timing(self):
        game = ClockGame()
        game.event.update(frame=1200, frameSource="timerCacheInterpolated")
        result = self.execute(game)
        self.assertEqual(result["result"], "verified")
        self.assertEqual(result["timing"], "estimated")

    def test_confirmed_slow_selection_survives_steps_for_skill_and_retreat(self):
        for kind, event in (("skill", "SKILL"), ("retreat", "WITHDRAW")):
            with self.subTest(kind=kind):
                game = ClockGame()
                game.event["opName"] = event
                result = self.execute(game, kind)
                self.assertEqual(result["event"]["opName"], event)
                self.assertEqual(game.effects, [(kind, 1200)])

    def test_stale_or_inconsistent_clock_cannot_trigger_input(self):
        for field, value in (("received", time.monotonic()-1), ("frame_consistent", False)):
            with self.subTest(field=field):
                game = ClockGame()
                sample = game.check()
                setattr(sample, field, value)
                game.check = lambda: sample
                with self.assertRaisesRegex(RuntimeError, "Timer"):
                    self.execute(game)
                self.assertFalse(game.inputs)

    def test_missing_transition_is_not_a_resume_even_if_frame_advanced(self):
        game = ClockGame(1198, True)
        game.speed = .2
        initial = game.check()
        unknown = SimpleNamespace(frame=1199, paused=None, time_scale=None,
                                  frame_consistent=True, received=initial.received + .001)
        running = SimpleNamespace(frame=1199, paused=False, time_scale=.2,
                                  frame_consistent=True, received=initial.received + .002)
        command = dict(action={"kind": "pause"}, target_frame=1200)
        handler = precision._Precision(game, command, self.phases.append)
        handler.slowed = True
        with patch.object(game, "check", side_effect=[unknown, running]):
            self.assertIs(handler.resume(initial, pulse=True), running)
        self.assertEqual(game.inputs, [("resume", 1198)])

    def test_skip_past_target_while_stepping(self):
        game = ClockGame(pause_delays=[3, 3])
        result = self.execute(game)
        self.assertEqual(result["result"], "missed")
        self.assertEqual(result["frame_error"], 1)
        self.assertTrue(game.paused)
        self.assertEqual(game.effects, [])

    def test_late_window_must_be_explicit(self):
        game = ClockGame(pause_delays=[3, 3])
        result = self.execute(game, late_frames=1)
        self.assertEqual(game.effects, [("deploy", 1201)])
        self.assertEqual(result["frame_error"], 1)

    def test_clock_jumps_across_both_boundaries(self):
        game = ClockGame(pause_delays=[1])
        game.jump = {1189: 2, 1194: 7}
        result = self.execute(game)
        self.assertEqual(game.inputs, [("select", 1191), ("pause", 1201)])
        self.assertEqual(result["result"], "missed")
        self.assertFalse(game.effects)

    def test_no_unmeasured_step_without_slow_time(self):
        game = ClockGame(slowdown=1.)
        self.assertEqual(self.execute(game)["result"], "early_hold")
        self.assertEqual(game.inputs, [("select", 1190), ("pause", 1195)])
        self.assertFalse(game.effects)

    def test_zero_advance_does_not_spin(self):
        game = ClockGame(pause_delays=[3, 0])
        result = self.execute(game)
        self.assertEqual(result["result"], "early_hold")
        self.assertEqual(result["step_frames"], [1198])
        self.assertTrue(game.paused)
        self.assertFalse(game.effects)

    def test_late_on_entry_never_toggles(self):
        game = ClockGame(1201)
        self.assertEqual(self.execute(game)["result"], "missed")
        self.assertFalse(game.inputs)

    def test_current_pause_deploys_without_resuming(self):
        game = ClockGame(1200, True)
        self.execute(game)
        self.assertFalse(game.inputs)
        self.assertEqual(game.effects, [("deploy", 1200)])

    def test_paused_future_only_run_until_resumes(self):
        game = ClockGame(paused=True)
        self.assertEqual(self.execute(game, "pause")["result"], "early_hold")
        self.assertFalse(game.inputs)
        self.assertEqual(self.execute(game, "pause", run_until=True)["paused_frame"], 1200)
        self.assertEqual(game.inputs[0][0], "resume")

    def test_full_sp_cannot_override_casting_or_not_ready(self):
        for fields in ({"ready": False}, {"ready": True, "runtime": {"casting": True}}):
            game = ClockGame()
            game.unit["skill"] = fields
            self.assertEqual(self.execute(game, "skill")["result"], "skill_not_ready")
            self.assertEqual(game.effects, [])

    def test_skill_from_plain_pause_does_not_advance(self):
        game = ClockGame(1200, True)
        self.assertEqual(self.execute(game, "skill")["result"], "selection_required")
        self.assertFalse(game.inputs or game.effects)

    def test_skill_targets_original_unit(self):
        game = ClockGame()
        def change():
            if game.frame_number >= 1198:
                game.unit["id"] = "replacement"
        game.hook = change
        with self.assertRaisesRegex(RuntimeError, "干员已变化"):
            self.execute(game, "skill")
        self.assertFalse(game.effects)

    def test_no_automatic_resume_when_effect_unknown(self):
        game = ClockGame()
        game.event = None
        self.assertEqual(self.execute(game, after="resume")["result"], "input_sent")
        self.assertEqual(len(game.effects), 1)
        self.assertTrue(game.paused)

    def test_deploy_settle_ignores_repeats_and_restarts_on_unknown(self):
        game = ClockGame(1200, True)
        paused = game.check()
        samples = []
        for i, state in enumerate([True, True, None, True, True, True, True, True, True]):
            now = game.check()
            now.received = now.sampled_at = paused.received + (i+1)*.25
            now.paused = state
            samples.extend([now, now])
        handler = precision._Precision(game, dict(action={"kind":"deploy"}, target_frame=1200),
                                       self.phases.append)
        with patch.object(game, "check", side_effect=samples), patch.object(precision, "DEPLOY_SETTLE_SECONDS", 1.7):
            handler.settle_deploy(paused)
        self.assertEqual(handler.report["settle_ms"], 2250)
        self.assertEqual(handler.report["settle_samples"], 6)
        self.assertFalse(game.inputs or game.effects)

    def test_coalesced_same_frame_flip_resets_stability_count(self):
        game = ClockGame(1200, True)
        paused = game.check()
        paused.pause_seq = 1
        samples = []
        for index in range(9):
            sample = game.check()
            sample.received = sample.sampled_at = paused.received + (index + 1)*.25
            sample.pause_seq = 1 if index < 3 else 3
            samples.append(sample)
        handler = precision._Precision(game, dict(action={"kind":"deploy"}, target_frame=1200),
                                       self.phases.append)
        with patch.object(game, "check", side_effect=samples):
            handler.settle_deploy(paused)
        self.assertEqual(handler.report["settle_ms"], 2250)
        self.assertFalse(game.inputs or game.effects)

    def test_deploy_settle_stops_on_frame_advance(self):
        game = ClockGame(1200, True)
        paused = game.check()
        game.frame_number += 1
        handler = precision._Precision(game, dict(action={"kind":"deploy"}, target_frame=1200),
                                       self.phases.append)
        with self.assertRaisesRegex(precision.PrecisePauseError, "目标帧已变化"):
            handler.settle_deploy(paused)
        self.assertFalse(game.inputs or game.effects)

    def test_cancel_before_commit(self):
        game = ClockGame()
        def cancel():
            if game.frame_number >= 1197:
                raise RuntimeError("cancelled")
        game.hook = cancel
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            self.execute(game)
        self.assertFalse(game.effects)

    def test_recheck_clock_after_screenshot_before_commit(self):
        io = LiveBattle(None, "demo", None)
        io.expected_pause = 1200
        with patch.object(io, "check", return_value=ClockGame(1201, True).check()):
            with self.assertRaisesRegex(RuntimeError, "暂停状态或目标帧"):
                io.before_input()
