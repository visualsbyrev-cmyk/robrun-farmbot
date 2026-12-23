"""Steering while walking: small inputs sent straight to the game while WindowPilot holds the walk key.

WindowPilot does one thing at a time, so while it holds W it can't turn the camera. These two inputs come from the
bot's own process instead: a mouse turn, and letting go of a key early. Pressing a key down stays WindowPilot's job:
it always lets go when the time is up, even if the bot is stopped in the middle of a walk.
Nothing is sent unless the game is the window in front."""
import ctypes
from ctypes import wintypes

NAMED = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "capslock": 0x14,
         "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23, "pageup": 0x21,
         "pagedown": 0x22, "insert": 0x2D, "delete": 0x2E}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}


class _KEY(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t)]


class _MOUSE(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("key", _KEY), ("mouse", _MOUSE)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def key_code(name):
    """Windows' number for a key by the name WindowPilot uses, or None if it isn't known here."""
    name = name.lower()
    if name in NAMED:
        return NAMED[name]
    if len(name) != 1:
        return None
    vk = ctypes.windll.user32.VkKeyScanW(ctypes.c_wchar(name)) & 0xFF
    return None if vk == 0xFF else vk


class Hands:
    def __init__(self, hwnd):
        self.hwnd = int(hwnd)
        self.user32 = ctypes.WinDLL("user32")
        self.user32.GetForegroundWindow.restype = ctypes.c_void_p
        self.user32.GetWindow.restype = ctypes.c_void_p
        self.user32.GetWindow.argtypes = [ctypes.c_void_p, wintypes.UINT]
        self.user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        self.user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [wintypes.UINT]

    def ready(self):
        return int(self.user32.GetForegroundWindow() or 0) == self.hwnd

    def on_top(self):
        """Put the game above every other window, if it's the one being played and one lies over it all the same. True if
        it had to. Clicks and the mouse wheel go to the window under the pointer, not to the one in front (2026-12-23: the
        app had opened over the game without taking the focus, and the wheel scrolled the app)."""
        if not self.ready():
            return False  # WindowPilot brings it to the front, and that puts it on top
        above = self.user32.GetWindow(self.hwnd, 3)  # the next one above it
        for _ in range(500):
            if not above:
                return False
            if self.user32.IsWindowVisible(above) and not self.user32.GetWindowLongW(above, -20) & 0x8:  # (always-on-top ones stay)
                # top, without moving, resizing or focusing anything, and without waiting for the game
                return bool(self.user32.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x4000))
            above = self.user32.GetWindow(above, 3)
        return False

    def _send(self, inp):
        return self.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) == 1

    def turn(self, dx):
        """Turn the camera by dx mouse counts. False if the game isn't in front."""
        if not dx or not self.ready():
            return False
        inp = _INPUT(type=0)
        inp.mouse = _MOUSE(int(dx), 0, 0, 0x0001, 0, 0)
        return self._send(inp)

    def let_go(self, name):
        """Let go of a key WindowPilot is holding (it lets go again itself later: that does nothing)."""
        vk = key_code(name)
        if vk is None or not self.ready():
            return False
        inp = _INPUT(type=1)
        inp.key = _KEY(vk, self.user32.MapVirtualKeyW(vk, 0), 0x0008 | 0x0002 | (0x0001 if vk in EXTENDED else 0), 0, 0)
        return self._send(inp)
