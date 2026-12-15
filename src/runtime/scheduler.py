"""One writer per live battle. No dependencies on the desktop or playback files."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import json
import re
import threading
import time
import uuid


_ACTIONS = {
    "pause": set(), "resume": set(),
    "deploy": {"map_code", "operator", "tile", "direction"},
    "skill": {"map_code", "tile"}, "retreat": {"map_code", "tile"},
}
_PREPARE_FRAMES = 30
_MAX_PENDING = 64


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValueError(f"{name} 必须是非空短字符串")
    return value


def _integer(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} 必须是非负整数")
    return value


def _validate_action(action):
    if not isinstance(action, dict) or not isinstance(action.get("kind"), str):
        raise ValueError("缺少 action.kind")
    kind = action["kind"]
    if kind not in _ACTIONS:
        raise ValueError("不支持的战斗动作")
    required = _ACTIONS[kind]
    allowed = {"kind", "map_code"} | required
    if kind in ("pause", "deploy"):
        allowed.update(("slow_tile", "slow_operator"))
    if kind in ("skill", "retreat"):
        allowed.add("operator")
    if action.keys() - allowed or not required <= action.keys():
        raise ValueError(f"{kind} 动作参数不完整或存在未知字段")
    for key, value in action.items():
        _text(value, key)
        if key in ("tile", "slow_tile") and not re.fullmatch("[A-Z][1-9][0-9]?", value):
            raise ValueError("格子坐标应为 D3 格式")
    if "slow_tile" in action and ("map_code" not in action or "slow_operator" in action):
        raise ValueError("减速格子需要关卡编号，且不能同时指定减速干员")
    if kind == "deploy" and action["direction"] not in ("左", "右", "上", "下"):
        raise ValueError("部署方向必须是左、右、上或下")


def _binding_error(state, cmd, *, strict):
    if (not state.get("clock_valid") or state.get("state") != "playing"
            or type(state.get("frame")) is not int or state["frame"] < 0):
        return "战局已结束或时钟不可用"
    for key in ("session_id", "generation", "source"):
        if state.get(key) != cmd[key]:
            return "战局、控制代次或时钟来源已变化"
    stage = state.get("stage") or {}
    if cmd["practice_only"] and (stage.get("isPractice") is False or
                                 strict and stage.get("isPractice") is not True):
        return "未确认当前为演习"
    expected = cmd["action"].get("map_code")
    if expected and stage.get("code") and stage["code"] != expected:
        return "关卡不匹配"
    if cmd["level_id"] and stage.get("levelId") and cmd["level_id"] != stage["levelId"]:
        return "关卡已变化"
    return None


class BattleRuntime:
    """Thread-safe command queue. Only the worker calls execute(command, check, phase)."""

    def __init__(self, state, execute):
        self._state, self._execute = state, execute
        self._cv = threading.Condition()
        self._worker = None
        self._closed = False
        self._active = None
        self._commands = {}
        self._pending = {}
        self._starters = set()
        self._scope = None
        self._requests = {}
        self._events = deque(maxlen=512)
        self._slow_delays = deque(maxlen=8)
        self._seq = 0
        self._waiters = 0

    def _publish(self, job, status, *, phase=None, error=None):
        job.update(status=status, phase=phase or status, error=error, revision=job["revision"] + 1)
        self._seq += 1
        self._events.append({
            "seq": self._seq, "monotonic_ns": time.monotonic_ns(),
            **{k: job[k] for k in ("command_id", "session_id", "generation", "target_frame",
                                   "revision", "status", "phase", "error", "result")},
        })
        self._cv.notify_all()

    def wake(self):
        with self._cv:
            self._cv.notify_all()

    def busy(self):
        with self._cv:
            return bool(self._pending or self._active)

    def snapshot(self, command_id=None):
        with self._cv:
            if command_id is not None:
                jobs = [self._lookup(command_id)]
            else:
                jobs = [self._active] if self._active else []
                jobs += sorted(self._pending.values(), key=_order)
                for previous in reversed(self._commands.values()):
                    if previous is not self._active and previous["command_id"] not in self._pending:
                        jobs.append(previous)
                        if len(jobs) >= _MAX_PENDING:
                            break
            return {"commands": deepcopy(jobs), "revision": self._seq, "cursor": self._seq,
                    "active_id": self._active["command_id"] if self._active else None,
                    "busy": bool(self._active or self._pending)}

    def _lookup(self, command_id):
        if command_id not in self._commands:
            raise ValueError("指令不存在")
        return self._commands[command_id]

    def _read_events(self, cursor=0, limit=50, timeout_ms=0):
        _integer(cursor, "cursor")
        if not 1 <= _integer(limit, "limit") <= 100 or _integer(timeout_ms, "timeout_ms") > 5000:
            raise ValueError("事件分页或等待时间超出范围")
        with self._cv:
            if cursor > self._seq:
                raise ValueError("事件游标已失效，请重新读取队列")
            if timeout_ms and cursor == self._seq:
                if self._waiters >= 3:
                    raise RuntimeError("等待事件的客户端过多")
                self._waiters += 1
                try:
                    self._cv.wait_for(lambda: self._closed or self._seq > cursor, timeout_ms / 1000)
                finally:
                    self._waiters -= 1
            rows = [e for e in self._events if e["seq"] > cursor][:limit]
            return {"events": deepcopy(rows), "cursor": rows[-1]["seq"] if rows else cursor,
                    "truncated": bool(rows and rows[0]["seq"] > cursor + 1)}

    def dispatch(self, command, **kwargs):
        if command == "battle.commands":
            return self.snapshot(**kwargs)
        if command == "battle.events":
            return self._read_events(**kwargs)
        if command not in ("battle.submit", "battle.run_until", "battle.cancel", "battle.update"):
            raise ValueError("未知战斗调度指令")
        key = tuple(_text(kwargs.get(k), k) for k in ("session_id", "generation", "request_id"))
        signature = (command, json.dumps(kwargs, sort_keys=True, allow_nan=False))
        with self._cv:
            if key in self._requests:
                old, job = self._requests[key]
                if old != signature:
                    raise ValueError("request_id 已用于其他请求")
                return deepcopy(job)
            if self._closed:
                raise RuntimeError("调度器已关闭")
            if command in ("battle.submit", "battle.run_until"):
                job = self._submit(run_until=command == "battle.run_until", **kwargs)
            else:
                job = self._edit(cancel=command == "battle.cancel", **kwargs)
            self._requests[key] = signature, job
            return deepcopy(job)

    def _submit(self, session_id, generation, request_id, *, run_until, action=None,
                target_frame=None, early_frames=0, late_frames=0, after="hold", practice_only=True,
                map_code=None, slow_tile=None, slow_operator=None, forecast=None):
        if target_frame is not None:
            _integer(target_frame, "target_frame")
        elif run_until or early_frames or late_frames:
            raise ValueError("需要目标帧")
        _integer(early_frames, "early_frames")
        _integer(late_frames, "late_frames")
        if type(practice_only) is not bool or after not in ("hold", "resume"):
            raise ValueError("无效的战局或完成策略")
        if run_until:
            if action is not None or after != "hold":
                raise ValueError("run_until 只能运行至目标后保持暂停")
            action = {"kind": "pause", "map_code": map_code, "slow_tile": slow_tile,
                      "slow_operator": slow_operator}
        elif any(v is not None for v in (map_code, slow_tile, slow_operator)):
            raise ValueError("请在 action 内指定地图和减速目标")
        if isinstance(action, dict):
            action = {k: v for k, v in action.items() if v is not None}
        _validate_action(action)
        if action["kind"] == "pause" and after != "hold":
            raise ValueError("暂停指令完成后应保持暂停")
        if target_frame is not None and action["kind"] == "resume":
            raise ValueError("恢复战斗只能立即执行")
        state = self._state()
        job = dict(command_id=uuid.uuid4().hex, session_id=session_id, generation=generation,
                   source=state.get("source"), level_id=(state.get("stage") or {}).get("levelId"),
                   request_id=request_id, action=action, target_frame=target_frame, revision=0,
                   early_frames=early_frames, late_frames=late_frames, after=after,
                   practice_only=practice_only, accepted_frame=state.get("frame"), result=None,
                   run_until=run_until)
        error = _binding_error(state, job, strict=True)
        if error:
            raise RuntimeError(error)
        reserved = next((j for j in self._pending.values() if j.get("forecast")), None)
        if reserved is not None and self._scope == (session_id, generation):
            if action["kind"] != "resume" or self._active or len(self._pending) != 1:
                raise RuntimeError("已有待执行的预测分支，请先核验或取消")
            guard = reserved["forecast"]
            if (state.get("paused") is not True or state["frame"] != guard["frame"]
                    or any(state.get(k) != guard.get(k) for k in ("pause_seq","scale_seq"))):
                raise RuntimeError("恢复前预测起点已变化，请取消后重新推演")
        if self._active and self._active.get("forecast"):
            raise RuntimeError("预测分支执行中，请等待核验")
        if forecast is not None:
            # Compare and enqueue under the same condition lock, after request deduplication.
            stage = state.get("stage") or {}
            if (not isinstance(forecast, dict) or not practice_only or after != "hold"
                    or early_frames or late_frames or run_until or target_frame is None
                    or action["kind"] not in ("deploy", "skill", "retreat")
                    or not re.fullmatch("[0-9a-f]{64}", str(forecast.get("forecast_id", "")))
                    or not forecast.get("candidate_id") or not stage.get("levelId") or not stage.get("stageId")
                    or forecast.get("level_id") != stage["levelId"] or forecast.get("stage_id") != stage["stageId"]
                    or state["frame"] != forecast.get("frame") or self._seq != forecast.get("revision")
                    or any(state.get(k) != forecast.get(k) for k in ("pause_seq", "scale_seq"))
                    or self._pending or self._active or state["frame"] > target_frame
                    or state.get("foreground") is not False or state.get("source") != "pc"
                    or state.get("paused") is not True or state.get("time_scale") != 0
                    or state.get("frame_consistent") is not True or state.get("sample_age_ms", 9999) > 650):
                raise RuntimeError("预测起点、时钟或队列发生变化，请重新推演")
            job["forecast"] = deepcopy(forecast)
        # Never evict an idempotency key inside a battle. Retire the entire
        # scope on the first confirmed admission after a session/epoch change.
        if self._scope != (session_id, generation):
            self.invalidate("战局或控制代次已变化")
            if self._active:
                raise RuntimeError("旧战局输入尚未释放")
            self._scope = session_id, generation
            self._commands.clear()
            self._requests.clear()
            self._slow_delays.clear()
        if len(self._pending) >= _MAX_PENDING:
            raise RuntimeError("已达到待执行命令上限")
        self._commands[job["command_id"]] = job
        self._enqueue(job, state["frame"])
        if run_until and job["status"] == "queued" and state.get("paused") is not False:
            self._starters.add(job["command_id"])
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="ArkLoop-Battle", daemon=True)
            self._worker.start()
        return job

    def _enqueue(self, job, frame):
        if _expired(job, frame):
            self._starters.discard(job["command_id"])
            self._pending.pop(job["command_id"], None)
            job["result"] = dict(result="missed", observed_frame=frame, frame_error=frame-job["target_frame"])
            self._publish(job, "missed", error="已超过目标帧窗口")
        else:
            self._pending[job["command_id"]] = job
            self._publish(job, "queued")

    def _edit(self, session_id, generation, request_id, *, command_id, expected_revision,
              cancel, target_frame=None):
        job = self._lookup(command_id)
        if (session_id, generation) != (job["session_id"], job["generation"]):
            raise RuntimeError("指令不属于该战局或代次")
        if _integer(expected_revision, "expected_revision") != job["revision"]:
            raise RuntimeError("指令版本已变化，请重新查询")
        if job.get("forecast") and not cancel:
            raise RuntimeError("不能直接改期预测指令，请取消后重新推演")
        if job["status"] == "running" and cancel:
            self._publish(job, "cancelling", phase=job["phase"])
        elif job["status"] != "queued":
            raise RuntimeError("指令已开始或已结束，无法修改")
        elif cancel:
            self._starters.discard(command_id)
            del self._pending[command_id]
            self._publish(job, "cancelled")
        else:
            if job["action"]["kind"] == "resume":
                raise ValueError("恢复战斗只能立即执行")
            state = self._state()
            error = _binding_error(state, job, strict=False)
            if error:
                raise RuntimeError(error)
            job["target_frame"] = _integer(target_frame, "target_frame")
            self._enqueue(job, state["frame"])
        return job

    def _discard_pending(self, reason):
        for job in self._pending.values():
            self._publish(job, "invalidated", error=reason)
        self._pending.clear()
        self._starters.clear()

    def invalidate(self, reason):
        with self._cv:
            self._discard_pending(reason)
            if self._active and self._active["status"] != "invalidated":
                self._publish(self._active, "invalidated", error=reason)

    def close(self):
        with self._cv:
            self._closed = True
            self.invalidate("运行时已关闭")
            self._cv.notify_all()

    def _next(self):
        state = self._state()
        for job in self._pending.values():
            error = _binding_error(state, job, strict=False)
            if error:
                self._discard_pending(error)
                return None
        frame = state["frame"]
        first = min(self._pending.values(), key=_order)
        target = first["target_frame"]
        if target is None:
            return first, False
        # Timing tolerances can differ. A later strict target can expire
        # before an earlier tolerant one, including a pending run_until.
        expired = next((j for j in self._pending.values() if _expired(j, frame)), None)
        if expired:
            del self._pending[expired["command_id"]]
            expired["result"] = dict(result="missed", observed_frame=frame, frame_error=frame-expired["target_frame"])
            self._publish(expired, "missed", error="已超过目标帧窗口")
            self._discard_pending("前序指令错过目标，需重新决策")
            return None

        # Partial stage messages (only levelId) are common during long waits.
        # Keep the reservation until a complete packet arrives or the window expires.
        if first["practice_only"] and (state.get("stage") or {}).get("isPractice") is not True:
            return None

        # A future ordinary command must not implicitly resume the game.
        # run_until authorizes exactly one initial resume, never another after
        # an intervening hold. Long waits belong to this queue, not the writer.
        if frame < target:
            if state.get("paused") is None:
                return None
            if not state["paused"]:
                self._starters.clear()
                if target - frame > _PREPARE_FRAMES:
                    return None
            elif frame < target - first["early_frames"]:
                starters = [j for key, j in self._pending.items() if key in self._starters]
                if not starters:
                    return None
                starter = min(starters, key=_order)
                if starter["target_frame"] == target and target - frame <= _PREPARE_FRAMES:
                    return starter, False
                return starter, True
        return first, False

    def _run(self):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or self._pending)
                if self._closed:
                    return
                try:
                    chosen = self._next()
                except Exception as exc:
                    self._discard_pending(str(exc))
                    continue
                if chosen is None:
                    self._cv.wait(.02)
                    continue
                job, resume_first = chosen
                self._active = self._pending.pop(job["command_id"])
                self._publish(job, "running", phase="resuming" if resume_first else "preparing")
                command = deepcopy(job)
                # Preserve five slow frames for pause and allow a two-frame delivery margin.
                if len(self._slow_delays) >= 2:
                    command["slow_lead"] = min(18, max(10, max(self._slow_delays) + 7))
                # The ticket keeps its run_until label. The executor only gets
                # permission to resume once, never after a subsequent manual hold.
                command["run_until"] = job["command_id"] in self._starters
                self._starters.clear()
            if resume_first:
                command.update(action={"kind": "resume"}, target_frame=None, run_until=False,
                               early_frames=0, late_frames=0, after="resume")
            self._perform(job, command, resume_first)

    def _perform(self, job, command, resume_first):
        def check():
            with self._cv:
                if job["status"] != "running":
                    raise RuntimeError(job["error"] or "已请求取消")
                error = _binding_error(self._state(), job, strict=True)
                if error:
                    self._publish(job, "invalidated", error=error)
                    raise RuntimeError(error)

        def phase(name):
            with self._cv:
                if job["status"] == "running" and job["phase"] != name:
                    self._publish(job, "running", phase=name)

        result, error = None, None
        try:
            check()
            result = self._execute(command, check, phase)
            outcome = result["result"]
            if outcome == "verified":
                status = "completed"
            elif outcome in ("early_hold", "missed", "missed_target"):
                status = "missed"
            else:
                status = "uncertain"
        except Exception as exc:
            status, error = "failed", str(exc) or type(exc).__name__

        with self._cv:
            self._active = None
            if result and job["status"] == "running":
                start = result.get("slow_trigger_frame")
                end = result.get("slow_confirmed_frame")
                if type(start) is int and type(end) is int and 0 < end-start <= 30:
                    self._slow_delays.append(end-start)
            if resume_first:
                job["resume_result"] = result
            if not resume_first or status != "completed":
                job["result"] = result
            if job["status"] == "running" and status == "completed":
                try:
                    error = _binding_error(self._state(), job, strict=False)
                except Exception as exc:
                    error = str(exc) or type(exc).__name__
                if error:
                    status = "invalidated"
            if job["status"] == "invalidated":
                status, error = "invalidated", job["error"]
            elif job["status"] == "cancelling" and (resume_first or status != "completed"):
                status, error = "cancelled", "已停止后续操作，已发送的输入不会撤销"
            elif resume_first and status == "completed":
                self._pending[job["command_id"]] = job
                self._publish(job, "queued")
                return
            self._publish(job, status, error=error)
            if status != "completed":
                self._discard_pending("前序命令未完整核验，需重新决策")


def _order(job):
    # min/sorted preserve insertion order at equal frames.
    return -1 if job["target_frame"] is None else job["target_frame"]


def _expired(job, frame):
    return job["target_frame"] is not None and frame > job["target_frame"] + job["late_frames"]
