"""Optional UAC helper. Frozen companion or isolated Python (-I -S), no third-party imports.

Accepts client-area gestures and designated battle shortcuts. Touch is opt-in.
Only the bound game client area can be printed. No desktop capture, process writes or cursor control.
"""
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import struct
import sys
import time
import uuid

user = ct.WinDLL("user32", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)
kernel.OpenProcess.restype = wt.HANDLE
kernel.CreateFileW.restype = wt.HANDLE
user.FindWindowW.restype = wt.HWND
PACKET = struct.Struct("<6i")


def bind(target):
    hwnd = user.FindWindowW("UnityWndClass", "明日方舟")
    pid = wt.DWORD()
    if not hwnd or not user.GetWindowThreadProcessId(wt.HWND(hwnd), ct.byref(pid)) or pid.value != target:
        raise RuntimeError("game window mismatch")
    process = wt.HANDLE(kernel.OpenProcess(0x101000, False, pid))
    path = ct.create_unicode_buffer(32768)
    size = wt.DWORD(len(path))
    if (not process or not kernel.QueryFullProcessImageNameW(process, 0, path, ct.byref(size))
            or Path(path.value).name.lower() != "arknights.exe"):
        raise RuntimeError("game process mismatch")
    return wt.HWND(hwnd), process, Path(path.value)


def verified_popup(hwnd, game, game_path):
    if (hwnd != user.FindWindowW("Qt5158QWindowToolSaveBits", "UIPlatform")
            or not user.IsWindowVisible(wt.HWND(hwnd))
            or user.GetWindow(wt.HWND(hwnd), 4) != game.value):
        return False
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(wt.HWND(hwnd), ct.byref(pid))
    proc = wt.HANDLE(kernel.OpenProcess(0x1000, False, pid))
    if not proc:
        return False
    try:
        buf = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(buf))
        return (kernel.QueryFullProcessImageNameW(proc, 0, buf, ct.byref(length))
                and Path(buf.value) == game_path.with_name("PlatformProcess.exe"))
    finally:
        kernel.CloseHandle(proc)


def print_game_client(hwnd, width, height):
    """Read the already verified game client only, into a top-down 32-bit DIB."""
    if not hwnd or not hwnd.value or min(width, height) < 1 or width * height > 16777216:
        raise ct.WinError(87)
    gdi = ct.WinDLL("gdi32", use_last_error=True)
    gdi.CreateCompatibleDC.restype = gdi.CreateDIBSection.restype = gdi.SelectObject.restype = wt.HANDLE
    user.GetDC.restype = wt.HDC
    src = wt.HDC(user.GetDC(hwnd))
    if not src:
        raise ct.WinError(6)
    dst = wt.HDC(gdi.CreateCompatibleDC(src))
    bits = ct.c_void_p()
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    bitmap = wt.HANDLE(gdi.CreateDIBSection(src, header, 0, ct.byref(bits), None, 0))
    previous = None
    try:
        if not dst or not bitmap or not bits:
            raise ct.WinError(8)
        previous = wt.HANDLE(gdi.SelectObject(dst, bitmap))
        if not previous:
            raise ct.WinError(6)
        # PW_CLIENTONLY | PW_RENDERFULLCONTENT. Never print the entire window.
        ct.set_last_error(0)
        if not user.PrintWindow(hwnd, dst, 3):
            raise ct.WinError(ct.get_last_error() or 1)
        gdi.GdiFlush()
        return ct.string_at(bits, width * height * 4)
    finally:
        if previous:
            gdi.SelectObject(dst, previous)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if dst:
            gdi.DeleteDC(dst)
        user.ReleaseDC(hwnd, src)


def main(parent, target, nonce, touch_enabled=False):
    ct.windll.shcore.SetProcessDpiAwareness(2)
    hwnd, process, game_path = bind(target)
    touch = None
    if touch_enabled:
        if getattr(sys, "frozen", False):
            from scripts.pc_touch import FixedTouch as fixed_touch
        else:
            import runpy
            fixed_touch = runpy.run_path(str(Path(__file__).with_name("pc_touch.py")))["FixedTouch"]
    # No foreground activation. A minimized game is left alone until the
    # user restores it.
    name = r"\\.\pipe\ArkLoop.input." + uuid.UUID(nonce).hex
    # Identification only. The non-elevated server must not impersonate us.
    pipe = wt.HANDLE(kernel.CreateFileW(name, 0xc0000000, 0, None, 3, 0x110000, None))
    owner = wt.DWORD()
    if not kernel.GetNamedPipeServerProcessId(pipe, ct.byref(owner)) or owner.value != parent:
        return
    count = wt.DWORD()
    if not kernel.WriteFile(pipe, b"OK", 2, ct.byref(count), None):
        return
    packet = ct.create_string_buffer(PACKET.size)
    last = time.monotonic()
    held = False
    recipient = hwnd
    pos = 0
    shortcuts = {0x20, 0x45, 0x51, 0x46}  # Space, E, Q, F
    key_held = None

    try:
        while kernel.WaitForSingleObject(process, 0) == 258:
            if touch and time.monotonic() - last > .23:
                touch.close()
                touch = None
            if (held or key_held) and time.monotonic() - last > 4:
                return
            if not kernel.PeekNamedPipe(pipe, None, 0, None, ct.byref(count), None):
                return
            if count.value < PACKET.size:
                time.sleep(.003 if held or touch else .012)
                continue
            if not kernel.ReadFile(pipe, packet, PACKET.size, ct.byref(count), None) or count.value != PACKET.size:
                return
            requested, mode, msg, flags, x, y = PACKET.unpack(packet.raw)
            if held and requested != recipient.value:
                return
            if requested != hwnd.value and (mode >= 2 or not verified_popup(requested, hwnd, game_path)):
                return
            recipient = wt.HWND(requested)
            rect = wt.RECT()
            pid = wt.DWORD()
            user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
            if (pid.value != target or not user.GetClientRect(recipient, ct.byref(rect))
                    or mode not in (0, 1, 2, 3) or user.IsIconic(hwnd)):
                return
            if mode == 3:
                if (not touch_enabled or requested != hwnd.value or msg or flags
                        or user.FindWindowW("UnityWndClass", "明日方舟") != hwnd.value):
                    return
                data = None
                if held or key_held or touch:
                    code = 170
                elif (x, y) != (rect.right, rect.bottom):
                    code = 87
                else:
                    try:
                        data = print_game_client(hwnd, x, y)
                        code = 0
                    except OSError as exc:
                        code = exc.winerror or 1
                if not kernel.WriteFile(pipe, struct.pack("<I", code), 4, ct.byref(count), None):
                    return
                if data and not kernel.WriteFile(pipe, data, len(data), ct.byref(count), None):
                    return
                continue
            last = time.monotonic()
            keyboard = msg in (0x100, 0x101)
            if keyboard:
                if requested != hwnd.value or flags not in shortcuts:
                    return
                pos = 1 | (user.MapVirtualKeyW(flags, 0) << 16)
                if msg == 0x101:
                    pos |= 0xc0000000
            else:
                if (msg not in (0x200, 0x201, 0x202) or flags not in (0, 1)
                        or not 0 <= x < rect.right or not 0 <= y < rect.bottom):
                    return
                pos = x | (y << 16)
            if mode == 2:
                if not touch_enabled or held or key_held or keyboard or requested != hwnd.value:
                    return
                code = 0
                try:
                    if msg == 0x201 and touch is None:
                        touch = fixed_touch(hwnd)
                        touch.start(x, y)
                    elif touch and msg in (0x200, 0x202):
                        touch.update(x, y, release=msg == 0x202)
                    elif msg != 0x200 or flags:
                        code = 5023
                except OSError as exc:
                    code = exc.winerror or 1
                finally:
                    if touch and (code or msg == 0x202):
                        touch.close()
                        touch = None
                last = time.monotonic()
                if not kernel.WriteFile(pipe, struct.pack("<I", code), 4, ct.byref(count), None):
                    return
                continue
            if touch:
                return
            if mode == 1:
                ok = user.SendMessageTimeoutW(recipient, msg, flags, pos, 2, 250, None)
            else:
                ok = user.PostMessageW(recipient, msg, flags, pos)
            if ok and keyboard:
                key_held = flags if msg == 0x100 else None
            elif ok and msg != 0x200:
                held = msg == 0x201
            code = 0 if ok else (ct.get_last_error() or 1)
            if not kernel.WriteFile(pipe, struct.pack("<I", code), 4, ct.byref(count), None):
                return
    finally:
        if touch:
            touch.close()
        if held and kernel.WaitForSingleObject(process, 0) == 258:
            if recipient.value == hwnd.value or verified_popup(recipient.value, hwnd, game_path):
                user.PostMessageW(recipient, 0x202, 0, pos)
        if key_held and kernel.WaitForSingleObject(process, 0) == 258:
            user.PostMessageW(hwnd, 0x101, key_held, 0xc0000001 | (user.MapVirtualKeyW(key_held, 0) << 16))
        kernel.CloseHandle(pipe)
        kernel.CloseHandle(process)


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[4:] not in ([], ["--touch"]):
        sys.exit(2)
    main(int(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4:] == ["--touch"])
