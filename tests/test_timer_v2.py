import json
import unittest
from unittest.mock import Mock, patch

from src.logic.ws_time_source import WSTimeSource


class TimerTests(unittest.TestCase):
    def setUp(self):
        self.ws = WSTimeSource()
        self.socket = self.ws._ws = Mock()
        self.ws._on_open(self.socket)
        self.seq = 0

    def send(self, kind, data, session="A"):
        self.seq += 1
        self.ws._on_message(self.socket, json.dumps(dict(
            type=kind, schemaVersion=2, sessionId=session, sequence=self.seq, data=data,
        )))

    def battle(self, frame=120, session="A", **overrides):
        data = dict(connected=True, fixedFrame=frame, gameTime=4.0, clockSource="guest")
        self.send("battle.updated", {**data, **overrides}, session)

    def test_subscribe_and_initial_snapshot_before_ack(self):
        self.send("game.ready", {})
        request = json.loads(self.socket.send.call_args.args[0])
        self.assertEqual(request["topics"]["battle"], {"rateHz": 60})
        self.assertFalse(self.ws.is_fresh())
        self.battle(0, gameTime=0.0)
        self.assertEqual(self.ws.latest(), (0, 0.0, True))
        sample = self.ws.sample()
        self.send("subscription.updated", {"topics": {"battle": {"effectiveRateHz": 45}}})
        self.send("stage.updated", {"fixedFrame": 1})
        self.assertIs(self.ws.sample(), sample)
        self.assertEqual(self.ws.status()["rate_hz"], 45)

    def test_real_play_time_is_independent_current_frame_evidence(self):
        def emit(value, source=120, state="current"):
            self.battle(realPlayTime=value, fieldStates={"battle.realPlayTime": {
                "sourceFrame": source, "collectionState": state}})
            self.assertEqual(self.ws.sample().frame, 120)
            return self.ws.sample().real_play_time
        self.assertEqual(emit(1.5), 1.5)
        self.assertIsNone(emit(2.4, 119))
        self.assertIsNone(emit(2.4, state="stale"))
        self.assertIsNone(emit(False))
        self.battle()
        self.assertIsNone(self.ws.sample().real_play_time)

    def test_resend_and_same_frame_changes(self):
        self.battle(meta={"clockSampleSeq":9}, isPaused=True,
                    fieldStates={"battle.isPaused":{"collectionState":"current","changeSeq":2}})
        first = self.ws.sample()
        self.battle(meta={"clockSampleSeq":9}, isPaused=False)
        self.assertIs(self.ws.sample(),first)
        self.battle(meta={"clockSampleSeq":12},isPaused=True,
                    fieldStates={"battle.isPaused":{"collectionState":"current","changeSeq":4}})
        self.assertEqual(self.ws.sample().pause_seq,4)
        self.assertEqual(self.ws.sample().clock_seq,12)
        self.battle(meta={"clockSampleSeq":1}, session="B", isPaused=True)
        self.assertEqual(self.ws.sample().session,"B")

    def test_policy_change_invalidates_clock_and_legacy_timestamp_deduplicates(self):
        self.battle(isPaused=True,timeScale=0,meta={"sampledAt":10,"policyGeneration":1})
        old = self.ws.sample()
        self.battle(isPaused=True,timeScale=0,meta={"sampledAt":10,"policyGeneration":1})
        self.assertIs(old,self.ws.sample())
        self.battle(isPaused=True,timeScale=0,meta={"sampledAt":11,"policyGeneration":2})
        self.assertNotEqual(old.epoch,self.ws.sample().epoch)

    def test_stage_global_uses_individual_frames_and_discards_ambiguity(self):
        self.battle()
        data = dict(meta=dict(sessionId="A",collectionState="current",sourceFrame=None),
                    runtime=dict(currentCost=0, killedEnemies=1, lifePoints=10, missedEnemies=0),
                    fieldStates={"stage_global."+k:dict(collectionState="current",sourceFrame=f)
                                 for k,f in [("currentCost",120),("killedEnemies",119),("lifePoints",121)]})
        self.send("stage_global.updated",data)
        current = self.ws.sample()
        self.assertEqual(self.ws.metrics.at(current),{"credits":0})
        self.assertEqual([r["frame"] for r in self.ws.metrics.samples(current)],[119,120])
        data["runtime"]["currentCost"]=1
        self.send("stage_global.updated",data)
        self.assertEqual(self.ws.metrics.at(current),{})
        data["fieldStates"]["stage_global.killedEnemies"]["collectionState"]="stale"
        data["runtime"]["killedEnemies"]=99
        self.send("stage_global.updated",data)
        self.assertEqual(self.ws.metrics.samples(current)[0]["values"],{"kills":1})
        self.battle(121)
        self.assertEqual(self.ws.metrics.at(self.ws.sample()),{"integrity":10})
        self.battle(121,session="B")
        self.assertEqual(self.ws.metrics.samples(self.ws.sample()),[])

    def test_same_frame_pause_and_jump(self):
        for paused in (False, True, False, None):
            self.battle(isPaused=paused)
            self.assertIs(self.ws.sample().paused, paused)
        self.battle(123, meta={"latestKnownFrame": 126})
        self.assertEqual(self.ws.latest(), (123, 4.0, True))
        self.seq -= 1
        self.battle(124)
        self.assertEqual(self.ws.get_game_time(), 123)

    def test_invalid_clock_does_not_become_zero(self):
        for patch_data in ({"connected": False}, {"configured": False}, {"fixedFrame": None},
                           {"fixedFrame": False}, {"gameTime": float("nan")},
                           {"meta": {"sessionId": "B"}}, {"meta": {"collectionState": "unavailable"}},
                           {"fieldStates": {"battle.fixedFrame": {"collectionState": "historical"}}}):
            with self.subTest(patch=patch_data):
                self.battle()
                self.battle(**patch_data)
                self.assertIsNone(self.ws.status()["frame_count"])
                with self.assertRaises(RuntimeError):
                    self.ws.get_game_time()

    def test_optional_runtime_fields_can_be_missing(self):
        self.battle(453, frameConsistent=False, isPaused=True,
                    fieldStates={"battle.isPaused": {"collectionState": "unavailable"}})
        self.assertEqual(self.ws.sample().frame, 453)
        self.assertIsNone(self.ws.sample().paused)

    def test_timing_fields_respect_field_validity(self):
        self.battle(timeScale=.2, speedLevel=1, frameConsistent=True)
        self.assertAlmostEqual(self.ws.sample().time_scale, .2)
        self.assertEqual(self.ws.status()["speed_level"], 1)
        self.battle(timeScale=.2, speedLevel=True, fieldStates={"battle.timeScale": {"collectionState": "historical"}})
        self.assertIsNone(self.ws.sample().time_scale)
        self.assertIsNone(self.ws.sample().speed_level)

    def test_partial_stage_does_not_renew_the_practice_binding(self):
        self.battle()
        meta = dict(sessionId="A", captureSource="guest", collectionState="current")
        full = dict(meta=meta,stage=dict(levelId="id",isPractice=True))
        delta = dict(meta=meta,stage=dict(levelId="id"))
        self.send("stage.updated", full)
        sample = self.ws.sample()
        stamp = self.ws._topics["stage"][1]
        self.send("stage.updated", delta)
        self.assertEqual(self.ws.topic("stage",sample),full)
        self.assertEqual(self.ws._topics["stage"][1],stamp)
        with patch("src.logic.ws_time_source.time.monotonic", return_value=stamp+2.1):
            self.send("stage.updated", delta)
            self.assertEqual(self.ws.topic("stage",sample),delta)
        self.send("stage.updated", full)
        self.send("stage.updated",dict(meta=meta,stage=dict(levelId="id",isPractice=False)))
        self.assertFalse(self.ws.topic("stage",sample)["stage"]["isPractice"])
        self.send("stage.updated",dict(meta=meta,stage=dict(levelId="other")))
        self.assertNotIn("isPractice",self.ws.topic("stage",sample)["stage"])
        self.battle(clockSource="pc")
        self.assertIsNone(self.ws.topic("stage",self.ws.sample()))

    def test_epoch_and_target_guard(self):
        self.battle(clockSource="host")
        with self.assertRaises(RuntimeError):
            self.ws.target_sample("pc")
        with self.ws.battle("mumu"):
            self.battle(0, session="B", clockSource="host")
            with self.assertRaises(RuntimeError):
                self.ws.check_bound_input()
        with self.ws.battle("mumu"):
            self.battle(7, session="B", clockSource="pc")
            with self.assertRaises(RuntimeError):
                self.ws.get_game_time()
        self.assertEqual(self.ws.target_sample("pc").frame, 7)

    def test_rollback_needs_confirmation_and_changes_epoch(self):
        self.battle(900)
        with self.ws.battle("mumu"):
            self.battle(12)
            self.assertFalse(self.ws.is_fresh())
            self.battle(13)
            with self.assertRaises(RuntimeError):
                self.ws.get_game_time()
        self.assertEqual(self.ws.get_game_time(), 13)

    def test_stale_disconnect_reconnect(self):
        self.battle()
        with patch("src.logic.ws_time_source.time.monotonic", return_value=self.ws.sample().received + 3):
            self.send("ops.heartbeat", {})
            self.assertFalse(self.ws.is_fresh())
        self.ws._on_close(self.socket)
        self.assertFalse(self.ws.is_connected())
        self.ws._on_open(self.socket)
        self.seq = 0
        self.send("game.ready", {})
        self.assertFalse(self.ws.is_fresh())
        self.battle(99)
        self.assertEqual(self.ws.get_game_time(), 99)

    def test_legacy_and_v2_are_isolated(self):
        msg = json.dumps(dict(frame_count=8, game_time=0.3, connected=True))
        self.ws._on_message(self.socket, msg)
        self.assertFalse(self.ws.is_fresh())
        self.ws.url = "ws://localhost:59555"
        self.ws._on_message(self.socket, msg)
        self.send("game.ready", {})
        self.assertEqual(self.ws.latest(), (8, 0.3, True))
        self.socket.send.assert_not_called()
