"""Fixed-window touch for an already exposed client, run inside the isolated PC helper.

Uses the two-contact approach described in MaaFramework PR #1456. Only the
private anchor is layered. Never raise, dim, move or activate the game.
"""
import ctypes as c
from ctypes import wintypes as w
import time

u = c.WinDLL("user32", use_last_error=True)
k = c.WinDLL("kernel32", use_last_error=True)
k.GetModuleHandleW.restype = w.HMODULE
u.CreateWindowExW.restype = u.WindowFromPoint.restype = u.GetForegroundWindow.restype = w.HWND
u.CreateSyntheticPointerDevice.restype = w.HANDLE
u.DefWindowProcW.restype = c.c_ssize_t
u.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u.WindowFromPoint.argtypes = [w.POINT]
u.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
u.MonitorFromPoint.restype = w.HANDLE
u.DispatchMessageW.restype = c.c_ssize_t
CALLBACK = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
NO_ACTIVATE = 0x08000000
DOWN, MOVE, UP, CANCEL = 0x10006, 0x20006, 0x40000, 0x48000
TOUCH = 2


class WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT), ("proc", CALLBACK), ("class_extra", c.c_int), ("window_extra", c.c_int),
        ("instance", w.HINSTANCE), ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE),
        ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
    ]


class PointerInfo(c.Structure):
    _fields_ = [
        ("type", w.UINT), ("id", w.UINT), ("frame", w.UINT), ("flags", w.UINT),
        ("device", w.HANDLE), ("target", w.HWND), ("pixel", w.POINT),
        ("himetric", w.POINT), ("raw_pixel", w.POINT), ("raw_himetric", w.POINT),
        ("time", w.DWORD), ("history", w.UINT), ("data", c.c_int), ("keys", w.DWORD),
        ("performance", c.c_uint64), ("button", w.UINT),
    ]


class Touch(c.Structure):
    # POINTER_TYPE_INFO with its largest union member (POINTER_TOUCH_INFO).
    _fields_ = [
        ("type", w.UINT), ("info", PointerInfo), ("flags", w.UINT), ("mask", w.UINT),
        ("area", w.RECT), ("raw_area", w.RECT), ("orientation", w.UINT), ("pressure", w.UINT),
    ]


def _contact(number, xy, flags):
    x, y = xy
    t = Touch()
    t.type = t.info.type = TOUCH
    t.info.id, t.info.flags, t.info.pixel = number, flags, w.POINT(x, y)
    t.mask, t.orientation, t.pressure = 7, 90, 512
    t.area = t.raw_area = w.RECT(x-2, y-2, x+2, y+2)
    return t


def _check(ok):
    if not ok:
        raise c.WinError(c.get_last_error() or 1)


def _pump():
    msg = w.MSG()
    while u.PeekMessageW(c.byref(msg), None, 0, 0, 1):
        u.DispatchMessageW(c.byref(msg))


class Anchor:
    def __init__(self):
        self.primary = False
        self.name = f"ArkLoopTouch{id(self)}"
        self.wc = WindowClass()
        self.wc.instance = k.GetModuleHandleW(None)
        self.wc.proc = CALLBACK(self.handle)
        self.wc.name = self.name
        self.hwnd = None

    def handle(self, hwnd, msg, wp, lp):
        if msg == 0x21:  # WM_MOUSEACTIVATE
            return 3
        if msg == 0x24b:  # WM_POINTERACTIVATE
            return 3
        if msg == 0x246:  # WM_POINTERDOWN
            self.primary = bool(wp & (0x2000 << 16))
        if msg in (0x247, 0x24c):
            self.primary = False
        if 0x241 <= msg <= 0x250:
            return 0
        return u.DefWindowProcW(hwnd, msg, wp, lp)

    def open(self, xy):
        self.xy = xy
        _check(u.RegisterClassW(c.byref(self.wc)))
        self.hwnd = w.HWND(u.CreateWindowExW(
            NO_ACTIVATE | 0x80000 | 0x80 | 8, self.name, "", 0x80000000,
            xy[0]-3, xy[1]-3, 6, 6, None, None, w.HINSTANCE(self.wc.instance), None))
        _check(self.hwnd)
        _check(u.SetLayeredWindowAttributes(self.hwnd, 0, 1, 2))
        u.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE, anchor only
        _pump()
        _check(u.WindowFromPoint(w.POINT(*xy)) == self.hwnd.value)

    def close(self):
        if self.hwnd:
            u.DestroyWindow(self.hwnd)
            self.hwnd = None
        u.UnregisterClassW(self.name, w.HINSTANCE(self.wc.instance))


def _style(hwnd, value):
    c.set_last_error(0)
    if not u.SetWindowLongW(hwnd, -20, value) and c.get_last_error():
        raise c.WinError(c.get_last_error())


def _origin(hwnd):
    pt = w.POINT()
    rect = w.RECT()
    _check(u.ClientToScreen(hwnd, c.byref(pt)))
    _check(u.GetClientRect(hwnd, c.byref(rect)))
    return pt.x, pt.y, rect.right, rect.bottom


class FixedTouch:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.anchor = Anchor()
        self.device = None
        self.added = False
        self.last = None

    def _screen(self, x, y):
        left, top, width, height = self.geometry
        if (not 2 <= x < width-2 or not 2 <= y < height-2
                or _origin(self.hwnd) != self.geometry or u.GetForegroundWindow() != self.foreground
                or u.IsIconic(self.hwnd) or not u.IsWindowVisible(self.hwnd)):
            raise c.WinError(5023)
        point = left+x, top+y
        for dx, dy in ((0, 0), (-2, -2), (-2, 2), (2, -2), (2, 2)):
            pt = w.POINT(point[0]+dx, point[1]+dy)
            if not u.MonitorFromPoint(pt, 0) or u.WindowFromPoint(pt) != self.hwnd.value:
                raise c.WinError(1400)
        return point

    def _emit(self, phase, point=None):
        first = _contact(1, self.anchor.xy, MOVE if point else phase)
        if point:
            _check(self.anchor.primary)
            frame = (Touch * 2)(first, _contact(2, point, phase))
        else:
            frame = (Touch * 1)(first)
        _check(u.InjectSyntheticPointerInput(self.device, frame, len(frame)))
        _pump()

    def start(self, x, y):
        self.geometry = _origin(self.hwnd)
        self.foreground = u.GetForegroundWindow()
        if self.foreground == self.hwnd.value or not self.foreground or min(self.geometry[2:]) < 64:
            raise c.WinError(5023)
        self._screen(x, y)
        left, top, width, height = self.geometry
        ax = left + (width-48 if x < width//2 else 48)
        ay = top + (height-32 if y < height//2 else 32)
        if not u.MonitorFromPoint(w.POINT(ax, ay), 0) or u.WindowFromPoint(w.POINT(ax, ay)) != self.hwnd.value:
            raise c.WinError(1400)
        # Cover the first contact as well. WindowFromPoint may update before
        # the compositor has published the anchor to the touch hit tester.
        original = u.GetWindowLongW(self.hwnd, -20)
        if not original & NO_ACTIVATE:
            _style(self.hwnd, original | NO_ACTIVATE)
            self.added = True
        if not u.GetWindowLongW(self.hwnd, -20) & NO_ACTIVATE:
            raise c.WinError(5)
        self.anchor.open((ax, ay))
        c.windll.dwmapi.DwmFlush()
        time.sleep(.04)
        _pump()
        if (u.WindowFromPoint(w.POINT(ax, ay)) != self.anchor.hwnd.value
                or u.GetForegroundWindow() != self.foreground):
            raise c.WinError(1400)
        self.device = w.HANDLE(u.CreateSyntheticPointerDevice(TOUCH, 2, 3))
        _check(self.device)
        self._emit(DOWN)
        deadline = time.monotonic() + .28
        while not self.anchor.primary and time.monotonic() < deadline:
            time.sleep(.012)
            self._emit(MOVE)
        if not self.anchor.primary:
            raise c.WinError(1460)
        point = self._screen(x, y)
        self._emit(DOWN, point)
        self.last = point

    def update(self, x, y, release=False):
        point = self._screen(x, y)
        self._emit(UP if release else MOVE, point)
        self.last = None if release else point

    def close(self):
        try:
            if self.device:
                if self.last:
                    self._emit(CANCEL, self.last)
                self._emit(UP)
                time.sleep(.018)
                _pump()
        finally:
            if self.device:
                u.DestroySyntheticPointerDevice(self.device)
                self.device = None
            self.anchor.close()
            if self.added:
                current = u.GetWindowLongW(self.hwnd, -20)
                if current & NO_ACTIVATE:
                    _style(self.hwnd, current & ~NO_ACTIVATE)
                self.added = False
