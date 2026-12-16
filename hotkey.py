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
# A door the bot opened isn't confirmed shut yet (storage trips). A stop then lets the bot close it first
# (up to DOOR_GRACE s; F8 again = stop right away): an open door lets raiders into that room.
door_open = threading.Event()
stopping = threading.Event()   # set while waiting for that door: the bot opens no new door
DOOR_GRACE = 25.0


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
            if stop_why and door_open.is_set():
                stopping.set()
                paused.clear()  # a paused bot couldn't close it
                print(f"\n*** {stop_why}: closing the open door first (F8 again = stop now) ***", flush=True)
                t_end, f8_was = time.time() + DOOR_GRACE, True
                while door_open.is_set() and time.time() < t_end:
                    f8 = down(VK_F8)
                    if f8 and not f8_was:
                        print("*** F8 again: stopping now. A DOOR MAY BE OPEN: close it in the game. ***", flush=True)
                        break
                    f8_was = f8
                    time.sleep(0.05)
                else:
                    if door_open.is_set():
                        print("*** couldn't close the door in time. A DOOR MAY BE OPEN: close it in the game. ***",
                              flush=True)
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
