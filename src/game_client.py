"""PC-first automatic selection. The desktop refreshes the binding only while idle."""
import ctypes
from pathlib import Path
import sys

import win32gui

from src.config import ViewCalculationConfig
from src.desktop.config_service import ConfigService
from src.logic.ws_time_source import get_ws_time_source

ctypes.windll.shcore.SetProcessDpiAwareness(2)
from src import pc_client
from src.mumu import mumu_connection, mumu_controller, mumu_vision

_root = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
PREFERENCE = "pc" if "--pc" in sys.argv else ConfigService(_root).get_app_config().get("game_client", "auto")
if PREFERENCE not in ("auto", "pc", "mumu"):
    raise ValueError(f"未知游戏客户端 {PREFERENCE!r}")


def _choose():
    if PREFERENCE != "auto":
        return PREFERENCE
    try:
        pc_client.get_handle()
        return "pc"
    except (RuntimeError, OSError, win32gui.error):
        return "mumu"


TARGET = _choose()


def refresh_target():
    global TARGET
    TARGET = _choose()
    return TARGET


def get_handle():
    return pc_client.get_handle() if TARGET == "pc" else mumu_connection.get_handle()


def get_parent_handle():
    return pc_client.get_handle() if TARGET == "pc" else mumu_connection.get_parent_handle()


def prepare_input():
    if TARGET == "pc":
        pc_client.prepare_input()
    else:
        get_handle()


def projection_ratio():
    return pc_client.projection_ratio() if TARGET == "pc" else ViewCalculationConfig.FROM_RATIO


def capture_game_window(ratio=None, color=False):
    client = pc_client if TARGET == "pc" else mumu_vision
    return client.capture_game_window(ratio, color)


def _input():
    return pc_client if TARGET == "pc" else mumu_controller


def mouseup(pos):
    _input().mouseup(pos)


def pause():
    _input().pause()


def mouseclick(pos):
    get_ws_time_source().check_bound_input()
    _input().mouseclick(pos)


def mousedown(pos):
    get_ws_time_source().check_bound_input()
    _input().mousedown(pos)


def mousemove(pos):
    get_ws_time_source().check_bound_input()
    _input().mousemove(pos)
