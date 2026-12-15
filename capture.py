"""Fast screenshots of the game window, taken in this process (no WindowPilot round trip).

WindowPilot's screenshot captures the window, shrinks it, JPEG-encodes it, sends it over MCP and the bot
decodes it again: ~175 ms. Capturing here with the same Windows call (PrintWindow with full-content
rendering, which works for DirectX games and windows behind others) is ~120 ms at 2560x1440 and skips the
JPEG. Falls back to WindowPilot's screenshot when it fails (returns None).
"""
import ctypes
from ctypes import windll

import cv2
import numpy as np

DPI_AWARE = False
try:  # real pixel sizes on scaled displays (125 %, 150 %): must happen before any window call
    DPI_AWARE = windll.shcore.SetProcessDpiAwareness(2) == 0  # S_OK (fails if already set some other way)
except Exception:
    pass

import win32gui  # noqa: E402  (pywin32, installed with the WindowPilot engine)
import win32ui  # noqa: E402

PW_CLIENTONLY, PW_RENDERFULLCONTENT = 0x1, 0x2


def engine_scale(w, h):
    """The scale WindowPilot applies to its screenshots (server._fit_scale): click coordinates are in
    that image's pixels."""
    if w <= 0 or h <= 0:
        return 1.0
    return min(1.0, 1568 / max(w, h), (1_150_000 / (w * h)) ** 0.5)


class WindowCapture:
    def __init__(self, hwnd: int):
        self.hwnd = int(hwnd)

    def client_size(self):
        l, t, r, b = win32gui.GetClientRect(self.hwnd)
        return r - l, b - t

    def grab(self):
        """BGR image of the client area at full resolution, or None (minimized, closed, black frame)."""
        hdc = src = mem = bmp = None
        try:
            w, h = self.client_size()
            if w < 64 or h < 64:
                return None
            hdc = win32gui.GetWindowDC(self.hwnd)
            src = win32ui.CreateDCFromHandle(hdc)
            mem = src.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            bmp.CreateCompatibleBitmap(src, w, h)
            mem.SelectObject(bmp)
            ok = windll.user32.PrintWindow(self.hwnd, mem.GetSafeHdc(), PW_CLIENTONLY | PW_RENDERFULLCONTENT)
            a = np.frombuffer(bmp.GetBitmapBits(True), dtype=np.uint8).reshape(h, w, 4)[:, :, :3].copy()
            if not ok or a[::16, ::16].max() < 8:  # failed or an all-black frame
                return None
            return a
        except Exception:
            return None
        finally:  # always free the GDI objects (a leak per frame would add up over a night)
            try:
                if bmp is not None:
                    win32gui.DeleteObject(bmp.GetHandle())
                if mem is not None:
                    mem.DeleteDC()
                if src is not None:
                    src.DeleteDC()
                if hdc is not None:
                    win32gui.ReleaseDC(self.hwnd, hdc)
            except Exception:
                pass

    def grab_detection_frame(self, size=(1430, 804)):
        """(frame resized to the detection size, fx) where fx = WindowPilot-image px per detection px,
        so clicks can still be sent in WindowPilot coordinates. None if the capture failed."""
        a = self.grab()
        if a is None:
            return None
        h, w = a.shape[:2]
        # Same treatment as WindowPilot's screenshots (bicubic resize + JPEG q85): every detector was tuned
        # on those, and a sharper frame shifts some scores (the compass N stopped matching). Measured live:
        # 0 differences in 40 frames (icons, menus, compass, minimap); ~30 ms for this step.
        img = cv2.resize(a, size, interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        fx = round(w * engine_scale(w, h)) / size[0]
        return img, fx
