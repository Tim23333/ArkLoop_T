"""Index public Timer samples for model calibration. Never infer missing ticks or attack events."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
from collections import Counter, defaultdict


def summarize(paths):
    frames = defaultdict(set)
    counts = Counter()
    events = {}
    session = None
    stage = None
    hashes = {}
    for path in paths:
        with path.open("rb") as raw:
            hashes[path.name] = hashlib.file_digest(raw, "sha256").hexdigest()
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                packet = json.loads(line)["packet"]
                key = packet["type"].split(".")[0]
                if packet.get("schemaVersion") != 2 or not packet.get("sessionId"):
                    raise ValueError("expected Timer v2 game packets with sessionId")
                session = session or packet["sessionId"]
                if packet["sessionId"] != session:
                    raise ValueError("refusing to mix sessions")
                data = packet["data"]
                counts[key] += 1
                meta = data.get("meta") or {}
                if meta.get("collectionState") != "current" or meta.get("sessionId") != session:
                    continue
                frame = meta.get("sourceFrame")
                if type(frame) is not int:
                    continue
                frames[key].add(frame)
                if key == "stage" and data.get("stage"):
                    stage = {name: data["stage"].get(name) for name in
                             ("stageId", "name", "code", "levelId", "isPractice")}
                if key == "deploy":
                    for event in data.get("events") or []:
                        identity = tuple(event.get(k) for k in
                                         ("timestamp", "op", "uniqueId", "gridRow", "gridCol"))
                        old = events.get(identity)
                        if old and (old.get("frame") is not None or event.get("frame") is None):
                            continue
                        events[identity] = {k: event.get(k) for k in (
                            "timestamp", "frame", "frameSource", "frameTimeDelta", "opName", "charId",
                            "charName", "gridRow", "gridCol", "directionName")}
    return {
        "origin": "timer_v2", "sessionId": session, "stage": stage, "complete": False,
        "sha256": hashes, "messages": dict(counts),
        "coverage": {k: {"first": min(v), "last": max(v), "distinct": len(v),
                         "missing_in_span": max(v) - min(v) + 1 - len(v)} for k, v in frames.items() if v},
        "observed_events": list(events.values()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(summarize(args.paths), ensure_ascii=False, indent=2), encoding="utf-8")
