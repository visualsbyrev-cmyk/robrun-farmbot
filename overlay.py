"""In-game compact overlay: a small strip over ROB RUN showing what the bot is doing.

Started by app.py (Settings > In-game overlay). Styled like Rob Run Overlay's compact mode.
It never takes focus and mouse clicks go straight through it to the game, so it can't get in the
bot's way, and the bot's screenshots are of the game window itself, so the strip isn't in them.
It only shows while ROB RUN is the active window.
Where it sits comes from the app's settings (read with the status every 1.5 s): a preset spot, or a
custom one. "Move overlay" in the app makes the strip take the mouse (and show over the game even when
the app is in front) so it can be dragged; where it's dropped is sent back to the app and kept.

  ROBRUN_APP=http://127.0.0.1:47840  ROBRUN_TOKEN=...  pythonw overlay.py [top-right|top-middle|bottom-middle]
"""
import ctypes
import glob
import json
import os
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.request
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from apppid import app_gone  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.environ.get("ROBRUN_APP", "http://127.0.0.1:47840")
TOKEN = os.environ.get("ROBRUN_TOKEN", "")
CORNER = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "top-right"
DEMO = "--demo" in sys.argv  # show on the main screen even without the game (for testing)
GAME_TITLE = "ROB RUN"

KEY = "#010203"  # transparent colour (rounded corners)
BG, LINE = "#1c1a22", "#34313d"
INK, MUT, GOLD, ORANGE, GOOD, RED = "#f1eff6", "#a6a2b3", "#ffc531", "#ffb35c", "#6ee7a0", "#ff6b6b"

u = ctypes.windll.user32
u.FindWindowW.restype = wintypes.HWND
u.GetForegroundWindow.restype = wintypes.HWND
u.GetParent.restype = wintypes.HWND
u.GetParent.argtypes = [wintypes.HWND]
u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
u.IsIconic.argtypes = [wintypes.HWND]
u.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


def win_pos(h):
    r = wintypes.RECT()
    u.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top

state = {"s": None, "fail": 0}


def poll_status():
    while True:
        try:
            req = urllib.request.Request(APP + "/api/status", headers={"X-App-Token": TOKEN})
            with urllib.request.urlopen(req, timeout=3) as r:
                state["s"] = json.loads(r.read())
            state["fail"] = 0
            st = state["s"]
            if not st.get("settings", {}).get("overlay", True) and not st.get("overlay_move"):
                os._exit(0)  # switched off in the app
        except Exception:
            state["fail"] += 1
            if state["fail"] > 8:  # the app is gone: so are we
                os._exit(0)
        time.sleep(1.5)


def post(path, body):
    try:
        req = urllib.request.Request(APP + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"X-App-Token": TOKEN, "Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass


def game_rect(any_window=False):
    """(x, y, w, h) of the game's client area on screen, or None if it isn't the active window
    (any_window: or behind other windows, when the strip is being moved)."""
    if DEMO:
        return 100, 100, 1600, 900
    g = u.FindWindowW(None, GAME_TITLE)
    if not g or u.IsIconic(g) or (u.GetForegroundWindow() != g and not any_window):
        return None
    r = wintypes.RECT()
    u.GetClientRect(g, ctypes.byref(r))
    p = wintypes.POINT(0, 0)
    u.ClientToScreen(g, ctypes.byref(p))
    return p.x, p.y, r.right, r.bottom


def money(n):
    return "$" + f"{n:,}"


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    for f in glob.glob(os.path.join(HERE, "ui", "fonts", "Inter-*.ttf")):  # Inter for this process only
        ctypes.windll.gdi32.AddFontResourceExW(f, 0x10, 0)

    root = tk.Tk()
    root.title("ROB RUN Bot Overlay")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.attributes("-alpha", 0.95)
    root.attributes("-transparentcolor", KEY)
    root.configure(bg=KEY)
    sc = root.winfo_fpixels("1i") / 96.0  # Windows display scale
    fam = "Inter" if "Inter" in tkfont.families() else "Segoe UI"
    semi = "Inter SemiBold" if "Inter SemiBold" in tkfont.families() else fam
    F = {
        "state": tkfont.Font(family=fam, size=12, weight="bold"),
        "cap": tkfont.Font(family=semi, size=7),
        "val": tkfont.Font(family=fam, size=11, weight="bold"),
        "now": tkfont.Font(family=semi, size=9),
        "key": tkfont.Font(family=semi, size=7),
    }
    H = int(48 * sc)
    cv = tk.Canvas(root, height=H, width=10, bg=KEY, highlightthickness=0, bd=0)
    cv.pack()

    root.update_idletasks()
    hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
    ex = u.GetWindowLongW(hwnd, -20)
    # layered + click-through + never activated + no taskbar button
    u.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x08000000 | 0x80)
    u.ShowWindow(hwnd, 0)
    shown = {"v": False, "w": 0}
    drag = {"on": False, "mode": False, "dx": 0, "dy": 0, "gr": None, "local": None, "until": 0.0}
    moving = lambda: bool(state["s"] and state["s"].get("overlay_move"))

    def rrect(x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return cv.create_polygon(pts, smooth=True, **kw)

    def draw(s):
        cv.delete("all")
        p = lambda v: int(v * sc)
        x = p(16)
        cells = []
        st = s["state"] if s else "stopped"
        word = {"farming": "Farming", "paused": "Paused", "starting": "Starting", "stopped": "Stopped"}[st]
        if s and st == "farming" and s.get("mode") == "deposit":
            word = "Depositing"
        col = {"farming": GOLD, "starting": GOLD, "paused": ORANGE, "stopped": INK}[st]
        dot = {"farming": GOOD, "starting": ORANGE, "paused": ORANGE, "stopped": MUT}[st]
        cells.append(("state", word, col, dot))
        if s:
            cells.append(("cell", "HARVESTS", str(s["harvests"]), INK))
            S = s.get("schedule")
            if S and st != "stopped" and S.get("next_s") is not None:
                n = S["next_s"]
                cells.append(("cell", "NEXT TABLE", "now" if n <= 0 else f"{n // 60}:{n % 60:02d}", GOOD if n <= 0 else INK))
            if s.get("safe_value") is not None:
                cells.append(("cell", "SAFE", money(s["safe_value"]), GOLD))
            if st == "stopped":
                now = "Open the app to start" if not s["harvests"] else f"Last session: {s['harvests']} harvests"
            elif st == "paused":
                now = "Paused. Press Pause to resume"
            else:
                now = s["feed"][0]["text"] if s["feed"] else "Getting going…"
            if s.get("error") and st == "stopped":
                now, ncol = s["error"][:44], RED
            else:
                ncol = MUT
            now = now if len(now) <= 40 else now[:39] + "…"
            cells.append(("cell", "NOW", now, ncol))
        else:
            cells.append(("cell", "FARM BOT", "App not connected", MUT))
        if moving():
            cells[-1] = ("cell", "MOVE", "Drag me, then press Done in the app", GOLD)
        # measure
        items = []
        for c in cells:
            if c[0] == "state":
                w = p(14) + F["state"].measure(c[1])
            else:
                w = max(F["cap"].measure(c[1]), F["val" if c[1] != "NOW" else "now"].measure(c[2]))
            items.append((c, w))
        keyw = F["key"].measure("F8") + p(10)
        total = p(16) + sum(w for _, w in items) + p(28) * (len(items) - 1) + p(22) + keyw + F["key"].measure("stop") + p(6) + p(16)
        rrect(1, 1, total - 1, H - 1, p(14), fill=BG, outline=GOLD if moving() else LINE, width=2 if moving() else 1)
        for i, (c, w) in enumerate(items):
            if i:
                cv.create_line(x - p(14), p(12), x - p(14), H - p(12), fill=LINE)
            if c[0] == "state":
                cv.create_oval(x, H / 2 - p(4), x + p(8), H / 2 + p(4), fill=c[3], outline="")
                cv.create_text(x + p(14), H / 2, text=c[1], anchor="w", font=F["state"], fill=c[2])
            else:
                cv.create_text(x, p(15), text=c[1], anchor="w", font=F["cap"], fill=MUT)
                cv.create_text(x, p(32), text=c[2], anchor="w", font=F["val" if c[1] != "NOW" else "now"], fill=c[3])
            x += w + p(28)
        x += p(-6)
        kw = F["key"].measure("F8") + p(10)
        rrect(x, H / 2 - p(9), x + kw, H / 2 + p(9), p(5), fill="#2a2732", outline="#45414f")
        cv.create_text(x + kw / 2, H / 2, text="F8", font=F["key"], fill=INK)
        cv.create_text(x + kw + p(6), H / 2, text="stop", anchor="w", font=F["key"], fill=MUT)
        cv.config(width=total)
        return total

    def place(w, gr):
        """Screen (x, y) of the strip: a preset spot, or the custom one (centre x, top y in per mille)."""
        gx, gy, gw, gh = gr
        st = (state["s"] or {}).get("settings") or {}
        pos = st.get("overlay_pos", CORNER)
        if drag["local"] and time.time() < drag["until"]:
            pos, cx, ty = "custom", *drag["local"]  # just dropped: the app's copy may not be back yet
        else:
            cx, ty = st.get("overlay_x", 500), st.get("overlay_y", 60)
        if pos == "custom":
            x = gx + int(gw * cx / 1000) - w // 2
            y = gy + int(gh * ty / 1000)
        elif pos == "top-middle":
            x, y = gx + (gw - w) // 2, gy + int(gh * 0.085)
        elif pos == "bottom-middle":
            x, y = gx + (gw - w) // 2, gy + gh - H - int(gh * 0.13)
        else:  # top-right
            x, y = gx + gw - w - int(gh * 0.02), gy + int(gh * 0.05)
        return max(gx, min(x, gx + gw - w)), max(gy, min(y, gy + gh - H))  # always fully on the game

    def set_clickthrough(on):
        e = u.GetWindowLongW(hwnd, -20)
        u.SetWindowLongW(hwnd, -20, (e | 0x20) if on else (e & ~0x20))

    def press(ev):
        if moving():
            x, y = win_pos(hwnd)
            drag["dx"], drag["dy"] = ev.x_root - x, ev.y_root - y
            drag["on"] = True

    def motion(ev):
        if drag["on"] and drag["gr"]:
            gx, gy, gw, gh = drag["gr"]
            w = shown["w"]
            x = max(gx, min(ev.x_root - drag["dx"], gx + gw - w))
            y = max(gy, min(ev.y_root - drag["dy"], gy + gh - H))
            u.SetWindowPos(hwnd, wintypes.HWND(-1), x, y, w, H, 0x0010 | 0x0040)

    def release(ev):
        if not drag["on"]:
            return
        drag["on"] = False
        gr = drag["gr"]
        if gr:
            gx, gy, gw, gh = gr
            x, y = win_pos(hwnd)
            cx = round((x + shown["w"] / 2 - gx) * 1000 / gw)
            ty = round((y - gy) * 1000 / gh)
            drag["local"], drag["until"] = (cx, ty), time.time() + 6
            threading.Thread(target=post, args=("/api/overlay_pos", {"x": cx, "y": ty}), daemon=True).start()

    cv.bind("<ButtonPress-1>", press)
    cv.bind("<B1-Motion>", motion)
    cv.bind("<ButtonRelease-1>", release)

    def tick():
        if app_gone():  # the app was closed or ended in Task Manager: go with it, at once
            os._exit(0)
        try:
            s = state["s"]
            mv = moving()
            if mv != drag["mode"]:  # entering/leaving move mode: take the mouse, or let clicks through again
                set_clickthrough(not mv)
                cv.config(cursor="fleur" if mv else "")
                drag["mode"] = mv
            gr = game_rect(any_window=mv)
            drag["gr"] = gr
            if gr is None or state["fail"] >= 2:  # no game in front, or the app stopped answering
                if shown["v"]:
                    u.ShowWindow(hwnd, 0)
                    shown["v"] = False
            elif not drag["on"]:
                w = draw(s)
                shown["w"] = w
                x, y = place(w, gr)
                # topmost, no activation, show
                u.SetWindowPos(hwnd, wintypes.HWND(-1), x, y, w, H, 0x0010 | 0x0040)
                shown["v"] = True
        except Exception:
            pass
        root.after(250 if drag["mode"] else 700, tick)

    threading.Thread(target=poll_status, daemon=True).start()
    root.after(300, tick)
    root.mainloop()


if __name__ == "__main__":
    main()
