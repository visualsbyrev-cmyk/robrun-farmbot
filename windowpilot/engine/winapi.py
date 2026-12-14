"""Low-level Win32 helpers: window listing, background capture, background input.

Coordinates in this module are always *physical client pixels* of the target
top-level window (0,0 = top-left of its client area). Scaling to/from
screenshot pixels happens in server.py.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import win32api
import win32con
import win32gui
import win32ui
from PIL import Image

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")


# --------------------------------------------------------------------------- DPI
def make_dpi_aware() -> None:
    """Per-monitor-v2 awareness so every rect we read is in physical pixels."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            user32.SetProcessDPIAware()


# ----------------------------------------------------------------- window list
def _is_cloaked(hwnd: int) -> bool:
    val = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(val), ctypes.sizeof(val))
    return val.value != 0


def process_path(hwnd: int) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def process_name(hwnd: int) -> str:
    return process_path(hwnd).rsplit("\\", 1)[-1] or "?"


def list_windows() -> list[dict]:
    out: list[dict] = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd)
        if not title or _is_cloaked(hwnd):
            return True
        if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
            # owned popups (tooltips, dialogs) are reachable via their owner
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if not ex & win32con.WS_EX_APPWINDOW:
                return True
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        path = process_path(hwnd)
        out.append({
            "hwnd": hwnd,
            "title": title,
            "process": path.rsplit("\\", 1)[-1] or "?",
            "path": path,
            "class": win32gui.GetClassName(hwnd),
            "minimized": bool(win32gui.IsIconic(hwnd)),
            "size": [r - l, b - t],
        })
        return True

    win32gui.EnumWindows(cb, None)
    return out


def is_window(hwnd: int) -> bool:
    return bool(hwnd) and bool(win32gui.IsWindow(hwnd))


def client_origin(hwnd: int) -> tuple[int, int]:
    """Screen position of the client area's top-left corner."""
    return win32gui.ClientToScreen(hwnd, (0, 0))


def client_size(hwnd: int) -> tuple[int, int]:
    l, t, r, b = win32gui.GetClientRect(hwnd)
    return r - l, b - t


def restore_no_activate(hwnd: int) -> None:
    """Un-minimize without stealing focus (SW_SHOWNOACTIVATE)."""
    win32gui.ShowWindow(hwnd, 4)


# --------------------------------------------------------------------- capture
def capture_client(hwnd: int) -> Image.Image:
    """Capture the window's client area even if other windows cover it.

    Uses PrintWindow(PW_RENDERFULLCONTENT) so DirectX/Chromium/WinUI content is
    included. Minimized windows have nothing to render and raise an error.
    """
    if win32gui.IsIconic(hwnd):
        raise RuntimeError("Window is minimized; call restore_window first (it won't steal focus).")
    wl, wt, wr, wb = win32gui.GetWindowRect(hwnd)
    ww, wh = wr - wl, wb - wt
    if ww <= 0 or wh <= 0:
        raise RuntimeError("Window has no visible size.")

    hwnd_dc = win32gui.GetWindowDC(hwnd)
    mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
    mem_dc = mfc_dc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfc_dc, ww, wh)
    mem_dc.SelectObject(bmp)
    try:
        ok = user32.PrintWindow(wintypes.HWND(hwnd), wintypes.HDC(mem_dc.GetSafeHdc()), 2)
        bits = bmp.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (ww, wh), bits, "raw", "BGRX", 0, 1)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)
    if not ok:
        raise RuntimeError("PrintWindow failed for this window.")

    cx, cy = client_origin(hwnd)
    cw, ch = client_size(hwnd)
    ox, oy = cx - wl, cy - wt
    return img.crop((ox, oy, ox + cw, oy + ch))


def list_displays() -> list[dict]:
    out = []
    for i, (hmon, _hdc, rect) in enumerate(win32api.EnumDisplayMonitors()):
        info = win32api.GetMonitorInfo(hmon)
        l, t, r, b = rect
        out.append({"index": i, "rect": [l, t, r, b], "size": [r - l, b - t],
                    "primary": bool(info.get("Flags", 0) & 1), "device": info.get("Device")})
    return out


def capture_display(index: int) -> tuple[Image.Image, tuple[int, int]]:
    from PIL import ImageGrab
    displays = list_displays()
    if not 0 <= index < len(displays):
        raise ValueError(f"No display {index}; have {len(displays)}.")
    l, t, r, b = displays[index]["rect"]
    return ImageGrab.grab(bbox=(l, t, r, b), all_screens=True), (l, t)


# --------------------------------------------------------------- hit testing
class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, POINT, wintypes.UINT]
user32.ChildWindowFromPointEx.restype = wintypes.HWND
CWP_FLAGS = 0x0001 | 0x0002 | 0x0004  # skip invisible / disabled / transparent


def deepest_child(hwnd: int, x: int, y: int) -> tuple[int, int, int]:
    """Return (child_hwnd, x, y) with coords converted to that child's client space."""
    cur, cx, cy = hwnd, x, y
    for _ in range(32):
        child = user32.ChildWindowFromPointEx(cur, POINT(cx, cy), CWP_FLAGS)
        child = int(child or 0)
        if not child or child == cur:
            break
        sx, sy = win32gui.ClientToScreen(cur, (cx, cy))
        cx, cy = win32gui.ScreenToClient(child, (sx, sy))
        cur = child
    return cur, cx, cy


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND), ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND), ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND), ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]


def focused_child(hwnd: int) -> int:
    """The control that has keyboard focus *inside the target's thread* (works in background)."""
    tid = user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if user32.GetGUIThreadInfo(tid, ctypes.byref(info)) and info.hwndFocus:
        f = int(info.hwndFocus)
        # only accept focus that lives inside our target window
        if f == hwnd or win32gui.IsChild(hwnd, f):
            return f
    return hwnd


# --------------------------------------------------------- background input
def _lp(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _post(hwnd: int, msg: int, wp: int, lp: int) -> None:
    win32api.PostMessage(hwnd, msg, wp, lp)


BUTTONS = {
    "left": (win32con.WM_LBUTTONDOWN, win32con.WM_LBUTTONUP, win32con.WM_LBUTTONDBLCLK, win32con.MK_LBUTTON),
    "right": (win32con.WM_RBUTTONDOWN, win32con.WM_RBUTTONUP, win32con.WM_RBUTTONDBLCLK, win32con.MK_RBUTTON),
    "middle": (win32con.WM_MBUTTONDOWN, win32con.WM_MBUTTONUP, win32con.WM_MBUTTONDBLCLK, win32con.MK_MBUTTON),
}


def bg_click(hwnd: int, x: int, y: int, button: str = "left", count: int = 1) -> int:
    down, up, dbl, mk = BUTTONS[button]
    child, cx, cy = deepest_child(hwnd, x, y)
    lp = _lp(cx, cy)
    _post(child, win32con.WM_MOUSEMOVE, 0, lp)
    for i in range(count):
        _post(child, dbl if i == 1 else down, mk, lp)
        time.sleep(0.02)
        _post(child, up, 0, lp)
        time.sleep(0.03)
    return child


def bg_move(hwnd: int, x: int, y: int) -> None:
    child, cx, cy = deepest_child(hwnd, x, y)
    _post(child, win32con.WM_MOUSEMOVE, 0, _lp(cx, cy))


def bg_drag(hwnd: int, x0: int, y0: int, x1: int, y1: int, steps: int = 12) -> None:
    child, cx, cy = deepest_child(hwnd, x0, y0)
    sx0, sy0 = win32gui.ClientToScreen(hwnd, (x0, y0))
    sx1, sy1 = win32gui.ClientToScreen(hwnd, (x1, y1))
    _post(child, win32con.WM_MOUSEMOVE, 0, _lp(cx, cy))
    _post(child, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, _lp(cx, cy))
    for i in range(1, steps + 1):
        sx = sx0 + (sx1 - sx0) * i // steps
        sy = sy0 + (sy1 - sy0) * i // steps
        px, py = win32gui.ScreenToClient(child, (sx, sy))
        _post(child, win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON, _lp(px, py))
        time.sleep(0.015)
    px, py = win32gui.ScreenToClient(child, (sx1, sy1))
    _post(child, win32con.WM_LBUTTONUP, 0, _lp(px, py))


def bg_scroll(hwnd: int, x: int, y: int, dy: int = 0, dx: int = 0) -> None:
    """dy > 0 scrolls down, dx > 0 scrolls right. Units are wheel notches."""
    child, _, _ = deepest_child(hwnd, x, y)
    sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
    lp = _lp(sx, sy)
    for _ in range(abs(dy)):
        delta = -120 if dy > 0 else 120
        _post(child, win32con.WM_MOUSEWHEEL, (delta & 0xFFFF) << 16, lp)
        time.sleep(0.02)
    for _ in range(abs(dx)):
        delta = 120 if dx > 0 else -120
        _post(child, 0x020E, (delta & 0xFFFF) << 16, lp)  # WM_MOUSEHWHEEL
        time.sleep(0.02)


def bg_type(hwnd: int, text: str) -> int:
    target = focused_child(hwnd)
    for ch in text:
        if ch == "\n":
            _key_msg(target, win32con.VK_RETURN, down=True)
            _post(target, win32con.WM_CHAR, 13, 1)
            _key_msg(target, win32con.VK_RETURN, down=False)
        else:
            code = ord(ch)
            if code > 0xFFFF:  # surrogate pair
                code -= 0x10000
                _post(target, win32con.WM_CHAR, 0xD800 + (code >> 10), 1)
                _post(target, win32con.WM_CHAR, 0xDC00 + (code & 0x3FF), 1)
            else:
                _post(target, win32con.WM_CHAR, code, 1)
        time.sleep(0.004)
    return target


# ------------------------------------------------------------------------ keys
VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "space": 0x20,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "capslock": 0x14, "printscreen": 0x2C, "menu": 0x5D, "apps": 0x5D,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
EXTENDED = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B, 0x5D}
MODIFIERS = {0x11, 0x10, 0x12, 0x5B}


def parse_combo(combo: str) -> list[int]:
    keys = []
    for part in combo.lower().replace(" ", "").split("+"):
        if part in VK:
            keys.append(VK[part])
        elif len(part) == 1:
            vk = win32api.VkKeyScan(part) & 0xFF
            if vk == 0xFF:
                raise ValueError(f"Unknown key: {part!r}")
            keys.append(vk)
        else:
            raise ValueError(f"Unknown key: {part!r}. Known: {', '.join(sorted(VK))}, or a single character.")
    return keys


def _key_msg(hwnd: int, vk: int, down: bool, alt_held: bool = False) -> None:
    scan = win32api.MapVirtualKey(vk, 0)
    lp = 1 | (scan << 16)
    if vk in EXTENDED:
        lp |= 1 << 24
    if alt_held:
        lp |= 1 << 29
    if not down:
        lp |= (1 << 30) | (1 << 31)
    if alt_held or vk == 0x12:
        msg = win32con.WM_SYSKEYDOWN if down else win32con.WM_SYSKEYUP
    else:
        msg = win32con.WM_KEYDOWN if down else win32con.WM_KEYUP
    _post(hwnd, msg, vk, lp)


def bg_key(hwnd: int, combo: str) -> int:
    keys = parse_combo(combo)
    target = focused_child(hwnd)
    alt = 0x12 in keys
    for vk in keys:
        _key_msg(target, vk, True, alt_held=alt and vk != 0x12)
        time.sleep(0.01)
    for vk in reversed(keys):
        _key_msg(target, vk, False, alt_held=alt and vk != 0x12)
        time.sleep(0.01)
    return target


# ------------------------------------------------- foreground fallback input
# Real SendInput-style input. Needed for games / apps that ignore posted
# messages, and for modifier combos. It briefly focuses the target, then puts
# your previous window and cursor back -- unless that window opted out by setting
# the window property "WindowPilot.NoRestore" (e.g. a bot's own control panel:
# focus should stay on the game it drives, not bounce back to the panel).
NO_RESTORE_PROP = "WindowPilot.NoRestore"


def _wants_no_restore(hwnd: int) -> bool:
    try:
        ctypes.windll.user32.GetPropW.restype = ctypes.c_void_p
        ctypes.windll.user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        return bool(ctypes.windll.user32.GetPropW(hwnd, NO_RESTORE_PROP))
    except Exception:
        return False


class _Foreground:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd

    def __enter__(self):
        self.prev_fg = win32gui.GetForegroundWindow()
        self.prev_pos = win32api.GetCursorPos()
        if self.prev_fg != self.hwnd:
            # Tapping Alt lifts the foreground lock so SetForegroundWindow succeeds.
            win32api.keybd_event(0x12, 0, 0, 0)
            win32api.keybd_event(0x12, 0, win32con.KEYEVENTF_KEYUP, 0)
            try:
                win32gui.SetForegroundWindow(self.hwnd)
            except Exception:
                pass
            time.sleep(0.08)
        return self

    def __exit__(self, *exc):
        time.sleep(0.05)
        try:
            win32api.SetCursorPos(self.prev_pos)
            if (self.prev_fg and self.prev_fg != self.hwnd and win32gui.IsWindow(self.prev_fg)
                    and not _wants_no_restore(self.prev_fg)):
                win32api.keybd_event(0x12, 0, 0, 0)
                win32api.keybd_event(0x12, 0, win32con.KEYEVENTF_KEYUP, 0)
                win32gui.SetForegroundWindow(self.prev_fg)
        except Exception:
            pass
        return False


_MOUSE = {
    "left": (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP),
    "right": (win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP),
    "middle": (win32con.MOUSEEVENTF_MIDDLEDOWN, win32con.MOUSEEVENTF_MIDDLEUP),
}


def fg_click(hwnd: int, x: int, y: int, button: str = "left", count: int = 1,
             modifiers: str = "") -> None:
    """Real click. `modifiers` like 'ctrl' or 'ctrl+shift' are held (scan codes) during the
    click, e.g. ctrl+click for a game's quick-transfer. The button is held ~40 ms so games
    that poll once per frame see it."""
    sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
    down, up = _MOUSE[button]
    mods = parse_combo(modifiers) if modifiers else []
    with _Foreground(hwnd):
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.05)
        for vk in mods:
            _send_scan(vk, up=False)
        if mods:
            time.sleep(0.05)
        try:
            for _ in range(count):
                win32api.mouse_event(down, 0, 0, 0, 0)
                time.sleep(0.04)
                win32api.mouse_event(up, 0, 0, 0, 0)
                time.sleep(0.05)
        finally:
            for vk in reversed(mods):
                _send_scan(vk, up=True)


def fg_drag(hwnd: int, x0: int, y0: int, x1: int, y1: int, steps: int = 15) -> None:
    sx0, sy0 = win32gui.ClientToScreen(hwnd, (x0, y0))
    sx1, sy1 = win32gui.ClientToScreen(hwnd, (x1, y1))
    with _Foreground(hwnd):
        win32api.SetCursorPos((sx0, sy0))
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        for i in range(1, steps + 1):
            win32api.SetCursorPos((sx0 + (sx1 - sx0) * i // steps, sy0 + (sy1 - sy0) * i // steps))
            time.sleep(0.015)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def fg_scroll(hwnd: int, x: int, y: int, dy: int = 0, dx: int = 0) -> None:
    sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
    with _Foreground(hwnd):
        win32api.SetCursorPos((sx, sy))
        if dy:
            win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, -120 * dy, 0)
        if dx:
            win32api.mouse_event(0x01000, 0, 0, 120 * dx, 0)  # MOUSEEVENTF_HWHEEL


class _KBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KBDINPUT), ("mi", _MOUSEINPUT), ("_pad", ctypes.c_byte * 32)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send_unicode(text: str) -> None:
    data = text.replace("\n", "\r").encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    for u in units:
        for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE, | KEYUP
            inp = _INPUT(type=1)
            inp.ki = _KBDINPUT(0, u, flags, 0, 0)
            user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
        time.sleep(0.003)


def fg_type(hwnd: int, text: str) -> None:
    with _Foreground(hwnd):
        _send_unicode(text)


_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_SCANCODE = 0x0008


def _send_scan(vk: int, up: bool) -> None:
    """Real hardware-style key event: games that read raw input / DirectInput look at the
    scan code and ignore virtual-key-only events (keybd_event with scan 0)."""
    scan = win32api.MapVirtualKey(vk, 0)  # MAPVK_VK_TO_VSC
    flags = _KEYEVENTF_SCANCODE
    if vk in EXTENDED:
        flags |= _KEYEVENTF_EXTENDEDKEY
    if up:
        flags |= _KEYEVENTF_KEYUP
    inp = _INPUT(type=1)
    inp.ki = _KBDINPUT(vk, scan, flags, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def _press_scan(keys: list[int], hold: float) -> None:
    for vk in keys:
        _send_scan(vk, up=False)
        time.sleep(0.015)
    time.sleep(hold)
    for vk in reversed(keys):
        _send_scan(vk, up=True)
        time.sleep(0.015)


def fg_key(hwnd: int, combo: str, hold: float = 0.06) -> None:
    """Tap a key/combo. Held ~60 ms so games polling once per frame don't miss it."""
    keys = parse_combo(combo)
    with _Foreground(hwnd):
        _press_scan(keys, hold)


def fg_hold(hwnd: int, combo: str, seconds: float) -> None:
    """Hold a key/combo down for `seconds` (e.g. 'w' to walk, 'e' for hold-to-interact)."""
    keys = parse_combo(combo)
    with _Foreground(hwnd):
        _press_scan(keys, seconds)


def _mouse_rel(dx: int, dy: int) -> None:
    inp = _INPUT(type=0)  # INPUT_MOUSE
    inp.mi = _MOUSEINPUT(dx, dy, 0, 0x0001, 0, 0)  # MOUSEEVENTF_MOVE (relative, raw counts)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def fg_look(hwnd: int, dx: int, dy: int = 0, duration: float = 0.25) -> None:
    """Relative mouse movement (what FPS/3rd-person games read for camera turning),
    spread over `duration` seconds in small steps so per-frame input isn't clamped.
    The real cursor position is restored afterwards by _Foreground."""
    steps = max(1, int(duration / 0.01))
    sx = sy = 0
    with _Foreground(hwnd):
        for i in range(1, steps + 1):
            tx, ty = round(dx * i / steps), round(dy * i / steps)
            _mouse_rel(tx - sx, ty - sy)
            sx, sy = tx, ty
            time.sleep(duration / steps)


# ------------------------------------------------------------------ clipboard
def read_clipboard() -> str:
    import win32clipboard
    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return ""
    finally:
        win32clipboard.CloseClipboard()


def write_clipboard(text: str) -> None:
    import win32clipboard
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()
