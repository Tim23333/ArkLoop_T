"""Native Windows client. WGC captures only the selected window, even if occluded."""
import ctypes
import math
from pathlib import Path
import threading
import time

import cv2
import numpy as np
import win32ui
from maa.controller import Win32Controller
from maa.define import MaaWin32ScreencapMethodEnum
import win32api
import win32con
import win32gui
import win32process

from src.config import GameRatioConfig, ImageProcessingConfig

_capture_lock = threading.Lock()
_capture = None
_capture_hwnd = None
_target = None
_helper = None
_held = False


def _executable(hwnd):
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    process = win32api.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    try:
        path = ctypes.create_unicode_buffer(32768)
        length = ctypes.c_uint(len(path))
        ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(
            ctypes.c_void_p(int(process)), 0, path, ctypes.byref(length)
        )
        return Path(path.value) if ok else None
    finally:
        process.Close()


def _is_game(hwnd):
    path = _executable(hwnd)
    return path is not None and path.name.lower() == "arknights.exe"


def get_handle():
    global _target
    hwnd = win32gui.FindWindow("UnityWndClass", "明日方舟")
    if not hwnd:
        raise RuntimeError("未找到明日方舟 PC 客户端窗口")
    identity = hwnd, win32process.GetWindowThreadProcessId(hwnd)[1]
    if _target != identity:
        if not _is_game(hwnd):
            raise RuntimeError("PC 窗口进程与 Arknights.exe 不匹配")
        _target = identity
    return hwnd


def overlay_handle(hwnd):
    """Only the visible PlatformProcess popup owned by this game installation."""
    popup = win32gui.FindWindow("Qt5158QWindowToolSaveBits", "UIPlatform")
    if not popup or not win32gui.IsWindowVisible(popup) or win32gui.GetWindow(popup, win32con.GW_OWNER) != hwnd:
        return None
    game = _executable(hwnd)
    if game is None or _executable(popup) != game.with_name("PlatformProcess.exe"):
        raise RuntimeError("无法确认公告窗口身份，停止操作")
    left, top = win32gui.ClientToScreen(hwnd, (0, 0))
    px, py = win32gui.ClientToScreen(popup, (0, 0))
    w, h = _size(hwnd)
    pw, ph = _size(popup)
    if max(abs(px-left), abs(py-top), abs(pw-w), abs(ph-h)) > 3:
        raise RuntimeError("游戏公告窗口尚未与主窗口对齐")
    return popup


def input_handle():
    hwnd = get_handle()
    return overlay_handle(hwnd) or hwnd


def _window_pixels(hwnd, width, height, *, client=False, offset=(0, 0)):
    # UIPlatform is a layered Qt tool window. WGC rejects it. Its own window
    # DC supplies premultiplied BGRA without capturing unrelated desktop apps.
    dc = win32gui.GetDC(hwnd) if client else win32gui.GetWindowDC(hwnd)
    source = win32ui.CreateDCFromHandle(dc)
    dest = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    try:
        bitmap.CreateCompatibleBitmap(source, width, height)
        previous = dest.SelectObject(bitmap)
        try:
            dest.BitBlt((0, 0), (width, height), source, offset, win32con.SRCCOPY)
            return np.frombuffer(bitmap.GetBitmapBits(True), dtype=np.uint8).reshape(height, width, 4)
        finally:
            dest.SelectObject(previous)
    finally:
        dest.DeleteDC()
        win32gui.DeleteObject(bitmap.GetHandle())
        win32gui.ReleaseDC(hwnd, dc)


def _check_exposed(hwnd, size):
    """Only read a fully visible game client. Don't capture an overlapping window."""
    if not win32gui.IsWindowVisible(hwnd) or _size(hwnd) != size:
        raise RuntimeError("触控需要可见且尺寸稳定的 PC 客户区")
    left, top = win32gui.ClientToScreen(hwnd, (0, 0))
    # Windows can snap the border slightly past the monitor or under the
    # taskbar. Read only this monitor's work area, retaining canvas offsets.
    monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
    ml, mt, mr, mb = win32api.GetMonitorInfo(monitor)["Work"]
    x, y = max(ml, left), max(mt, top)
    right, bottom = min(mr, left + size[0]), min(mb, top + size[1])
    if right-x < size[0]*.98 or bottom-y < size[1]*.98:
        raise RuntimeError("触控需要游戏画面位于同一屏幕的工作区")
    for pt in ((x+2, y+2), (right-3, y+2), (x+2, bottom-3), (right-3, bottom-3)):
        other = win32gui.WindowFromPoint(pt)
        if other != hwnd:
            if other and win32gui.GetClassName(other) == "LockScreenInputOcclusionFrame":
                raise RuntimeError("Windows 已锁屏，暂停后台触控，请在本机解锁后重新观察")
            raise RuntimeError("触控需要游戏客户区完整显示在屏幕内")
    found = blocked = False

    def inspect(other, _):
        nonlocal found, blocked
        if other == hwnd:
            found = True
        if not found and not blocked and win32gui.IsWindowVisible(other) and not win32gui.IsIconic(other):
            l, t, r, b = win32gui.GetWindowRect(other)
            if max(l, x) < min(r, right) and max(t, y) < min(b, bottom):
                hidden = ctypes.c_uint()
                ctypes.windll.dwmapi.DwmGetWindowAttribute(other, 14, ctypes.byref(hidden), 4)
                blocked = not hidden.value
        return True

    win32gui.EnumWindows(inspect, None)
    if blocked or not found:
        raise RuntimeError("后台触控要求游戏画面无遮挡，已停止读取")
    return left, top, x-left, y-top, right-x, bottom-y


def _check_client_pixels(frame):
    # After a display topology change BitBlt can succeed with an entire edge
    # zero-filled. Reject the sample rather than aim at a shifted image.
    h, w = frame.shape[:2]
    dx, dy = max(1, w // 8), max(1, h // 8)
    if any(not edge.any() for edge in (frame[:, :dx], frame[:, -dx:], frame[:dy], frame[-dy:])):
        raise RuntimeError("游戏客户区截图存在大片空白，已停止触控")


def _exposed_frame(hwnd, size):
    # FramePool can keep returning its last cached image even after a battle
    # advances. For visible touch sessions use the game's client DC directly.
    origin = _check_exposed(hwnd, size)
    _, _, x, y, w, h = origin
    helper = _helper
    if helper is None or not helper.touch:
        raise RuntimeError("后台触控助手已关闭")
    try:
        raw = helper.print_client(hwnd, size)
        pixels = np.frombuffer(raw, dtype=np.uint8).reshape(size[1], size[0], 4)
        frame = cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)
        _check_client_pixels(frame)
    except (OSError, RuntimeError):
        # Only the unobstructed game client may be used for a fallback.
        pixels = _window_pixels(hwnd, w, h, client=True, offset=(x, y))
        frame = cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)
        _check_client_pixels(frame)
        frame = cv2.copyMakeBorder(frame, y, size[1]-y-h, x, size[0]-x-w, cv2.BORDER_CONSTANT)
    if _check_exposed(hwnd, size) != origin:
        raise RuntimeError("截图期间窗口位置已变化")
    return frame


def composite_overlay(background, layer):
    alpha = cv2.cvtColor(255 - layer[:, :, 3], cv2.COLOR_GRAY2BGR)
    return cv2.add(cv2.multiply(background, alpha, scale=1/255), layer[:, :, :3])


def _size(hwnd):
    _, _, w, h = win32gui.GetClientRect(hwnd)
    if win32gui.IsIconic(hwnd) or not w or not h:
        raise RuntimeError("请恢复明日方舟 PC 窗口")
    return w, h


def projection_ratio():
    # Geometry calculations are also used when editing a timeline offline.
    try:
        w, h = _size(get_handle())
        return h / w
    except (RuntimeError, OSError, win32gui.error):
        w, h = ImageProcessingConfig.SCREEN_STANDARD_SIZE
        return h / w


def capture_game_window(ratio=None, color=False):
    global _capture, _capture_hwnd
    with _capture_lock:
        hwnd = get_handle()
        size = _size(hwnd)
        overlay = overlay_handle(hwnd)
        if _helper is not None and _helper.touch and not overlay:
            frame = _exposed_frame(hwnd, size)
        else:
            if _capture is None or hwnd != _capture_hwnd:
                controller = Win32Controller(hwnd, MaaWin32ScreencapMethodEnum.FramePool)
                controller.set_screenshot_use_raw_size(True)
                if not controller.post_connection().wait().succeeded:
                    raise RuntimeError("无法连接 PC 窗口截图服务")
                _capture, _capture_hwnd = controller, hwnd
            if not _capture.post_screencap().wait().succeeded:
                _capture = None
                raise RuntimeError("PC 窗口截图失败")
            frame = _capture.cached_image
            if frame is None or frame.shape[1::-1] != size:
                _capture = None
                raise RuntimeError("PC 窗口尺寸已变化，请重试")
        if overlay:
            ow, oh = _size(overlay)
            layer = _window_pixels(overlay, ow, oh)
            if (ow, oh) != size:
                layer = cv2.resize(layer, size)
            frame = composite_overlay(frame, layer)
    w, h = ImageProcessingConfig.SCREEN_STANDARD_SIZE
    frame = cv2.resize(frame, (w, h))
    if ratio is not None:
        left, top, right, bottom = ratio
        frame = frame[int(h * top):int(h * bottom), int(w * left):int(w * right)]
    return frame if color else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def prepare_input():
    hwnd = get_handle()
    _size(hwnd)
    if overlay_handle(hwnd):
        raise RuntimeError("公告遮挡游戏，不能开始战斗操作")
    if _helper is None:
        raise RuntimeError("请启用 PC 后台输入助手，时间轴不会接管系统鼠标")


def _timeline_message(msg, flags, pos):
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in pos):
        raise ValueError("PC 输入超出游戏区域")
    prepare_input()
    hwnd = get_handle()
    w, h = _size(hwnd)
    _helper.send(hwnd, "touch" if _helper.touch else "post", msg, flags, min(w-1, int(pos[0]*w)), min(h-1, int(pos[1]*h)))


def mousedown(pos):
    global _held
    _timeline_message(win32con.WM_MOUSEMOVE, 0, pos)
    _timeline_message(win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, pos)
    _held = True


def mousemove(pos):
    _timeline_message(win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON, pos)


def mouseup(pos):
    global _held
    if _held:
        _held = False
        _timeline_message(win32con.WM_LBUTTONUP, 0, pos)


def mouseclick(pos):
    mousedown(pos)
    try:
        time.sleep(0.06)
    finally:
        mouseup(pos)


def pause():
    mouseclick(GameRatioConfig.PAUSE_BUTTON_RATIO)



def battle_key(key, method="post"):
    codes = {"pause": win32con.VK_SPACE, "speed": ord("F"), "skill": ord("E"), "retreat": ord("Q")}
    hwnd = get_handle()
    _size(hwnd)
    if overlay_handle(hwnd):
        raise RuntimeError("公告遮挡战斗")
    helper = _helper
    vk = codes[key]
    def send(message):
        if hwnd != input_handle():
            raise RuntimeError("游戏窗口已更换")
        if helper:
            helper.send(hwnd, method, message, vk, 0, 0)
        else:
            flags = 1 | (win32api.MapVirtualKey(vk, 0) << 16)
            if message == win32con.WM_KEYUP:
                flags |= 0xc0000000
            if method == "post":
                win32gui.PostMessage(hwnd, message, vk, flags)
            else:
                win32gui.SendMessageTimeout(hwnd, message, vk, flags, 2, 250)

    send(win32con.WM_KEYDOWN)
    try:
        time.sleep(.09)
    finally:
        send(win32con.WM_KEYUP)


def enable_helper(touch=False):
    global _helper
    from src.desktop.pc_helper import MessageHelper
    close_helper()
    _helper = MessageHelper(get_handle(), touch=touch)


def close_helper():
    global _helper
    helper, _helper = _helper, None
    if helper is not None:
        helper.close()


def window_gesture(geom, start, end, duration_ms, mode, check):
    """Address a single game HWND. Never move the system cursor or activate a window."""
    hwnd, pid, left, top, width, height = geom
    cw, ch = ImageProcessingConfig.SCREEN_STANDARD_SIZE
    if mode == "touch" and (_helper is None or not _helper.touch or hwnd != get_handle()):
        raise RuntimeError("后台触控仅限已启用触控助手的游戏主窗口")
    if mode not in ("post", "send", "touch"):
        raise ValueError("不支持的窗口输入方式")

    def send(message, flags, point, release=False):
        if input_handle() != hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
            raise RuntimeError("操作期间游戏窗口已更换")
        if not release:
            check()
            if _size(hwnd) != (width, height) or win32gui.ClientToScreen(hwnd, (0, 0)) != (left, top):
                raise RuntimeError("操作期间游戏窗口已移动或缩放")
        x = min(width-1, int((point[0] + .5) * width / cw))
        y = min(height-1, int((point[1] + .5) * height / ch))
        if _helper is not None:
            _helper.send(hwnd, mode, message, flags, x, y)
            return
        if mode == "touch":
            raise RuntimeError("后台触控助手已关闭")
        coords = win32api.MAKELONG(x, y)
        if mode == "post":
            win32gui.PostMessage(hwnd, message, flags, coords)
        else:
            win32gui.SendMessageTimeout(hwnd, message, flags, coords, 2, 250)

    pos = start
    pressed = False
    try:
        # Touch has no hover input. The helper waits for the anchor before
        # contact. Keep the legacy settle for ordinary gestures.
        if mode != "touch" or duration_ms > 35 or start != end:
            send(win32con.WM_MOUSEMOVE, 0, pos)
            check(.04)
        send(win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, pos)
        pressed = True
        steps = max(1, duration_ms // 16) if start != end else 1
        for i in range(1, steps+1):
            check(duration_ms / (1000 * steps))
            if start != end:
                pos = tuple(a + (b-a)*i/steps for a, b in zip(start, end))
                send(win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON, pos)
        if start != end:
            check(.032)
    finally:
        if pressed:
            send(win32con.WM_LBUTTONUP, 0, pos, release=True)
