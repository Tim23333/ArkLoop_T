"""Offline replay of two recorded guard boundaries. No WS connection, desktop or input backend."""
from __future__ import annotations

import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.axis.live_battle import LiveBattle
from src.logic import ws_time_source
from src.runtime import precision
from src.runtime.decision import review_ticket

PIN = "69f516cfeb589de0ff3e58e15743ed5fa46f63983c968edd8cd50a5e29d729a2"
SESSION = "session-81de3b0b85e348c6b97a30f2377a9ea6"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_clocks(path):
    with path.open("rb") as raw:
        require(hashlib.file_digest(raw, "sha256").hexdigest() == PIN, "recording digest mismatch")
    decoder = ws_time_source.WSTimeSource()
    decoder._ws = object()
    decoder._connected = True
    selected = {}
    count = 0
    events = []
    clock = SimpleNamespace(monotonic=lambda: received)
    with gzip.open(path, "rb") as stream, patch.object(ws_time_source, "time", clock):
        for line in stream:
            if b'"battle.updated"' not in line[:160] and b'"deploy.updated"' not in line[:160]:
                continue
            row = json.loads(line)
            packet = row["packet"]
            require(packet["sessionId"] == SESSION, "recording mixes sessions")
            if packet["type"] == "deploy.updated":
                latest = packet["data"].get("events") or []
                if len(latest) >= len(events):
                    events = latest
                continue
            count += 1
            received = row["received_ns"]/1e9
            decoder._on_message(decoder._ws, json.dumps(packet))
            sample = decoder.sample()
            if sample and sample.frame in (2595,2596,2597,2598,2660):
                selected[sample.clock_seq] = sample
    require(count == 4765, "incomplete clock stream")
    return selected, events


class Replay:
    """Only simulate the decision at the last pause tap or the pre-deploy checkpoint."""
    before_input = LiveBattle.before_input

    def __init__(self, clocks, seq):
        self.clocks = clocks
        self.seq = seq
        self.ws = self
        self.checkpoint = True
        self.operations = []
        self.pause_guard = self.expected_pause = None
        self.map_code = "1-7"

    def check(self):
        return self.clocks[self.seq]

    def frame(self):
        # Keep the HUD precondition fixed to isolate the Timer guard. No video is replayed.
        return self.seq >= 8098 or self.check().paused

    def wait_for_update(self, timeout):
        self.seq += 1

    def gesture(self, point, **kwargs):
        require(self.seq == 7758 and point == precision.PAUSE_POINT, "unexpected toggle or retry")
        self.seq = 7780

    def dispatch_action(self, action, verify):
        # The separate recorder and desktop did not receive at the same instant.
        require(8098 < self.seq <= 8108, "unexpected deployment boundary")
        self.seq = 8108
        verify()
        self.seq = 8109
        verify()
        raise AssertionError("the transient should block dispatch")

    def events(self):
        return []


def boundary(clocks, job):
    reached = job["target_frame"] == 2660
    io = Replay(clocks, 8098 if reached else 7758)
    # Start after the preselection and stepping already recorded by the client.
    handler = precision._Precision(io, job, lambda phase:None)
    handler.slowed = reached
    clock = SimpleNamespace(monotonic=lambda: io.check().received)
    with (patch.object(precision, "time", clock),
          patch.object(precision.evidence, "time", clock),
          patch("src.axis.live_battle.time", clock),
          patch.object(precision, "read_pause_icon", side_effect=lambda image, fast:image),
          patch.object(precision, "LiveBattle", return_value=io),
          patch.object(precision, "_Precision", return_value=handler)):
        return precision.execute_scheduled(None, job, lambda:None, lambda phase:None)


def check(directory):
    def read(name):
        return json.loads((directory/name).read_text(encoding="utf-8-sig"))
    jobs = read("commands-1.json") + read("commands-2.json")
    reviews = {r["a"]["command_id"]: r["v"] for r in read("reviews.json") if r["name"] == "battle_review"}
    changes = read("clock-changes.json")
    clocks, events = read_clocks(directory/"pc17-live.jsonl.gz")
    require(len({j["command_id"] for j in jobs}) == len(jobs) == 26 and
            {j["session_id"] for j in jobs} == {SESSION} and len({j["generation"] for j in jobs}) == 1,
            "unexpected ticket binding")
    for frame in ("2595", "2598", "2660"):
        for row in changes[frame]:
            s = clocks[row["seq"]]
            require([s.paused,s.time_scale,s.pause_seq,s.scale_seq] == row["key"], "change log mismatch")
    require(clocks[7758].time_scale == 1 and abs(clocks[7763].time_scale-.2)<.01,
            "slow trigger boundary changed")
    checks = {}
    for target in (2600,2660):
        job, = [j for j in jobs if j["target_frame"] == target]
        result = boundary(clocks, job)
        old = job["result"]
        for k in ("result","confirmed_frame","frame_error"):
            require(result.get(k) == old.get(k), f"{target} {k} does not match the receipt")
        review = review_ticket(dict(job,result=result),events)
        require(review["status"] == reviews[job["command_id"]]["status"], "review mismatch")
        if target == 2660:
            for label, receipt in (("recorded",old),("replay",result)):
                require(receipt["settle_samples"] >= 6 and receipt["settle_ms"] >= 1700, "unstable start")
                review[label+"_settle"] = {k:receipt[k] for k in ("settle_samples","settle_ms")}
        checks[target] = review
    require(checks[2600]["reason"] == "slow_unconfirmed", "incorrect early hold")
    late = checks[2660]["clock_evidence"]
    require(late.get("classification") == "same_frame_transient" and late.get("recovery_ms") == 78,
            "transient not observed")
    require([(e["opName"],e["charName"]) for e in events if e.get("frame") == 850] ==
            [("WITHDRAW","极境"),("SPAWN","赤刃明霄陈")], "same-frame order changed")
    require(sum(e["opName"]=="SPAWN" and e["charName"]=="莫菲丝" for e in events)==1,
            "unexpected deployment count")
    return dict(origin="recorded_timer_v2", sha256=PIN, session=SESSION, physical_inputs=0,
                scope="decision_boundaries", replay=checks,
                status_counts=Counter(j["status"] for j in jobs),
                frame_sources=Counter(e.get("frameSource") for e in events))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    print(json.dumps(check(parser.parse_args().evidence),ensure_ascii=False,indent=2))
