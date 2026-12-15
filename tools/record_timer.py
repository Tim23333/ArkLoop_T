"""Save public Timer v2 samples from one session, optionally armed before entering practice."""
import argparse
from collections import deque
import gzip
import json
from pathlib import Path
import time

import websocket


TOPICS = {"battle": 60, "stage": 2, "stage_global": 10, "characters": 20, "enemies": 20, "deploy": 10}
MESSAGES = {name + ".updated" for name in TOPICS}


class PracticeStart:
    """Retain a bounded unsaved opening while Timer confirms the stage and mode."""
    def __init__(self, code):
        self.code = code
        self.session = None
        self.opening = deque(maxlen=512)
        self.playing = self.confirmed = False

    def feed(self, packet, received):
        sid = packet.get("sessionId")
        if packet.get("type") not in MESSAGES or packet.get("schemaVersion") != 2 or not sid:
            return None
        if sid != self.session:
            self.session = sid
            self.opening.clear()
            self.playing = self.confirmed = False
        data = packet.get("data") or {}
        meta = data.get("meta") or {}
        self.opening.append((packet,received))
        if meta.get("collectionState") != "current" or meta.get("sessionId") != sid:
            return None
        if packet["type"] == "battle.updated":
            self.playing = (data.get("state") == "playing" and data.get("clockSource") == "pc"
                            and type(data.get("fixedFrame")) is int and data.get("connected") is True)
            if not self.playing:
                self.opening.clear()
                self.confirmed = False
        elif packet["type"] == "stage.updated":
            stage = data.get("stage") or {}
            self.confirmed = stage.get("code") == self.code and stage.get("isPractice") is True
        return sid if self.playing and self.confirmed else None


def write_packet(file, packet, received):
    file.write(json.dumps({"received_ns": received, "packet": packet}, ensure_ascii=False,
                          separators=(",", ":")) + "\n")


def record(url, session, output, seconds, *, wait_practice=None, arm_timeout=180):
    if bool(session) == bool(wait_practice):
        raise ValueError("choose one session or a practice stage")
    socket = websocket.create_connection(url, timeout=4)
    try:
        hello = json.loads(socket.recv())
        if hello.get("type") != "game.ready" or (session and hello.get("sessionId") != session):
            raise ValueError("Timer 战局不匹配")
        socket.send(json.dumps({"type": "subscribe", "topics": {k: {"rateHz": v} for k, v in TOPICS.items()}}))
        buffered = ()
        if wait_practice:
            start = PracticeStart(wait_practice)
            deadline = time.monotonic() + arm_timeout
            while not session and time.monotonic() < deadline:
                try:
                    raw = socket.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                session = start.feed(json.loads(raw), time.monotonic_ns())
            if not session:
                raise TimeoutError("等待指定 PC 演习超时，未写入记录")
            buffered = start.opening
            print(f"Timer 已确认 {wait_practice} 演习 {session}", flush=True)
        deadline = time.monotonic() + seconds
        output.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(output, "xt", encoding="utf-8", compresslevel=1) as f:
            for packet, received in buffered:
                write_packet(f, packet, received)
            while time.monotonic() < deadline:
                raw = socket.recv()
                received = time.monotonic_ns()
                packet = json.loads(raw)
                if packet.get("type") not in MESSAGES:
                    continue
                if packet.get("sessionId") != session:
                    break
                write_packet(f, packet, received)
                if packet["type"] == "battle.updated" and packet.get("data", {}).get("state") == "finished":
                    break
    finally:
        socket.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="ws://127.0.0.1:8765/v2/game")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--session")
    mode.add_argument("--wait-practice", metavar="CODE")
    parser.add_argument("--arm-timeout", type=int, default=180)
    parser.add_argument("--seconds", type=int, default=180)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    record(args.url, args.session, args.output, args.seconds,
           wait_practice=args.wait_practice, arm_timeout=args.arm_timeout)
