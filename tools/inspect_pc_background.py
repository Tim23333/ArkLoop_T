"""Read-only PC focus, hit testing and Timer trace. No screenshots or input."""
import argparse
import ctypes
import json
from pathlib import Path
import sys
import time

import win32gui

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.logic.ws_time_source import DEFAULT_WS_URL, WSTimeSource
from src.pc_client import get_handle, overlay_handle


def exposed(hwnd, point):
    x, y = point
    if not (0 <= x < 1280 and 0 <= y < 720):
        raise ValueError("请使用 1280×720 画布以内的坐标")
    _, _, w, h = win32gui.GetClientRect(hwnd)
    pos = int((x + .5) * w / 1280), int((y + .5) * h / 720)
    return win32gui.WindowFromPoint(win32gui.ClientToScreen(hwnd, pos)) == hwnd


def inspect_window(hwnd, points):
    visible = bool(win32gui.IsWindowVisible(hwnd))
    minimized = bool(win32gui.IsIconic(hwnd))
    ready = visible and not minimized and not overlay_handle(hwnd)
    return dict(foreground=win32gui.GetForegroundWindow() == hwnd,
                visible=visible, minimized=minimized, rect=win32gui.GetWindowRect(hwnd),
                exposed=[bool(ready and exposed(hwnd, p)) for p in points])


def trace(seconds, points, url):
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    hwnd = get_handle()
    ws = WSTimeSource(url).start()
    start = time.monotonic()
    try:
        while True:
            if get_handle() != hwnd:
                raise RuntimeError("游戏窗口已更换")
            window = inspect_window(hwnd, points)
            sample = ws.sample()
            timer = None
            if sample and sample.source == "pc":
                timer = dict(session=sample.session, epoch=sample.epoch, frame=sample.frame,
                             paused=sample.paused, state=sample.state)
            elapsed = time.monotonic() - start
            print(json.dumps(dict(elapsed=round(elapsed, 3), points=points,
                                  **window, timer=timer)), flush=True)
            if elapsed >= seconds:
                break
            time.sleep(.25)
    finally:
        ws.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--point", type=int, action="append", nargs=2, metavar=("X", "Y"))
    parser.add_argument("--url", default=DEFAULT_WS_URL)
    args = parser.parse_args()
    trace(args.seconds, args.point or [(1217, 48), (640, 360)], args.url)
