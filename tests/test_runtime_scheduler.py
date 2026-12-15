"""Exercise the live runtime with a controllable clock. No client or transport required."""
import threading
import time
import unittest

from src.runtime.scheduler import BattleRuntime


class TestRuntimeScheduler(unittest.TestCase):
    def setUp(self):
        self.state = dict(session_id="practice", generation="pc.12", source="pc",
                          clock_valid=True, frame=100, state="playing", paused=False,
                          stage=dict(code="1-7", levelId="level_1", isPractice=True))
        self.calls = []
        self.outcome = "verified"
        self.runtime = BattleRuntime(lambda: self.state.copy(), self.execute)
        self.addCleanup(self.runtime.close)

    def execute(self, job, check, phase):
        phase("input")
        check()
        self.calls.append(job)
        if job["action"]["kind"] == "resume":
            self.state["paused"] = False
        return {"result": self.outcome, "observed_frame": self.state["frame"]}

    def submit(self, request_id="p", target=1200, action=None, *, run_until=False, **kwargs):
        if not run_until:
            kwargs["action"] = action or {"kind": "pause"}
        return self.runtime.dispatch("battle.run_until" if run_until else "battle.submit",
                                     session_id="practice", generation="pc.12",
                                     request_id=request_id, target_frame=target, **kwargs)

    def edit(self, job, request_id="e", target=None):
        args = {} if target is None else {"target_frame": target}
        return self.runtime.dispatch("battle.cancel" if target is None else "battle.update",
                                     session_id="practice", generation="pc.12", request_id=request_id,
                                     command_id=job["command_id"], expected_revision=job["revision"], **args)

    def status(self, job):
        return self.runtime.snapshot(job["command_id"])["commands"][0]

    def wait(self, job, status):
        deadline = time.monotonic() + 2
        while True:
            cursor = self.runtime.snapshot()["cursor"]
            row = self.status(job)
            if row["status"] == status:
                return row
            if time.monotonic() >= deadline:
                self.fail((status, row))
            self.runtime.dispatch("battle.events", cursor=cursor, timeout_ms=100)

    def advance(self, frame, **state):
        self.state.update(frame=frame, **state)
        self.runtime.wake()

    def test_reorder_change_cancel_and_conflicting_request(self):
        later = self.submit()
        self.assertEqual(later, self.submit())
        with self.assertRaises(ValueError):
            self.submit(target=800)
        earlier = self.submit("early", 700)
        self.assertEqual(self.runtime.snapshot()["commands"], [earlier, later])
        updated = self.edit(later, target=500)
        self.assertEqual(updated, self.edit(later, target=500))
        self.assertEqual(self.submit()["target_frame"], 500)
        with self.assertRaises(RuntimeError):
            self.edit(later, "stale")
        self.assertEqual(self.edit(earlier, "cancel")["status"], "cancelled")
        self.advance(470)
        self.wait(updated, "completed")
        self.assertEqual([cmd["target_frame"] for cmd in self.calls], [500])
        self.assertFalse(self.runtime.busy())

    def test_run_until_resumes_once_then_requeues_and_accepts_an_earlier_job(self):
        self.state.update(paused=True)
        run = self.submit(run_until=True, map_code="1-7", slow_tile="D3")
        self.wait_for_resume(run)
        updated = self.edit(self.status(run), target=1100)
        other = self.submit("early", 500)
        self.advance(475)
        self.wait(other, "completed")
        self.advance(1075)
        self.wait(updated, "completed")
        self.assertEqual([c["action"]["kind"] for c in self.calls], ["resume", "pause", "pause"])
        self.assertEqual(self.calls[-1]["action"]["slow_tile"], "D3")
        self.assertFalse(self.calls[0]["run_until"])
        self.assertFalse(self.calls[-1]["run_until"])
        self.assertTrue(self.status(updated)["run_until"])

    def wait_for_resume(self, run):
        deadline = time.monotonic() + 2
        while not self.status(run).get("resume_result"):
            if time.monotonic() >= deadline:
                self.fail(self.status(run))
            self.runtime.dispatch("battle.events", cursor=self.runtime.snapshot()["cursor"], timeout_ms=50)

    def test_ordinary_future_never_unpauses_and_immediate_resume_can_pass_it(self):
        self.state.update(paused=True)
        first = self.submit(target=120)
        second = self.submit("resume", None, {"kind": "resume"})
        self.wait(second, "completed")
        self.wait(first, "completed")
        self.assertEqual([c["action"]["kind"] for c in self.calls], ["resume", "pause"])

    def test_late_window_no_equality_trigger(self):
        self.assertEqual(self.submit("past", 99)["status"], "missed")
        job = self.submit("flexible", 1200, late_frames=2)
        self.advance(1201)
        self.wait(job, "completed")
        other = self.submit("exact", 1500)
        self.advance(1501)
        self.wait(other, "missed")
        self.assertEqual(len(self.calls), 1)

    def test_same_frame_fifo_and_no_followup_on_unconfirmed_effect(self):
        for name in ("first", "second"):
            job = self.submit(name, 834)
        self.advance(834, paused=True)
        self.wait(job, "completed")
        self.assertEqual([j["request_id"] for j in self.calls], ["first", "second"])
        self.outcome = "input_sent"
        fail = self.submit("third", 950)
        blocked = self.submit("fourth", 950)
        self.advance(950, paused=True)
        self.wait(fail, "uncertain")
        self.wait(blocked, "invalidated")
        self.assertEqual(len(self.calls), 3)

    def test_invalidation_on_change_of_clock_stage_or_session(self):
        for n, fault in enumerate(({"clock_valid": False}, {"session_id": "new"}, {"generation": "pc.13"},
                                   {"state": "finished"}, {"source": "guest"},
                                   {"stage": {"code": "1-7", "isPractice": False}},
                                   {"stage": {"code": "1-7", "levelId": "level_2", "isPractice": True}})):
            with self.subTest(fault=fault):
                old = self.state.copy()
                job = self.submit(str(n))
                self.advance(1190, **fault)
                self.wait(job, "invalidated")
                self.state = old
        self.assertEqual(self.calls, [])

    def test_running_cancel_and_queue_read_during_input(self):
        started = threading.Event()
        release = threading.Event()

        def block(command, check, phase):
            phase("selecting")
            started.set()
            release.wait(2)
            check()
            self.fail("should stop on cancellation")

        self.runtime._execute = block
        job = self.submit(target=None)
        self.assertTrue(started.wait(2))
        running = self.status(job)
        self.assertEqual((running["phase"], running["status"]), ("selecting", "running"))
        self.assertEqual(self.edit(running)["status"], "cancelling")
        release.set()
        self.wait(job, "cancelled")
        self.assertFalse(self.runtime.busy())

    def test_invalid_or_unsafe_request_never_triggers_input(self):
        for params in (dict(target=True), dict(target=-1), dict(target=100, late_frames=-1),
                       dict(action={"kind": "unknown"}), dict(action={"kind": "resume"}),
                       dict(action={"kind": "deploy", "tile": "D3"}),
                       dict(action={"kind": "pause", "slow_tile": "D3"}),
                       dict(action={"kind": "skill", "tile": "D2", "map_code": "0-1"}),
                       dict(action={"kind": "retreat", "tile": "D2", "map_code": "1-7", "evil": 1})):
            with self.subTest(params=params), self.assertRaises((ValueError, RuntimeError)):
                self.submit(**params)
        self.state["stage"] = {"levelId": "level_1"}
        with self.assertRaises(RuntimeError):
            self.submit()
        self.assertFalse(self.runtime.busy())

    def test_event_cursor_and_immutable_read(self):
        job = self.submit()
        job["action"]["kind"] = "bad"
        self.assertEqual(self.status(job)["action"]["kind"], "pause")
        self.edit(job)
        page = self.runtime.dispatch("battle.events", limit=1)
        self.assertEqual(page["events"][0]["status"], "queued")
        new = self.runtime.dispatch("battle.events", cursor=page["cursor"])
        self.assertEqual([event["status"] for event in new["events"]], ["cancelled"])
        self.assertFalse(new["truncated"])
        self.assertEqual(self.runtime.dispatch("battle.events", cursor=new["cursor"])["events"], [])
        with self.assertRaises(ValueError):
            self.runtime.dispatch("battle.events", timeout_ms=5001)

    def test_close_fences_new_writes_and_replay(self):
        job = self.submit()
        self.runtime.close()
        self.assertEqual(self.submit()["status"], "invalidated")
        with self.assertRaises(RuntimeError):
            self.submit("new")
        self.assertEqual(self.status(job)["status"], "invalidated")
        self.assertFalse(self.runtime.busy())

    def test_partial_stage_keeps_a_long_reservation_until_reconfirmed(self):
        job = self.submit()
        self.advance(1170, stage={"levelId": "level_1"})
        time.sleep(.05)
        self.assertEqual(self.status(job)["status"], "queued")
        self.assertEqual(self.calls, [])
        self.advance(1171, stage={"code": "1-7", "levelId": "level_1", "isPractice": True})
        self.wait(job, "completed")

    def test_resume_with_delayed_image_blocks_dependents(self):
        self.state.update(paused=True)
        self.outcome = "timer_verified"
        first = self.submit("deploy", 600)
        run = self.submit(run_until=True)
        uncertain = self.wait(run, "uncertain")
        self.assertEqual(uncertain["resume_result"]["result"], "timer_verified")
        self.wait(first, "invalidated")
        self.assertEqual([c["action"]["kind"] for c in self.calls], ["resume"])

    def test_run_until_never_restarts_after_an_intervening_hold(self):
        run = self.submit(run_until=True)
        self.advance(1190, paused=True)
        time.sleep(.05)
        self.assertEqual(self.status(run)["status"], "queued")
        self.assertEqual(self.calls, [])

    def test_simultaneous_retries_have_one_writer_and_one_result(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.submit(target=None), range(32)))
        self.assertEqual(len({row["command_id"] for row in results}), 1)
        done = self.wait(results[0], "completed")
        self.assertEqual(self.submit(target=None), done)
        self.assertEqual(len(self.calls), 1)

    def test_last_revision_wins_across_conflicting_edits_and_ids(self):
        job = self.submit()
        other = self.submit("other", 1250)
        updated = self.edit(job, "mod", 900)
        self.assertEqual(updated, self.edit(job, "mod", 900))
        with self.assertRaises(ValueError):
            self.edit(job, "mod", 901)
        with self.assertRaises(ValueError):
            self.edit(other, "mod", 900)
        with self.assertRaises(RuntimeError):
            self.edit(job, "mod-new", 950)
        self.assertEqual(self.status(job), updated)

    def test_scope_change_preserves_idempotency_only_in_current_battle(self):
        old = self.submit()
        self.state.update(generation="pc.13")
        self.advance(109)
        self.wait(old, "invalidated")
        new = self.runtime.dispatch("battle.submit", session_id="practice", generation="pc.13",
                                    request_id="p", action={"kind": "pause"}, target_frame=800)
        self.assertNotEqual(new["command_id"], old["command_id"])
        self.assertEqual(self.runtime.snapshot()["commands"], [new])
        with self.assertRaises(RuntimeError):
            self.submit()

    def test_event_paging_after_ring_rollover(self):
        for i in range(520):
            self.submit(str(i), 10)
        events = self.runtime.dispatch("battle.events", cursor=0, limit=2)
        self.assertTrue(events["truncated"])
        page = self.runtime.dispatch("battle.events", cursor=events["cursor"], limit=2)
        self.assertEqual(page["cursor"], events["cursor"]+2)
        self.assertFalse(page["truncated"])
        self.assertLessEqual(len(self.runtime.snapshot()["commands"]), 64)
        self.assertEqual(self.submit("0", 10)["status"], "missed")

    def test_limit_waiters_without_holding_writer_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as pool:
            waits = [pool.submit(self.runtime.dispatch, "battle.events", timeout_ms=2000) for _ in range(3)]
            end = time.monotonic() + 1
            while self.runtime._waiters < 3 and time.monotonic() < end:
                time.sleep(.001)
            self.assertEqual(self.runtime._waiters, 3)
            with self.assertRaises(RuntimeError):
                self.runtime.dispatch("battle.events", timeout_ms=100)
            job = self.submit()
            for wait in waits:
                page = wait.result(timeout=.5)
                self.assertEqual(page["events"][0]["command_id"], job["command_id"])

    def test_running_task_is_invalidated_if_epoch_changes_before_receipt(self):
        def execute(command, check, phase):
            self.state["generation"] = "another"
            return {"result": "verified"}

        self.runtime._execute = execute
        task = self.submit(target=None)
        self.wait(task, "invalidated")

    def test_tolerance_is_not_a_reason_to_capture_the_writer_early(self):
        job = self.submit("later", 730, early_frames=650)
        now = self.submit("now", None)
        self.wait(now, "completed")
        self.assertEqual([c["request_id"] for c in self.calls], ["now"])
        self.assertEqual(self.status(job)["status"], "queued")

    def test_earlier_tolerant_target_does_not_hide_a_later_expired_run_until(self):
        self.state.update(paused=None)
        earlier = self.submit("earlier", 700, late_frames=100)
        strict = self.submit("strict", 710, run_until=True)
        self.advance(711, paused=True)
        self.wait(strict, "missed")
        self.wait(earlier, "invalidated")
        self.assertEqual(self.calls, [])
