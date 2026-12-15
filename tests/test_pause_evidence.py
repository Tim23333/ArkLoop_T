"""Independent clocks, same-frame flips and operation evidence. No client input."""
from dataclasses import replace
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.axis.live_battle import LiveBattle
from src.logic.event_timing import supplement, timing
from src.logic.ws_time_source import ClockSample
from src.runtime.decision import review_ticket
from src.runtime.pause_evidence import PauseGuard, newer
from src.runtime.precision import _Precision


class PauseEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.clock = ClockSample(frame=2660,seconds=88.6,session="one",source="pc",paused=True,
                                 state="playing",received=time.monotonic()-.1,epoch=2,time_scale=0,
                                 frame_consistent=True,real_play_time=99.28739929199219,
                                 clock_seq=8108,pause_seq=97,scale_seq=108,policy_generation=1)
        self.flip = replace(self.clock,received=self.clock.received+.01,paused=False,time_scale=.2,
                            clock_seq=8109,pause_seq=98,scale_seq=109)
        self.back = replace(self.clock,received=self.flip.received+.078,
                            clock_seq=8110,pause_seq=99,scale_seq=110)

    def test_same_frame_flip_is_evidence_not_permission_to_retry(self):
        report = {}
        guard = PauseGuard(self.clock,report)
        io = Mock()
        io.check.return_value = self.back
        with self.assertRaisesRegex(RuntimeError,"pause_signal_changed"):
            guard.verify(self.flip)
        guard.follow_up(io)
        evidence = report["clock_evidence"]
        self.assertEqual(evidence["classification"],"same_frame_transient")
        self.assertEqual(evidence["recovery_ms"],78)
        self.assertEqual([evidence[k]["clock_seq"] for k in ("before","blocked","after")],[8108,8109,8110])
        with self.assertRaisesRegex(RuntimeError,"禁止重试"):
            guard.verify(self.back)
        io.gesture.assert_not_called()

    def test_real_play_time_change_or_legacy_cannot_certify_transient(self):
        for after in (replace(self.back,real_play_time=100), replace(self.back,frame=2661),
                      replace(self.back,clock_seq=None),replace(self.back,epoch=3),
                      replace(self.back,pause_seq=None),replace(self.back,paused=None)):
            with self.subTest(after=after):
                report = {}
                guard = PauseGuard(self.clock,report)
                with self.assertRaises(RuntimeError):
                    guard.verify(self.flip)
                guard.follow_up(SimpleNamespace(check=lambda:after))
                self.assertNotEqual(report["clock_evidence"].get("classification"),"same_frame_transient")

    def test_even_an_unseen_intermediate_transition_stops_final_input(self):
        cases = [
            ("change_sequence_changed",self.back),
            ("clock_unknown",replace(self.clock,paused=None)),
            ("clock_unknown",replace(self.clock,time_scale=None)),
            ("clock_unknown",replace(self.clock,frame_consistent=None)),
            ("clock_unknown",replace(self.clock,real_play_time=None)),
            ("frame_advanced",replace(self.clock,frame=2661)),
            ("frame_regressed",replace(self.clock,frame=2659)),
            ("play_time_advanced",replace(self.clock,real_play_time=100)),
            ("sample_identity_changed",replace(self.clock,clock_seq=8106)),
            ("sample_identity_changed",replace(self.clock,clock_seq=None)),
            ("binding_changed",replace(self.clock,epoch=3)),
            ("binding_changed",replace(self.clock,policy_generation=2)),
            ("binding_changed",replace(self.clock,session="two")),
            ("binding_changed",replace(self.clock,source="host")),
        ]
        for code, sample in cases:
            with self.subTest(code=code):
                report = {}
                guard = PauseGuard(self.clock,report)
                with self.assertRaisesRegex(RuntimeError,code):
                    guard.verify(sample)
                self.assertEqual(report["clock_evidence"]["blocked"]["frame"],sample.frame)

    def test_duplicate_or_unidentifiable_samples_do_not_extend_stability(self):
        original = self.clock
        later = replace(original,received=original.received+.01)
        self.assertFalse(newer(original,later))
        self.assertTrue(newer(original,replace(later,clock_seq=8109)))
        old = replace(original,clock_seq=None,sampled_at=10)
        self.assertFalse(newer(old,replace(later,clock_seq=None,sampled_at=10)))
        self.assertTrue(newer(old,replace(later,clock_seq=None,sampled_at=11)))
        self.assertFalse(newer(replace(old,sampled_at=None),replace(later,clock_seq=None)))

    def test_replayed_packets_do_not_reach_six_samples(self):
        io = Mock(operations=[])
        stream = []
        for step in range(1,7):
            for delay in (0,.001):
                stream.append(replace(self.clock,clock_seq=self.clock.clock_seq+step,
                                      received=self.clock.received+step*.31+delay))
        io.check.side_effect = stream
        handler = _Precision(io,dict(action={"kind":"deploy"},target_frame=2660),lambda _:None)
        handler.settle_deploy(self.clock)
        self.assertEqual(io.check.call_count,11)
        self.assertEqual(handler.report["settle_samples"],6)
        io.gesture.assert_not_called()

    def test_live_checkpoint_blocks_even_after_stable_confirmation(self):
        report = {}
        io = LiveBattle(None,"one",None)
        io.expected_pause=2660
        io.pause_guard=PauseGuard(self.clock,report)
        with patch.object(io,"check",return_value=self.back):
            with self.assertRaisesRegex(RuntimeError,"change_sequence_changed"):
                io.before_input()
        self.assertEqual(report["clock_evidence"]["before"]["pause_seq"],97)

    def test_refuse_existing_operator_before_drag(self):
        io = LiveBattle(None,"one",None)
        io.client="pc"
        io.ws=Mock()
        io.ws.topic.return_value={"items":[dict(name="莫菲丝",alive=True)]}
        with (patch.object(io,"check",return_value=self.clock),
              patch("src.axis.live_battle.project",return_value=(400,330)),
              patch.object(io,"gesture") as gesture):
            with self.assertRaisesRegex(RuntimeError,"重复部署"):
                io.dispatch_action(dict(kind="deploy",operator="莫菲丝",tile="B3",direction="右"),Mock())
            gesture.assert_not_called()


class EventTimeTests(unittest.TestCase):
    def test_two_actions_same_frame_stay_distinct_and_interpolation_stays_estimated(self):
        base = dict(uniqueId=42,timestamp=28.33,gridRow=3,gridCol=2,frame=None)
        out = dict(base,opName="WITHDRAW",charName="极境")
        deploy = dict(base,opName="SPAWN",charName="赤刃明霄陈")
        journal = [dict(row,frame=850,frameSource="timerCacheInterpolated") for row in (out,deploy)]
        for idx,row in enumerate((out,deploy)):
            self.assertEqual(supplement(row,journal),journal[idx])
            self.assertEqual(timing(journal[idx]),"estimated")
            exact = dict(journal[idx],frameSource="timerCacheExact")
            self.assertEqual(timing(supplement(journal[idx],[exact])),"estimated")
            self.assertIs(supplement(row,[*journal,exact]),row)
            self.assertEqual(timing(exact),"exact")
        for row in (dict(out,frame=850),dict(out,frameSource="timerCacheExact"),
                    dict(out,frame=850,frameSource="futureMatch"),dict(out,frame=True,frameSource="timerCacheExact")):
            self.assertEqual(timing(row),"unknown")

    def test_missed_after_effect_is_not_a_retry(self):
        job = dict(status="missed",action={"kind":"deploy"},target_frame=2600,
                   result=dict(confirmed_frame=2600,event=dict(opName="SPAWN",frame=2601,
                               frameSource="timerCacheExact")))
        result = review_ticket(job,[])
        self.assertEqual(result["event_name"],"SPAWN")
        self.assertEqual(result["timing"],"exact")
        self.assertFalse(result["automatic_retry"])
