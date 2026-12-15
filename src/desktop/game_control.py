"""Image-based, single-owner navigation. All commands are scoped to the bound client."""
import base64
import threading
import time
import uuid

import cv2
import numpy as np
import win32gui
import win32process

from src import game_client
from src.config import ImageProcessingConfig
from src.runtime.session import ControlSession, READS, WRITES


W, H = ImageProcessingConfig.SCREEN_STANDARD_SIZE


def geometry():
    if game_client.TARGET == "pc":
        from src.pc_client import input_handle
        hwnd = input_handle()
    else:
        hwnd = game_client.get_handle()
    if win32gui.IsIconic(game_client.get_parent_handle()):
        raise RuntimeError("请先恢复游戏窗口")
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    x, y = win32gui.ClientToScreen(hwnd, (0, 0))
    _, _, w, h = win32gui.GetClientRect(hwnd)
    return hwnd, pid, x, y, w, h


def _point(x, y):
    if type(x) is not int or type(y) is not int or not (0 <= x < W and 0 <= y < H):
        raise ValueError(f"坐标必须位于 {W}×{H} 游戏截图内")
    return x, y


def _roi(region):
    if region is None:
        return 0, 0, W, H
    x, y, w, h = region
    _point(x, y)
    if type(w) is not int or type(h) is not int or min(w, h) < 1 or x+w > W or y+h > H:
        raise ValueError("截图区域越界")
    return x, y, w, h


def _crop(frame, region):
    x, y, w, h = region
    return frame[y:y+h, x:x+w]


def _diff(a, b):
    return float(np.mean(cv2.absdiff(a, b)))


class GameControl:
    def __init__(self, manual_busy=lambda: False, ownership=None):
        self.manual_busy = manual_busy
        self.ownership = ownership or threading.RLock()
        self.session = ControlSession(self)
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.enabled = False
        self.observation = None
        self.sent = {}
        self.mode = "post"

    def stop(self):
        self.enabled = False
        self.cancel.set()
        self.session.invalidate("控制已停止")
        if game_client.TARGET == "pc":
            from src.pc_client import close_helper
            close_helper()
        return self.status()

    def enable(self, mode="post"):
        if mode not in ("post", "send", "touch"):
            raise ValueError("输入模式无效")
        with self.lock:
            self.session.invalidate("控制已重新绑定")
            self.observation = None
            self.mode = mode
            self.cancel.clear()
            self.enabled = True

    def busy(self):
        return self.lock.locked() or self.session.busy()

    def status(self):
        from src import pc_client
        return {"enabled": self.enabled, "client": game_client.TARGET, "helper": pc_client._helper is not None,
                "input": self.mode if game_client.TARGET == "pc" else "mumu",
                "width": W, "height": H, "busy": self.busy()}

    def _check(self, delay=0):
        if not self.enabled or self.cancel.wait(delay):
            raise RuntimeError("MCP 已停止，请在 ArkLoop 桌面端重新启用")

    def _capture(self):
        self._check()
        geom = geometry()
        frame = game_client.capture_game_window(color=True)
        if geometry() != geom:
            raise RuntimeError("截图期间窗口已变化")
        self._check()
        return geom, frame

    def _publish(self, geom, frame, region, **info):
        key = uuid.uuid4().hex
        self.observation = key, time.monotonic(), geom, frame
        image = _crop(frame, region)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            raise RuntimeError("截图编码失败")
        layer = "announcement" if game_client.TARGET == "pc" and geom[0] != game_client.get_handle() else "game"
        return {"layer": layer, "observation_id": key, "native_size": geom[-2:], "client": game_client.TARGET,
                "canvas": [W, H], "region": region, "image": base64.b64encode(encoded).decode(), **info}

    def _previous(self, observation_id):
        if not self.observation or observation_id != self.observation[0]:
            raise RuntimeError("截图已被替换，请重新观察")
        return self.observation[1:]

    def observe(self, region=None):
        return self._publish(*self._capture(), _roi(region))

    def wait(self, timeout_ms=1000, observation_id=None, region=None):
        if type(timeout_ms) is not int or not 0 <= timeout_ms <= 15000:
            raise ValueError("等待时间超出范围")
        area = _roi(region)
        previous = self._previous(observation_id) if observation_id else None
        deadline = time.monotonic() + timeout_ms / 1000
        if not previous:
            self._check(timeout_ms / 1000)
        while True:
            geom, frame = self._capture()
            changed = bool(previous and (geom != previous[1] or
                          _diff(_crop(previous[2], area), _crop(frame, area)) > 15))
            if changed or time.monotonic() >= deadline:
                return self._publish(geom, frame, (0, 0, W, H), changed=changed)
            self._check(.08)

    def _timer_pause_tap(self, bound_geometry, point, validate):
        """Internal only. A fresh Timer transition permits one fixed HUD tap."""
        from src import pc_client
        from src.config import GameRatioConfig
        expected = tuple(round(v * n) for v, n in zip(GameRatioConfig.PAUSE_BUTTON_RATIO, (W, H)))
        if (self.mode != "touch" or game_client.TARGET != "pc" or point != expected
                or not bound_geometry or geometry() != bound_geometry
                or bound_geometry[0] != game_client.get_handle()):
            raise RuntimeError("快速暂停的输入目标已变化")
        pc_client._check_exposed(bound_geometry[0], bound_geometry[-2:])
        self._check()
        validate()
        self.observation = None
        pc_client.window_gesture(bound_geometry, point, point, 30, "touch", self._check)

    def _gesture(self, observation_id, request_id, x, y, end_x=None, end_y=None,
                 duration_ms=80, settle_ms=600, method=None, *, fast=False, checkpoint=None):
        def guarded(delay=0):
            self._check(delay)
            if checkpoint is not None:
                checkpoint()

        start = _point(x, y)
        end = start if end_x is None and end_y is None else _point(end_x, end_y)
        if (type(duration_ms) is not int or not 30 <= duration_ms <= 3000 or
                type(settle_ms) is not int or not 0 <= settle_ms <= 5000):
            raise ValueError("输入或等待时长超出范围")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
            raise ValueError("需要唯一 request_id")
        if request_id in self.sent:
            raise RuntimeError("重复 request_id，未再次输入，请观察当前画面")
        stamp, geom, original = self._previous(observation_id)
        # Only an internal, guarded tap may reuse the HUD frame just read
        # by the executor. Validate the live window and hit target again.
        if (fast and checkpoint is not None and self.mode == "touch" and start == end
                and time.monotonic() - stamp <= .05):
            current, frame = geometry(), original
            if current == geom:
                from src.pc_client import _check_exposed
                _check_exposed(geom[0], geom[-2:])
        else:
            current, frame = self._capture()
        if time.monotonic() - stamp > 90 or current != geom:
            raise RuntimeError("截图过期或窗口位置已变化，请重新观察")
        patch = np.s_[max(0,y-20):y+21, max(0,x-36):x+37]
        if _diff(frame, original) > 40 or _diff(frame[patch], original[patch]) > 45:
            raise RuntimeError("页面或点击目标已经变化，请重新观察")
        guarded()
        self.sent[request_id] = True
        if len(self.sent) > 1024:
            del self.sent[next(iter(self.sent))]
        self.observation = None
        if game_client.TARGET == "pc":
            from src.pc_client import window_gesture
            if method is not None and method not in ("post", "send"):
                raise ValueError("不支持的窗口消息")
            mode = method or self.mode
            window_gesture(geom, start, end, duration_ms, mode, guarded)
        else:
            start_ratio = (x / W, y / H)
            last = start_ratio
            game_client.mousedown(start_ratio)
            try:
                steps = max(1, duration_ms // 16)
                for i in range(1, steps + 1):
                    guarded(duration_ms / 1000 / steps)
                    if geometry() != geom:
                        raise RuntimeError("窗口已变化")
                    if end != start:
                        last = ((x + (end[0]-x)*i/steps)/W, (y + (end[1]-y)*i/steps)/H)
                        game_client.mousemove(last)
            finally:
                game_client.mouseup(last)
        guarded(settle_ms / 1000)
        if fast:
            return {"request_id": request_id, "input_sent": True}
        try:
            new_geom, after = self._capture()
        except RuntimeError:
            self._check(.12)
            new_geom, after = self._capture()
        return self._publish(new_geom, after, (0, 0, W, H), request_id=request_id,
                             input_sent=True, difference=round(_diff(frame, after), 2))

    def dispatch(self, command, **kwargs):
        if command == "stop":
            return self.stop()
        if command == "status":
            return self.status()
        self._check()
        if command in READS or command in WRITES:
            return self.session.dispatch(command, **kwargs)
        if "fast" in kwargs or "checkpoint" in kwargs:
            raise ValueError("不支持的外部输入参数")
        with self.ownership:
            if command not in ("observe", "battle.observe"):
                if self.manual_busy():
                    raise RuntimeError("桌面端正在录制或回放，暂时无法接受 AI 操作")
                if self.session.busy():
                    raise RuntimeError("已有实时指令，请使用 battle.submit 或取消排队指令")
            if not self.lock.acquire(blocking=False):
                raise RuntimeError("输入执行中，请使用 battle.state 查询")
        try:
            self._check()
            if command == "shortcut":
                from src.pc_client import battle_key
                from src.logic.ws_time_source import get_ws_time_source
                if game_client.TARGET != "pc":
                    raise RuntimeError("快捷键仅用于 PC 战斗")
                ws = get_ws_time_source()
                with ws.battle("pc") as sample:
                    if sample.session != kwargs["session_id"] or sample.state != "playing":
                        raise RuntimeError("不在指定战斗内")
                    key = kwargs["request_id"]
                    if not key or key in self.sent:
                        raise RuntimeError("重复输入")
                    self.sent[key] = True
                    battle_key(kwargs["key"], kwargs.get("method", "post"))
                    self._check(.32)
                    return {**self.observe(), "clock": ws.status()}
            if command.startswith("battle."):
                from src.axis.live_battle import LiveBattle, snapshot
                from src.axis.playback_controller import PlaybackController
                kind = command.split(".", 1)[1]
                report = {}
                if kind != "observe":
                    if kind not in ("pause", "resume", "deploy", "skill", "retreat"):
                        raise ValueError("未知战斗操作")
                    key = kwargs["request_id"]
                    if not key or key in self.sent:
                        raise ValueError("需要未使用过的 request_id")
                    if kind in ("deploy", "skill", "retreat") and not kwargs.get("map_code"):
                        raise ValueError("必须指定关卡")
                    self.sent[key] = True
                    io = LiveBattle(self, kwargs["session_id"], kwargs.get("map_code"))
                    report = PlaybackController().execute_now(io, {**kwargs, "kind": kind})
                return {**self.observe(), "battle": snapshot(), **report}
            if command == "observe":
                return self.observe(**kwargs)
            if command == "wait":
                return self.wait(**kwargs)
            if command == "click" and not {"end_x", "end_y"} & kwargs.keys():
                return self._gesture(**kwargs)
            if command == "drag" and {"end_x", "end_y"} <= kwargs.keys():
                return self._gesture(**kwargs)
            raise ValueError("不支持的游戏命令")
        finally:
            self.lock.release()
