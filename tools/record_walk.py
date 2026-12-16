"""Record a walk you do yourself, so the bot can learn your house: the way you go, every door you open and
close, and every safe you open. Screenshots only: it never presses a key or moves the mouse.

  .venv\\Scripts\\python.exe tools\\record_walk.py               # then walk; press F8 when you're done
  .venv\\Scripts\\python.exe tools\\record_walk.py --key f       # if your interact key is F

Writes runs\\walk-<time>\\ (not touched by the runs cleanup): the frames (NNNNN.jpg, ~4 a second) and
walk.jsonl, one line per frame (time, minimap position, heading and where it came from, safe prompt /
safe screen showing) and one line per interact-key press (with the frame it happened at).
"""
import argparse
import ctypes
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cv2  # noqa: E402
import win32gui  # noqa: E402

import capture  # noqa: E402
import inventory  # noqa: E402
import minimap  # noqa: E402
from farm_bot import compass_heading  # noqa: E402

VK_F8 = 0x77
NAMED = {"tab": 0x09, "space": 0x20, "enter": 0x0D, "shift": 0x10, "ctrl": 0x11, "alt": 0x12, "capslock": 0x14,
         "backspace": 0x08, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21,
         "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}


def vk_of(key):
    key = key.lower()
    if key in NAMED:
        return NAMED[key]
    if len(key) == 1:
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit():
        return 0x6F + int(key[1:])
    raise SystemExit(f"unknown key {key!r}")


def pose(img, prev_h):
    """(heading, (east, north), source) or (None, None, None). Without the compass N, the minimap outline
    gives the heading up to 180 deg; the previous frame's heading (a quarter second ago) picks the side."""
    h, src = compass_heading(img), "compass"
    if h is None:
        o = minimap.outline(img)
        if o is None or prev_h is None:
            return None, None, None
        h, src = minimap.heading_from_outline(o[2], prev_h), "outline"
        if h is None:
            return None, None, None
    return h, minimap.position(img, h), src


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", default="e", help="your interact key")
    ap.add_argument("--minutes", type=float, default=20, help="stop by itself after this long")
    ap.add_argument("--fps", type=float, default=4)
    ap.add_argument("--out", help="folder to write (default runs\\walk-<time>)")
    ap.add_argument("--stop-file", help="stop when this file shows up (the app's Stop button)")
    a = ap.parse_args()
    hwnd = win32gui.FindWindow(None, "ROB RUN")
    if not hwnd:
        raise SystemExit("ROB RUN isn't open.")
    cap = capture.WindowCapture(hwnd)
    out = a.out or os.path.join(HERE, "runs", "walk-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(out, exist_ok=True)
    log = open(os.path.join(out, "walk.jsonl"), "w", encoding="utf-8")
    lock = threading.Lock()
    state = {"frame": 0, "stop": False}
    user32 = ctypes.windll.user32
    vk = vk_of(a.key)

    def keys():
        user32.GetAsyncKeyState(vk)
        user32.GetAsyncKeyState(VK_F8)
        was = False
        while not state["stop"]:
            if user32.GetAsyncKeyState(VK_F8) & 0x8000:
                state["stop"] = True
                break
            now = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            if now and not was:
                with lock:
                    log.write(json.dumps({"press": a.key, "t": round(time.time(), 3), "frame": state["frame"]}) + "\n")
                    log.flush()
                print(f"  {a.key.upper()} pressed (frame {state['frame']})", flush=True)
            was = now
            time.sleep(0.01)

    threading.Thread(target=keys, daemon=True).start()
    print(f"recording to {out}\nWalk your route now. Press F8 when you're done.", flush=True)
    t_end = time.time() + a.minutes * 60
    prev_h, last_note, safe_was = None, 0, False
    while not state["stop"] and time.time() < t_end:
        t0 = time.time()
        if a.stop_file and os.path.exists(a.stop_file):
            break
        if not win32gui.IsWindow(hwnd):
            print("the game closed", flush=True)
            break
        got = cap.grab_detection_frame()
        if got is None:
            time.sleep(0.5)
            continue
        img = got[0]
        h, p, src = pose(img, prev_h)
        prev_h = h if h is not None else prev_h
        sp, so = bool(inventory.safe_prompt(img)), bool(inventory.safe_open(img))
        with lock:
            state["frame"] += 1
            n = state["frame"]
            cv2.imwrite(os.path.join(out, f"{n:05d}.jpg"), img)
            log.write(json.dumps({"frame": n, "t": round(t0, 3), "heading": None if h is None else round(h, 1),
                                  "src": src, "pos": None if p is None else [round(p[0], 2), round(p[1], 2)],
                                  "safe_prompt": sp, "safe_open": so}) + "\n")
            log.flush()
        if so and not safe_was:
            print(f"  safe screen open at {p} (frame {n})", flush=True)
        safe_was = so
        if t0 - last_note >= 5:
            print(f"  frame {n}: pos {p}, heading {h} ({src})", flush=True)
            last_note = t0
        time.sleep(max(0.0, 1 / a.fps - (time.time() - t0)))
    state["stop"] = True
    log.close()
    print(f"done: {state['frame']} frames in {out}", flush=True)


if __name__ == "__main__":
    main()
