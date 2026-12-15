"""Frame-indexed stage_global evidence. Missing, stale and fractional values stay unknown."""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock

FIELDS = {"currentCost": "credits", "killedEnemies": "kills",
          "missedEnemies": "leaks", "lifePoints": "integrity"}


class TimerMetrics:
    def __init__(self):
        self.lock = Lock()
        self.rows = OrderedDict()

    def clear(self):
        with self.lock:
            self.rows.clear()

    def add(self, session, data, clock):
        if not clock or session != clock.session:
            return
        meta, fields, runtime = (data.get(k) for k in ("meta", "fieldStates", "runtime"))
        if not all(isinstance(x, dict) for x in (meta, fields, runtime)):
            return
        if (meta.get("sessionId") != session or meta.get("collectionState") != "current"
                or meta.get("captureSource") not in (None, clock.source) or meta.get("frameConsistent") is False):
            return
        with self.lock:
            for key, name in FIELDS.items():
                evidence = fields.get("stage_global." + key)
                if not isinstance(evidence, dict) or evidence.get("collectionState") != "current":
                    continue
                frame = evidence.get("sourceFrame")
                value = runtime.get(key)
                if (type(frame) is not int or frame < 0 or type(value) not in (int, float)
                        or not 0 <= value < 2**32 or value != int(value)):
                    continue
                row = self.rows.setdefault((clock.epoch, session, frame), {})
                # A frame with two different values may straddle a same-frame action.
                row[name] = int(value) if row.get(name, value) == value else None
            while len(self.rows) > 4096:
                self.rows.popitem(last=False)

    def at(self, clock):
        with self.lock:
            row = self.rows.get((clock.epoch, clock.session, clock.frame), {})
            return {k: v for k, v in row.items() if v is not None}

    def samples(self, clock, after=-1):
        if not clock:
            return []
        with self.lock:
            return [dict(frame=f, frame_source="exact", values=clean)
                    for (epoch, session, f), row in sorted(self.rows.items())
                    if epoch == clock.epoch and session == clock.session and after < f <= clock.frame
                    and (clean := {k:v for k,v in row.items() if v is not None})]
