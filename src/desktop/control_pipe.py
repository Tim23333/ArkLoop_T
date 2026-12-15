"""Local-only, current-user Windows RPC transport. The wire format is JSON, never pickle."""
import json
import threading

import pywintypes
import win32api
import win32file
import win32pipe
import win32security


def _user_sid():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    return win32security.ConvertSidToStringSid(
        win32security.GetTokenInformation(token, win32security.TokenUser)[0])


_USER = _user_sid()
PIPE = rf"\\.\pipe\ArkLoop.game.v1.{_USER}"
_LIMIT = 4 * 1024 * 1024


def request(command, arguments):
    payload = json.dumps([command, arguments], allow_nan=False).encode()
    if len(payload) > 8192:
        raise ValueError("MCP 请求过长")
    try:
        response = win32pipe.CallNamedPipe(PIPE, payload, _LIMIT, 1500)
    except pywintypes.error as exc:
        raise RuntimeError(f"无法连接 ArkLoop 桌面端，请确认已启动并启用 MCP（{exc.winerror}）") from exc
    result = json.loads(response)
    if "error" in result and "command_id" not in result:
        raise RuntimeError(result["error"])
    return result


def _serve_one(handle, dispatch, slots):
    try:
        _, data = win32file.ReadFile(handle, 8192)
        try:
            command, args = json.loads(data)
            result = dispatch(command, **args)
        except Exception as exc:
            result = {"error": str(exc) or type(exc).__name__}
        win32file.WriteFile(handle, json.dumps(result, allow_nan=False).encode())
        win32file.FlushFileBuffers(handle)
    except pywintypes.error:
        pass  # client disconnected
    finally:
        handle.Close()
        slots.release()


def listen(dispatch):
    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;;GA;;;{_USER})", 1)
    slots = threading.BoundedSemaphore(8)

    def create(first=False):
        return win32pipe.CreateNamedPipe(
            PIPE, win32pipe.PIPE_ACCESS_DUPLEX | (0x80000 if first else 0),
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | 0x8,
            10, 65536, 8192, 1000, security)  # reject remote clients

    def run(handle):
        while True:
            try:
                win32pipe.ConnectNamedPipe(handle, None)
            except pywintypes.error as exc:
                if exc.winerror != 535:  # client connected before ConnectNamedPipe
                    handle.Close()
                    handle = create()
                    continue
            slots.acquire()
            next_handle = create()
            threading.Thread(target=_serve_one, args=(handle, dispatch, slots), daemon=True).start()
            handle = next_handle

    threading.Thread(target=run, args=(create(first=True),), daemon=True, name="ArkLoop-MCP").start()
