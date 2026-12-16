"""Global hotkeys, work even while the game has focus (Win32 GetAsyncKeyState polling, no packages):

  F8  stop: kills the bot at once (prints the timing report first)
  Pause/Break  pause / resume: the bot finishes its current action, then waits until pressed again

The app (app.py) controls the bot the same way through a small file named in ROBRUN_CONTROL:
it writes "pause", "run" or "stop" into it. If the app itself ends (closed, or End task), the bot
stops too (apppid.py), so it never keeps farming with no window to stop it.

WindowPilot's hold_key/look actions are timed, so nothing stays held after a stop or pause.
"""
import ctypes
import os
import threading
import time

from apppid import app_gone

VK_F8, VK_PAUSE = 0x77, 0x13
paused = threading.Event()  # set = paused


def start(on_stop=None):
    user32 = ctypes.windll.user32

    def down(vk):
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def loop():
        user32.GetAsyncKeyState(VK_F8)  # clear stale "was pressed" bits
        user32.GetAsyncKeyState(VK_PAUSE)
        p_was = False
        ctl = os.environ.get("ROBRUN_CONTROL")
        ctl_seen = None
        while True:
            stop_why = "F8 pressed" if down(VK_F8) else ("The app was closed" if app_gone() else None)
            if ctl:
                try:
                    cmd = open(ctl, encoding="utf-8").read().strip()
                except OSError:
                    cmd = ""
                if cmd != ctl_seen:
                    ctl_seen = cmd
                    if cmd == "stop":
                        stop_why = "Stop pressed in the app"
                    elif cmd == "pause" and not paused.is_set():
                        paused.set()
                        print("\n*** Paused from the app ***", flush=True)
                    elif cmd == "run" and paused.is_set():
                        paused.clear()
                        print("\n*** Resumed from the app ***", flush=True)
            if stop_why:
                print(f"\n*** {stop_why}: stopping the bot ***", flush=True)
                try:
                    if on_stop:
                        on_stop()
                finally:
                    os._exit(0)
            p = down(VK_PAUSE)
            if p and not p_was:
                if paused.is_set():
                    paused.clear()
                    print("\n*** Pause key: resumed ***", flush=True)
                else:
                    paused.set()
                    print("\n*** Pause key: paused (press Pause again to resume, F8 to stop) ***", flush=True)
            p_was = p
            time.sleep(0.05)

    threading.Thread(target=loop, daemon=True).start()
    print("hotkeys: F8 stop, Pause/Break pause/resume", flush=True)
