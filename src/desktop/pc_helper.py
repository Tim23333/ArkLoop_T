"""Desktop side of the optional PC window-message helper."""
import ctypes
import os
from pathlib import Path
import struct
import subprocess
import sys
import time
import threading
import uuid

import pywintypes
import win32file
import win32pipe
import win32process
import win32security

from src.desktop.control_pipe import _USER


def helper_command():
    if getattr(sys, "frozen", False):
        helper = Path(sys.executable).with_name("ArkLoopInputHelper.exe")
        if not helper.is_file():
            raise RuntimeError("缺少 ArkLoopInputHelper.exe，请完整解压 ArkLoop 发布包")
        return str(helper), []
    script = Path(__file__).resolve().parents[2] / "scripts" / "pc_message_helper.py"
    return sys._base_executable, ["-I", "-S", str(script)]


class MessageHelper:
    def __init__(self, hwnd, touch=False):
        program, prefix = helper_command()
        self._io = threading.Lock()
        self.touch = touch
        self.hwnd = hwnd
        self.pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        token = uuid.uuid4().hex
        security = pywintypes.SECURITY_ATTRIBUTES()
        security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;;GA;;;{_USER})", 1)
        self.pipe = win32pipe.CreateNamedPipe(
            rf"\\.\pipe\ArkLoop.input.{token}", win32pipe.PIPE_ACCESS_DUPLEX | 0x80000,
            win32pipe.PIPE_TYPE_BYTE | 8, 1, 512, 65536, 1000, security)
        args = subprocess.list2cmdline(prefix + [str(os.getpid()), str(self.pid), token]
                                       + (["--touch"] if touch else []))
        launch = ctypes.windll.shell32.ShellExecuteW
        launch.restype = ctypes.c_void_p
        result = launch(None, "runas", program, args, None, 0)
        if not result or result <= 32:
            self.close()
            raise RuntimeError("Windows 未批准输入助手启动")
        # Do not leave a synchronous ConnectNamedPipe outstanding on UAC timeout.
        # The client may already have opened the pipe before we start polling.
        try:
            win32pipe.SetNamedPipeHandleState(self.pipe, win32pipe.PIPE_NOWAIT, None, None)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                try:
                    win32pipe.ConnectNamedPipe(self.pipe, None)
                except pywintypes.error as exc:
                    if exc.winerror not in (535, 536):
                        raise
                    if exc.winerror == 536:
                        time.sleep(.025)
                        continue
                break
            while time.monotonic() < deadline:
                if win32pipe.PeekNamedPipe(self.pipe, 0)[1] >= 2:
                    if win32file.ReadFile(self.pipe, 2)[1] == b"OK":
                        win32pipe.SetNamedPipeHandleState(self.pipe, win32pipe.PIPE_WAIT, None, None)
                        return
                    break
                time.sleep(.025)
            raise RuntimeError("输入助手连接超时")
        except Exception:
            self.close()
            raise

    def send(self, hwnd, mode, msg, flags, x, y):
        if win32process.GetWindowThreadProcessId(self.hwnd)[1] != self.pid:
            raise RuntimeError("游戏已重启，请重新启用后台输入助手")
        modes = ("post", "send", "touch") if self.touch else ("post", "send")
        with self._io:
            win32file.WriteFile(self.pipe, struct.pack("<6i", hwnd, modes.index(mode), msg, flags, x, y))
            code, = struct.unpack("<I", win32file.ReadFile(self.pipe, 4)[1])
        if mode == "touch" and code in (1400, 5023):
            raise RuntimeError("触控已停止，请确认方舟位于后台、操作点未被遮挡且窗口未变化")
        if code:
            raise ctypes.WinError(code)

    def print_client(self, hwnd, size):
        if not self.touch or hwnd != self.hwnd or win32process.GetWindowThreadProcessId(hwnd)[1] != self.pid:
            raise RuntimeError("客户区截图目标已变化")
        width, height = size
        if min(size) < 1 or width * height > 16777216:
            raise ValueError("不支持的游戏客户区尺寸")
        with self._io:
            win32file.WriteFile(self.pipe, struct.pack("<6i", hwnd, 3, 0, 0, width, height))
            code, = struct.unpack("<I", win32file.ReadFile(self.pipe, 4)[1])
            if code:
                raise ctypes.WinError(code)
            total = width * height * 4
            pixels = bytearray()
            while len(pixels) < total:
                chunk = win32file.ReadFile(self.pipe, total - len(pixels))[1]
                if not chunk:
                    raise RuntimeError("客户区截图传输中断")
                pixels.extend(chunk)
        return pixels

    def close(self):
        self.pipe.Close()
