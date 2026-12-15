"""No live PC, model pack or Timer service required."""
from __future__ import annotations

import copy
import time
import unittest

from src.runtime.decision import Decisions, context, digest, review_ticket
from src.runtime.scheduler import BattleRuntime


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(session_id="pc-practice", generation="gen.1", source="pc", input="touch",
                          enabled=True, helper=True, clock_valid=True, state="playing", foreground=False,
                          frame=100, frame_consistent=True, sample_age_ms=12, paused=True, time_scale=0,
                          characters_frame=100, enemies_frame=100, deploy_frame=100,
                          stage=dict(stageId="main_01-07", code="1-7", isPractice=True, levelId="level1"))
        self.actions = []
        self.worker = BattleRuntime(lambda: self.state.copy(), self.execute)
        self.addCleanup(self.worker.close)
        self.options = [dict(id="act",target_frame=150,action=dict(
            kind="skill",tile="D2",map_code="1-7",operator="风笛"))]
        self.prefix = dict(schema="arkloop/prefix/v1",complete=True,model=dict(map_code="1-7"), clock={}, seed=43, history=[1], frame_source="exact",
                           operator_ids={"风笛":"bpipe"}, metrics=["credits"])
        self.refresh()
        self.agent = Decisions(self.rpc, self.model, lambda: copy.deepcopy(self.prefix))

    def refresh(self):
        info = context(self.rpc("battle.state", {}))
        self.prefix.update(source=info["source"], level_id=info["level_id"],
                           observation_sha256=info["observation_sha256"], start_frame=info["frame"])

    def rpc(self, command, args):
        if command == "battle.state":
            return {**self.state, **self.worker.snapshot()}
        if command == "battle.metrics":
            return dict(samples=[dict(frame=152,frame_source="exact",values=dict(credits=4, kills=3))])
        return self.worker.dispatch(command, **args)

    def execute(self, command, check, phase):
        self.actions.append(command)
        return dict(result="verified", confirmed_frame=self.state["frame"], event=dict(opName="SKILL"),
                    slow_trigger_frame=self.state["frame"]-10, slow_confirmed_frame=self.state["frame"]-2)

    def model(self, op, **kwargs):
        if op == "check":
            return {"status":"current"}
        if op == "replan":
            return dict(forecast=self.model("predict",request=kwargs["request"]),
                        start_check=dict(status="matched_sample"))
        if op == "compare":
            self.assertEqual(kwargs["samples"][0]["values"], {"credits":4})
            return {"status":"diverged"}
        request = kwargs["request"]
        self.assertEqual(request["candidates"][0]["action"]["operator"], "bpipe")
        return dict(forecast_id=digest(request),request_sha256=digest(request),source=request["source"],
                    start_frame=request["start_frame"],start_state_digest="abc",
                    valid_until_frame=request["start_frame"], model=request["model"], clock=request["clock"],
                    results=[dict(id="act",action_frame="150",frames=[dict(tick=101,values={"kills":2})])])

    def wait(self, job):
        end = time.monotonic()+2
        while time.monotonic() < end:
            result = self.worker.snapshot(job["command_id"])["commands"][0]
            if result["status"] not in ("queued","running"):
                return result
            time.sleep(.005)
        self.fail("pending")

    def test_fork_commit_miss_review_replan(self):
        plan = self.agent.plan(self.options, 90)
        key = plan["forecast_id"]
        self.assertFalse(self.actions)
        job = self.agent.commit(key, "act", "submission")
        self.assertEqual(job, self.agent.commit(key, "act", "submission"))
        self.assertEqual(job["action"]["operator"], "风笛")
        with self.assertRaises(RuntimeError):
            self.agent.commit(key, "act", "another")
        with self.assertRaises(RuntimeError):
            self.worker.dispatch("battle.update", command_id=job["command_id"], expected_revision=1,
                session_id=self.state["session_id"],generation="gen.1",request_id="edit",target_frame=160)
        self.state.update(frame=152, characters_frame=152,enemies_frame=152,deploy_frame=152)
        self.worker.wake()
        self.assertEqual(self.wait(job)["status"],"missed")
        self.assertTrue(self.agent.review(key)["replan_required"])
        self.assertFalse(self.actions)
        with self.assertRaises(RuntimeError):
            self.agent.plan(self.options, 90, key)
        self.refresh()
        self.options[0]["target_frame"] = 193
        new_plan = self.agent.plan(self.options, 90, key)
        self.assertEqual(new_plan["parent"], key)
        self.assertNotEqual(new_plan["forecast_id"], key)
        self.assertFalse(self.worker.busy())
        with self.assertRaises(RuntimeError):
            self.agent.commit(key,"act","submission")

    def test_reject_fixtures_and_unaligned_topics(self):
        self.prefix["source"]["origin"]="fixture"
        with self.assertRaises(RuntimeError):
            self.agent.plan(self.options, 60)
        self.refresh()
        self.state["characters_frame"]=99
        with self.assertRaises(RuntimeError):
            self.agent.plan(self.options, 60)
        self.assertFalse(self.actions)

    def test_audit_is_not_an_executable_prefix(self):
        for key, bad in (("prediction_allowed",False), ("reconstructible",False),
                         ("frame_source","estimated"), ("complete",False), ("schema","pc17-observation")):
            with self.subTest(key=key):
                old = self.prefix.copy()
                self.prefix[key]=bad
                with self.assertRaises(RuntimeError):
                    self.agent.plan(self.options,60)
                self.prefix=old
        self.assertFalse(self.actions)

    def test_recheck_after_prediction_and_after_check(self):
        key = self.agent.plan(self.options, 90)["forecast_id"]
        def change(*args, **kwargs):
            self.state["pause_seq"]=2
            return {"status":"current"}
        self.agent.model=change
        with self.assertRaises(RuntimeError):
            self.agent.commit(key,"act","submit")
        self.assertFalse(self.worker.busy())

    def test_queue_revision_race_is_atomic(self):
        key = self.agent.plan(self.options, 90)["forecast_id"]
        def racing(command, args):
            if command == "battle.submit":
                self.worker.dispatch(command, session_id=self.state["session_id"], generation="gen.1",
                                     request_id="other",action={"kind":"pause"},target_frame=500)
            return self.rpc(command,args)
        self.agent.rpc = racing
        with self.assertRaisesRegex(RuntimeError,"队列"):
            self.agent.commit(key,"act","submit")
        self.assertEqual(len(self.worker.snapshot()["commands"]),1)

    def test_pending_branch_blocks_other_actions_and_stale_resume(self):
        plan = self.agent.plan(self.options,90)
        self.agent.commit(plan["forecast_id"],"act","choose")
        args = dict(session_id=self.state["session_id"], generation="gen.1")
        with self.assertRaisesRegex(RuntimeError, "预测分支"):
            self.worker.dispatch("battle.submit", **args, request_id="conflict", action={"kind":"pause"})
        self.state["pause_seq"] = 4
        with self.assertRaisesRegex(RuntimeError, "起点"):
            self.worker.dispatch("battle.submit", **args, request_id="resume", action={"kind":"resume"})
        self.assertFalse(self.actions)

    def test_latency_feedback_is_bounded_and_session_scoped(self):
        self.state.update(paused=False, frame=100)
        for i in range(4):
            if i==3:
                self.state["generation"]="gen.2"
            j=self.worker.dispatch("battle.submit", session_id=self.state["session_id"],
                                   generation=self.state["generation"],request_id=str(i),
                                   action={"kind":"pause"},target_frame=100)
            self.wait(j)
        self.assertEqual([a.get("slow_lead",10) for a in self.actions],[10,10,15,10])

    def test_interpolation_never_verifies_timing(self):
        event = dict(opName="SPAWN",uniqueId=1,charName="风笛",timestamp=2,gridRow=3,gridCol=1)
        result = dict(confirmed_frame=1200,event=event)
        job = dict(status="completed",target_frame=1200,action={"kind":"deploy"},result=result)
        review = review_ticket(job,[dict(event,frame=1200,frameSource="timerCacheInterpolated")])
        self.assertEqual(review["timing"], "estimated")
        self.assertFalse(review["automatic_retry"])
        self.assertEqual(review_ticket(job,[dict(event,frame=1202,frameSource="timerCacheExact")])["status"],"replan")
        self.assertIsNone(review_ticket(job,[dict(event,gridCol=4,frame=1200)])["event_frame"])
