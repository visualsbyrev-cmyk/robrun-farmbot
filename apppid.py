"""Is the app that started us still running?

app.py puts its process id in ROBRUN_APP_PID for the bot and the in-game overlay. Ending the app in
Task Manager used to leave the overlay on the game for ~15 s (until its status polls had failed long
enough) and the bot farming with no window to stop it. Both now check app_gone() several times a
second and quit with the app. The process handle is opened once, at import, and kept: a process id can
be reused by another program after the app ends, a handle can't.
"""
import ctypes
import os
from ctypes import wintypes

_k = ctypes.windll.kernel32
_k.OpenProcess.restype = wintypes.HANDLE
_k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k.WaitForSingleObject.restype = wintypes.DWORD
_k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]

SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0

try:
    _pid = int(os.environ.get("ROBRUN_APP_PID") or 0)
except ValueError:
    _pid = 0
_h = _k.OpenProcess(SYNCHRONIZE, False, _pid) if _pid else None


def app_gone() -> bool:
    """True once the app that started us has ended. False when we weren't started by the app."""
    return bool(_h) and _k.WaitForSingleObject(_h, 0) == WAIT_OBJECT_0
