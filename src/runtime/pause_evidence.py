"""Timer-only evidence for a pause. This module never issues input."""
from __future__ import annotations

import time


def snapshot(sample):
    return {key: getattr(sample, key, None) for key in (
        "session", "source", "epoch", "policy_generation", "frame", "frame_consistent",
        "paused", "time_scale", "real_play_time", "clock_seq", "pause_seq", "scale_seq",
        "sampled_at", "received")}


def scope(sample):
    return tuple(getattr(sample, key, None) for key in ("session", "source", "epoch", "policy_generation"))


def changes(sample):
    return getattr(sample, "pause_seq", None), getattr(sample, "scale_seq", None)


def sample_key(sample):
    seq = getattr(sample, "clock_seq", None)
    if seq is not None:
        return "clock_seq", seq
    return "sampled_at", getattr(sample, "sampled_at", None)


def newer(previous, sample):
    old_kind, old = sample_key(previous)
    kind, value = sample_key(sample)
    return (old_kind == kind and old is not None and value is not None and value > old
            and sample.received > previous.received)


def paused(sample):
    return sample.paused is True and sample.time_scale == 0 and sample.frame_consistent is True


def difference(before, now):
    if scope(before) != scope(now):
        return "binding_changed"
    if now.frame != before.frame:
        return "frame_advanced" if now.frame > before.frame else "frame_regressed"
    if now.frame_consistent is not True or now.paused is None or now.time_scale is None:
        return "clock_unknown"
    old, current = getattr(before, "real_play_time", None), getattr(now, "real_play_time", None)
    if old is not None and current is None:
        return "clock_unknown"
    if old is not None and current != old:
        return "play_time_advanced" if current > old else "play_time_regressed"
    old_kind, start = sample_key(before)
    kind, end = sample_key(now)
    if start is not None and (kind != old_kind or end is None or end < start):
        return "sample_identity_changed"
    if not paused(now):
        return "pause_signal_changed"
    if changes(before) != changes(now):
        return "change_sequence_changed"
    return None


def _two_changes(before, blocked, after):
    for x, y, z in zip(changes(before), changes(blocked), changes(after)):
        if not all(type(v) is int for v in (x, y, z)) or (y, z) != (x + 1, x + 2):
            return False
    return True


class PauseGuard:
    """Pin the final pause across screenshots, drag segments and release checks."""
    def __init__(self, anchor, report):
        self.last = anchor
        self.blocked = None
        self.record = report.setdefault("clock_evidence", {})
        self.record["anchor"] = snapshot(anchor)

    def verify(self, current):
        if self.blocked is not None:
            raise RuntimeError("本次输入已拦截，禁止重试")
        reason = difference(self.last, current)
        if not reason and time.monotonic() - current.received > .65:
            reason = "stale_clock"
        if reason:
            self.blocked = current
            self.record.update(before=snapshot(self.last), blocked=snapshot(current), code=reason)
            raise RuntimeError(f"输入前暂停状态或目标帧已变化（{reason}）")
        self.last = current
        self.record["last_verified"] = snapshot(current)

    def follow_up(self, io):
        """Read a possible recovery only after the gesture has unwound. Never re-arm."""
        bad = self.blocked
        if bad is None or self.record.get("code") != "pause_signal_changed":
            return
        deadline = time.monotonic() + .35
        while time.monotonic() < deadline:
            try:
                now = io.check()
            except (RuntimeError, OSError):
                return
            if now.received <= bad.received:
                io.ws.wait_for_update(.02)
                continue
            self.record["after"] = snapshot(now)
            outcome = difference(bad, now)
            if (outcome in (None, "change_sequence_changed") and paused(now)
                    and getattr(bad, "real_play_time", None) is not None
                    and newer(self.last, bad) and newer(bad, now)
                    and getattr(self.last, "real_play_time", None) == bad.real_play_time
                    and _two_changes(self.last, bad, now)
                    and getattr(bad, "clock_seq", None) is not None):
                self.record["classification"] = "same_frame_transient"
                self.record["recovery_ms"] = round((now.received - bad.received)*1000)
            else:
                self.record["classification"] = outcome or "unconfirmed"
            return
