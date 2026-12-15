"""Isolated adapter for the locally configured Ark_Emulator checkout."""
from __future__ import annotations

import json
from pathlib import Path
import sys


def actual(report, candidate_id, samples):
    return dict(schema="ark-emulator/forecast-actual/v1", forecast_id=report["forecast_id"],
                source=report["source"], candidate_id=candidate_id, samples=samples)


def rehearse(pack, root, candidate_id, drop_first):
    """Self-contained regression. No game client, Timer connection or input code."""
    from ark_emulator import BattleBatch
    from tools.battle_forecast import predict, compare
    from tools.forecast_contract import Clock, freshness
    from copy import deepcopy

    base = json.loads((root/"validation/forecast-beacon-v1.json").read_bytes())
    if base["source"]["origin"] != "fixture" or base["source"]["stage_id"] != "beacon-crossing":
        raise ValueError("expected the beacon fixture")
    req = deepcopy(base)
    clock = Clock.parse(req["clock"])
    batch = BattleBatch(pack, [req["seed"]])
    history = list(req["history"])
    for action in history:
        obs = batch.step([action])[0].observation
    cycles = []
    report = predict(pack, req, workers=3)
    for iteration in range(2):
        context = dict(schema="ark-emulator/forecast-context/v1", forecast_id=report["forecast_id"],
                       source=req["source"], model=req["model"], clock=req["clock"],
                       start_state_digest=batch.state_digest(0), frame=int(clock.frame(obs.tick)),
                       frame_source="exact", clock_valid=True)
        if freshness(report, context) != "current":
            raise RuntimeError("fixture world and forecast diverged before dispatch")
        result = next((row for row in report["results"] if row["id"] == candidate_id), None)
        if result is None or result["action_tick"] != obs.tick:
            raise ValueError("unknown fixture candidate or invalid action tick")
        issued = result["action_id"]
        applied = 0 if iteration == 0 and drop_first else issued
        samples = []
        # Use a second engine instance and the observed action log, never predicted rows.
        while obs.outcome == "running":
            action = applied if not samples and obs.tick == result["action_tick"] else 0
            obs = batch.step([action])[0].observation
            history.append(action)
            frame = clock.frame(obs.tick)
            if frame.denominator != 1:
                continue
            samples.append(dict(frame=int(frame), frame_source="exact",
                                values={k: getattr(obs, k) for k in
                                        ("credits", "kills", "leaks", "integrity", "outcome")}))
            if len(samples) == 1:
                check = compare(report, actual(report, candidate_id, samples))
                if check["status"] != "matched_samples":
                    break
        check = compare(report, actual(report, candidate_id, samples))
        cycles.append(dict(forecast_id=report["forecast_id"], start_frame=req["start_frame"],
                           plan_revision=req["source"]["plan_revision"], start_tick=report["start_tick"],
                           candidate_id=candidate_id, issued=issued, applied=applied,
                           comparison=check, options=[dict(id=r["id"], leaks=r["frames"][-1]["values"]["leaks"],
                                                        kills=r["frames"][-1]["values"]["kills"]) for r in report["results"]]))
        if check["status"] != "diverged" or obs.outcome != "running" or iteration:
            break
        # Only this test world has a complete prefix, including the missed action.
        req["history"] = list(history)
        req["source"]["plan_revision"] += 1
        req["start_frame"] = req["valid_until_frame"] = int(frame)
        req["horizon_ticks"] = base["horizon_ticks"] - (len(history)-len(base["history"]))
        for row in req["candidates"]:
            row["when"]["target_frame"] = int(frame)
        from tools.forecast_replan import replan
        revised = replan(pack, report, actual(report, candidate_id, samples), req, workers=3)
        cycles[-1]["reconstruction"] = revised["start_check"]
        if revised["start_check"]["status"] != "matched_sample":
            raise RuntimeError("fixture reconstruction differs from the observed boundary")
        report = revised["forecast"]
    return dict(origin="fixture", client_verified=False, cycles=cycles, state=obs.outcome,
                kills=obs.kills, leaks=obs.leaks, tick=obs.tick)


def main():
    root, pack = map(Path, sys.argv[1:3])
    sys.path.insert(0, str(root))
    from tools.battle_forecast import predict, freshness, compare
    data = json.load(sys.stdin.buffer)
    mode = data["mode"]
    if mode == "predict":
        result = predict(pack, data["request"], workers=3)
    elif mode == "replan":
        from tools.forecast_replan import replan
        result = replan(pack, data["report"], actual(data["report"], data["candidate_id"], data["samples"]),
                        data["request"], workers=3)
    elif mode == "check":
        result = dict(status=freshness(data["report"], data["context"]))
    elif mode == "compare":
        result = compare(data["report"], actual(data["report"], data["candidate_id"], data["samples"]))
    elif mode == "rehearse":
        result = rehearse(pack, root, data["candidate_id"], data["drop_first"])
    else:
        raise ValueError("unknown forecast operation")
    print(json.dumps(result, allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
