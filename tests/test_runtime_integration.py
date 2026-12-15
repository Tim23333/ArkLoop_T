"""End-to-end queue tests with real Timer decoding and an isolated desktop substitute."""
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from src import game_client, pc_client
from src.axis import live_battle
from src.desktop.game_control import GameControl
from src.logic import ws_time_source
from src.runtime import precision


class TestControlIntegration(unittest.TestCase):
    def setUp(self):
        self.ws = ws_time_source.WSTimeSource()
        self.ws._ws = Mock()
        self.ws._on_open(self.ws._ws)
        self.seq = 0
        self.frame = 1170
        self.paused = False
        self.slow = False
        self.touches = []
        self.enterContext(patch.object(ws_time_source, "_singleton", self.ws))
        self.enterContext(patch.object(game_client, "TARGET", "pc"))
        self.enterContext(patch.object(game_client, "get_handle", return_value=111))
        self.enterContext(patch("src.runtime.session.win32process.GetWindowThreadProcessId", return_value=(2, 77)))
        self.enterContext(patch("src.runtime.session.win32gui.GetForegroundWindow", return_value=222))
        self.enterContext(patch.object(pc_client, "window_gesture", side_effect=self.gesture))
        self.enterContext(patch.object(pc_client, "close_helper"))
        self.enterContext(patch.object(pc_client, "_check_exposed"))
        self.enterContext(patch.object(precision, "DEPLOY_SETTLE_SECONDS", 0))
        self.enterContext(patch.object(precision, "read_pause_icon", side_effect=lambda *a, **kw:self.paused))
        self.enterContext(patch.object(precision, "find_card", return_value=(100, 650)))
        self.enterContext(patch.object(live_battle, "find_card", return_value=(100, 650)))
        self.enterContext(patch.object(live_battle, "project", return_value=(460, 350)))
        self.control = GameControl()
        self.control.enable("touch")
        image = np.zeros((720,1280,3),np.uint8)
        self.enterContext(patch("src.desktop.game_control.geometry",return_value=(111,77,0,0,1280,720)))
        self.enterContext(patch.object(self.control, "_capture", return_value=((111,77,0,0,1280,720),image)))
        self.addCleanup(self.control.session.close)
        self.send("stage", dict(stage=dict(code="1-7", levelId="obt/main/level_main_01-07", isPractice=True)))
        self.send("deploy", dict(events=[]))
        self.tick()
        state = self.control.dispatch("battle.state")
        self.ids = dict(session_id="test-round", generation=state["generation"])

    def send(self, topic, data):
        self.seq += 1
        self.ws._on_message(self.ws._ws, json.dumps(dict(
            type=topic+".updated", schemaVersion=2, sessionId="test-round", sequence=self.seq, data=data)))

    def tick(self):
        self.send("battle", dict(connected=True, state="playing", clockSource="pc", fixedFrame=self.frame, sampledAt=self.seq,
                                 gameTime=self.frame/30, isPaused=self.paused, speedLevel=1,
                                 frameConsistent=True, timeScale=0 if self.paused else (.2 if self.slow else 1)))

    def advance(self, *args, **kwargs):
        if not self.paused:
            self.frame += 1
        self.tick()

    def gesture(self, geometry, start, end, duration, mode, check):
        check()
        self.touches.append((self.frame, start, end))
        if start == precision.PAUSE_POINT:
            if self.paused:
                self.frame += 1
            self.paused = not self.paused
        elif start == end:
            self.slow = True
        elif start == (460,350):
            self.send("deploy", dict(events=[dict(uniqueId=17, op=0, timestamp=40, opName="SPAWN",
                                                   charName="风笛",directionName="RIGHT",gridRow=3,gridCol=1)]))
        self.tick()

    def wait_job(self, job):
        end = time.monotonic()+3
        while time.monotonic()<end:
            report = self.control.dispatch("battle.commands", command_id=job["command_id"])["commands"][0]
            if report["status"] not in ("queued","running","cancelling"):
                return report
            time.sleep(.01)
        self.fail("command did not finish")

    def test_target_deploy_uses_timer_and_shares_one_writer(self):
        self.ws.wait_for_update = self.advance
        args = dict(**self.ids,request_id="a",target_frame=1200,
                    action=dict(kind="deploy", map_code="1-7", operator="风笛", tile="D2", direction="右"))
        job = self.control.dispatch("battle.submit", **args)
        done = self.wait_job(job)
        self.assertEqual(done["status"], "completed", done)
        self.assertEqual(done["result"]["step_frames"], [1196,1197,1198,1199,1200])
        self.assertEqual([frm for frm, _, _ in self.touches[:2]], [1190,1195])
        self.assertTrue(self.paused)
        self.assertEqual(done["result"]["event"]["opName"], "SPAWN")
        guarded = [op for op in done["result"]["operations"] if op.get("clock_guard")]
        self.assertEqual(len(guarded), 11)
        self.assertEqual(done["result"]["settle_samples"], 6)
        self.assertIsNone(done["result"]["event_frame"])
        self.assertEqual(self.control.dispatch("battle.submit", **args)["command_id"], job["command_id"])
        self.assertEqual(sum(a!=b for _,a,b in self.touches),2)

    def test_cancel_and_stop_cannot_leave_old_queue_live(self):
        job = self.control.dispatch("battle.submit", **self.ids,request_id="b",target_frame=1800,
                                    action=dict(kind="pause"))
        with self.assertRaises(RuntimeError):
            self.control.dispatch("click", x=50, y=50)
        self.control.dispatch("stop")
        self.control.enable("touch")
        self.assertEqual(self.wait_job(job)["status"],"invalidated")
        with self.assertRaises(RuntimeError):
            self.control.dispatch("battle.submit", **self.ids,request_id="c",target_frame=1800,
                                  action=dict(kind="pause"))
        self.assertFalse(self.touches)

    def test_clock_epoch_invalidates_queued_action(self):
        job = self.control.dispatch("battle.submit", **self.ids,request_id="d",target_frame=1600,
                                    action=dict(kind="pause"))
        self.ws._on_close(self.ws._ws)
        self.assertEqual(self.wait_job(job)["status"], "invalidated")
        self.assertFalse(self.touches)

    def test_two_clock_readers_see_same_update(self):
        self.ws.wait_for_update(0)
        done = []
        def second():
            done.append(self.ws.wait_for_update(0))
        reader = threading.Thread(target=second)
        reader.start()
        reader.join(1)
        self.assertEqual(done, [True])
        self.slow = True
        self.tick()
        self.assertTrue(self.ws.wait_for_update(0))
        self.assertEqual(self.ws.sample().time_scale,.2)
        self.assertEqual(self.ws.sample().speed_level,1)
