"""AI chooses a branch. Only the desktop scheduler may actually send input."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from threading import Lock

from src.logic.forecast_bridge import invoke_model, local_prefix
from src.runtime.scheduler import _validate_action
from src.logic.event_timing import supplement, timing


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                             allow_nan=False).encode()).hexdigest()


def binding(state):
    stage = state.get("stage") or {}
    return dict(session_id=state.get("session_id"), stage_id=stage.get("stageId"), origin="timer_v2",
                generation=state.get("generation"), plan_revision=state.get("revision"))


def context(state):
    """A compact description of the actual observation, separate from model predictions."""
    stage = state.get("stage") or {}
    frame = state.get("frame")
    missing = []
    if (not state.get("clock_valid") or state.get("frame_consistent") is not True
            or state.get("state") != "playing" or type(frame) is not int or frame <= 0
            or state.get("sample_age_ms", 9999) > 650):
        missing.append("clock")
    if not (stage.get("code") and stage.get("stageId") and stage.get("levelId")
            and stage.get("isPractice") is True):
        missing.append("practice_stage")
    if state.get("paused") is not True or state.get("time_scale") != 0:
        missing.append("pause")
    if state.get("manual_busy") or state.get("queue_busy") or state.get("busy"):
        missing.append("idle")
    if not state.get("enabled") or not state.get("helper") or state.get("source") != "pc" or state.get("foreground") is not False or state.get("input") != "touch":
        missing.append("background_touch")
    topics = {name: state.get(name+"_frame") for name in ("characters", "enemies", "deploy")}
    for name, stamp in topics.items():
        if stamp != frame or type(stamp) is not int:
            missing.append(name)
    observed = {name: state.get(name) for name in
                ("squad", "characters", "enemies", "battle_events", "source", "pause_seq", "scale_seq")}
    if state.get("metrics_frame") == frame:
        observed["metrics"] = state.get("metrics")
    return dict(source=binding(state), frame=frame, level_id=stage.get("levelId"), map_code=stage.get("code"),
                real_play_time=state.get("real_play_time"), topic_frames=topics, missing=missing,
                clock_seq=state.get("clock_seq"), pause_seq=state.get("pause_seq"), scale_seq=state.get("scale_seq"),
                observation_sha256=digest(observed))


def review_ticket(job, events):
    """Do not promote a paused clock or an interpolated event into exact action timing."""
    result = job.get("result") or {}
    action = job["action"]
    target = job.get("target_frame")
    stopped = result.get("confirmed_frame") if result.get("paused") is not False else None
    delta = stopped-target if type(stopped) is int and type(target) is int else None
    event = supplement(result.get("event") or {}, events)
    source = event.get("frameSource")
    event_frame = event.get("frame")
    match = timing(event)
    exact = match == "exact"
    status = job["status"]
    if status in ("queued", "running", "cancelling"):
        verdict = "pending"
    elif status == "missed":
        verdict = "replan"
    elif status != "completed":
        verdict = "observe"
    elif type(target) is int and (delta is None or not -job.get("early_frames", 0) <= delta <= job.get("late_frames", 0)):
        verdict = "replan"
    elif action["kind"] in ("pause", "resume"):
        verdict = "confirmed"
    elif not event:
        verdict = "observe"
    elif exact and target is not None and not target-job.get("early_frames", 0) <= event_frame <= target+job.get("late_frames", 0):
        verdict = "replan"
    else:
        verdict = "effect_observed"
    return dict(status=verdict, command_status=status, target_frame=target, paused_frame=stopped,
                frame_error=delta if delta is not None else result.get("frame_error"),
                observed_frame=result.get("observed_frame"), event_frame=event_frame, event_frame_source=source,
                event_name=event.get("opName"), timing=match,
                clock_evidence=result.get("clock_evidence"),
                reason=result.get("reason") or job.get("error"), automatic_retry=False)


def _bound(state, prefix):
    ctx = context(state)
    if ctx["missing"]:
        raise RuntimeError("当前观测尚未就绪 " + ", ".join(ctx["missing"]))
    if (prefix.get("schema") != "arkloop/prefix/v1" or prefix.get("complete") is not True
            or prefix.get("prediction_allowed", True) is not True
            or prefix.get("reconstructible", True) is not True
            or prefix.get("source") != ctx["source"] or prefix.get("level_id") != ctx["level_id"]
            or prefix["model"]["map_code"] != ctx["map_code"] or prefix["start_frame"] != ctx["frame"]
            or prefix.get("frame_source") != "exact" or prefix.get("observation_sha256") != ctx["observation_sha256"]):
        raise RuntimeError("模型重建与最新关卡、战局、帧、队列或观测不一致")
    return ctx


def _candidate(row, prefix):
    action = deepcopy(row["action"])
    if action != {"kind": "wait"}:
        _validate_action(action)
        if action["kind"] not in ("skill", "deploy", "retreat") or not action.get("operator"):
            raise ValueError("请提供可核对的干员名、格子和战斗动作")
        if action["map_code"] != prefix["model"]["map_code"]:
            raise ValueError("关卡不匹配")
        action["operator"] = prefix["operator_ids"][action["operator"]]
    return dict(id=row["id"], action=action, when=dict(target_frame=row["target_frame"], early_frames=0, late_frames=0))


class Decisions:
    """One MCP stdio connection retains one report and a single approved ticket."""
    def __init__(self, rpc, model=invoke_model, prefix=local_prefix):
        self.rpc = rpc
        self.model = model
        self.prefix = prefix
        self.lock = Lock()
        self.current = None

    def _get(self, forecast_id):
        if not self.current or self.current["report"]["forecast_id"] != forecast_id:
            raise RuntimeError("预测已替换或 MCP 已重新连接，请重新推演")
        return self.current

    def plan(self, candidates, horizon_ticks, previous=None):
        with self.lock:
            if previous is not None:
                old = self._get(previous)
                review = self._review(old)
                if review["execution"]["status"] in ("pending", "observe"):
                    raise RuntimeError("前序命令尚未核实，请先观察战局")
            state = self.rpc("battle.state", {})
            prefix = self.prefix()
            ctx = _bound(state, prefix)
            if previous is not None:
                prior = old["report"]
                if (any(ctx["source"][k] != prior["source"][k] for k in ("session_id", "generation", "stage_id"))
                        or ctx["source"]["plan_revision"] <= prior["source"]["plan_revision"]
                        or ctx["frame"] < prior["start_frame"]
                        or any(prefix[k] != old["prefix"][k] for k in ("level_id", "model", "clock", "seed", "operator_ids"))
                        or prefix["history"][:len(old["prefix"]["history"])] != old["prefix"]["history"]):
                    raise RuntimeError("不能跨战局或沿用旧起点重新推演")
            request = {k: prefix[k] for k in ("model", "clock", "start_frame", "frame_source", "seed", "history")}
            request.update(schema="ark-emulator/forecast-request/v1", source=ctx["source"],
                           valid_until_frame=ctx["frame"], horizon_ticks=horizon_ticks,
                           candidates=[_candidate(c, prefix) for c in candidates])
            start_check = None
            if previous is not None and review["comparison"]["status"] == "diverged":
                revised = self.model("replan", request=request, report=prior,
                                     candidate_id=old["chosen"], samples=old["comparison_samples"])
                start_check = revised["start_check"]
                if start_check["status"] != "matched_sample":
                    raise RuntimeError("新起点缺少精确样本或重建与实测不符，禁止下发")
                report = revised["forecast"]
            else:
                report = self.model("predict", request=request)
            if (report["source"] != ctx["source"] or report["request_sha256"] != digest(request)
                    or report["model"] != prefix["model"] or report["clock"] != prefix["clock"]
                    or report["start_frame"] != ctx["frame"]):
                raise RuntimeError("预测结果不属于当前输入")
            _bound(self.rpc("battle.state", {}), prefix)
            self.current = dict(report=report, prefix=prefix, candidates=deepcopy(candidates), ticket=None)
            options = []
            for branch in report["results"]:
                final = branch["frames"][-1]
                options.append(dict(id=branch["id"], action_frame=branch["action_frame"], end_tick=final["tick"],
                                    values={k:v for k,v in final["values"].items() if k != "events"}))
            return dict(forecast_id=report["forecast_id"], source=report["source"], parent=previous,
                        start_frame=report["start_frame"], valid_until_frame=report["valid_until_frame"],
                        options=options, start_check=start_check, client_verified=False, origin="simulation")

    def commit(self, forecast_id, candidate_id, request_id):
        with self.lock:
            plan = self._get(forecast_id)
            if plan["ticket"]:
                if (candidate_id, request_id) != (plan["chosen"], plan["ticket"]["request_id"]):
                    raise RuntimeError("本轮已下发，请先核验并重新推演")
                return self.rpc("battle.commands", {"command_id":plan["ticket"]["command_id"]})["commands"][0]
            report = plan["report"]
            row = next((r for r in plan["candidates"] if r["id"] == candidate_id), None)
            if not row or row["action"]["kind"] == "wait":
                raise ValueError("请选择可执行分支，等待分支不会下发输入")
            prefix = self.prefix()
            if digest(prefix) != digest(plan["prefix"]):
                raise RuntimeError("模型起点已更新，请重新推演")
            ctx = _bound(self.rpc("battle.state", {}), prefix)
            check = dict(schema="ark-emulator/forecast-context/v1", source=ctx["source"],
                         model=prefix["model"], clock=prefix["clock"], frame=ctx["frame"],
                         clock_valid=True, frame_source="exact", forecast_id=forecast_id,
                         start_state_digest=report["start_state_digest"])
            if self.model("check", report=report, context=check)["status"] != "current":
                raise RuntimeError("预测已失效")
            _bound(self.rpc("battle.state", {}), prefix)
            source = ctx["source"]
            guard = dict(forecast_id=forecast_id, candidate_id=candidate_id, frame=ctx["frame"],
                         revision=source["plan_revision"], stage_id=source["stage_id"], level_id=ctx["level_id"],
                         pause_seq=ctx["pause_seq"], scale_seq=ctx["scale_seq"])
            job = self.rpc("battle.submit", dict(session_id=source["session_id"], generation=source["generation"],
                           request_id=request_id, action=row["action"], target_frame=row["target_frame"],
                           practice_only=True, after="hold", forecast=guard))
            plan.update(ticket=job, chosen=candidate_id)
            return job

    def review(self, forecast_id):
        with self.lock:
            return self._review(self._get(forecast_id))

    def _review(self, plan):
        if not plan["ticket"]:
            raise RuntimeError("尚未下发分支")
        report = plan["report"]
        job = self.rpc("battle.commands", {"command_id":plan["ticket"]["command_id"]})["commands"][0]
        state = self.rpc("battle.state", {})
        if any(state.get(key) != report["source"][key] for key in ("session_id","generation")):
            raise RuntimeError("战局或代次变化，不能混用实测数据")
        execution = review_ticket(job, state.get("battle_events", []))
        # Values are collected by the desktop from Timer itself. The trusted
        # prefix declares which model counters have actually been calibrated.
        samples = []
        calibrated = set(plan["prefix"].get("metrics", []))
        if calibrated:
            response = self.rpc("battle.metrics", dict(session_id=state["session_id"],
                                generation=state["generation"], after_frame=report["start_frame"]))
            for sample in response["samples"]:
                values = {k:v for k,v in sample["values"].items() if k in calibrated}
                if values:
                    samples.append({**sample, "values":values})
        plan["comparison_samples"] = samples
        comparison = self.model("compare", report=report, candidate_id=plan["chosen"], samples=samples)
        return dict(execution=execution, comparison=comparison, context=context(state),
                    replan_required=execution["status"] == "replan" or comparison["status"] == "diverged")
