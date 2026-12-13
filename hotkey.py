"""Global hotkeys, work even while the game has focus (Win32 GetAsyncKeyState polling, no packages):

  F8  stop: kills the bot at once (prints the timing report first)
  Pause/Break  pause / resume: the bot finishes its current action, then waits until pressed again

WindowPilot's hold_key/look actions are timed, so nothing stays held after a stop or pause.
"""
import ctypes
import os
import threading
import time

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
        while True:
            if down(VK_F8):
                print("\n*** F8 pressed: stopping the bot ***", flush=True)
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
