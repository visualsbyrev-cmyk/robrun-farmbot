"""A throwaway test window for scripts/test_multi.py: a text box, placed off-screen and shown
WITHOUT activation, so tests never steal focus from what you're doing (or playing).

usage: python scripts/_testwin.py "<title>" [seconds=90]
"""
import sys
import time

import win32api
import win32con
import win32gui

TITLE = sys.argv[1]
LIFE = float(sys.argv[2]) if len(sys.argv) > 2 else 90.0


def wndproc(hwnd, msg, wp, lp):
    if msg == win32con.WM_CLOSE:
        win32gui.DestroyWindow(hwnd)
        return 0
    if msg == win32con.WM_DESTROY:
        win32gui.PostQuitMessage(0)
        return 0
    return win32gui.DefWindowProc(hwnd, msg, wp, lp)


wc = win32gui.WNDCLASS()
wc.hInstance = win32api.GetModuleHandle(None)
wc.lpszClassName = "WPTestWindow"
wc.lpfnWndProc = wndproc
wc.hbrBackground = win32gui.GetStockObject(win32con.WHITE_BRUSH)
try:
    win32gui.RegisterClass(wc)
except win32gui.error:
    pass

hwnd = win32gui.CreateWindowEx(
    win32con.WS_EX_NOACTIVATE, "WPTestWindow", TITLE,
    win32con.WS_OVERLAPPEDWINDOW, -4000, -4000, 520, 220, 0, 0, wc.hInstance, None)
edit = win32gui.CreateWindowEx(
    win32con.WS_EX_CLIENTEDGE, "EDIT", "",
    win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.ES_AUTOHSCROLL,
    20, 20, 460, 30, hwnd, 0, wc.hInstance, None)
win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
print(hwnd, edit, flush=True)

end = time.time() + LIFE
while time.time() < end:
    if not win32gui.IsWindow(hwnd):
        break
    win32gui.PumpWaitingMessages()
    time.sleep(0.01)
if win32gui.IsWindow(hwnd):
    win32gui.DestroyWindow(hwnd)
