"""Reading the ROB RUN bag / safe screens (1430x804 WindowPilot screenshots of a 2560x1440 window).

The BAG panel sits at the same place whether opened with Tab or next to an open safe:
6 columns x 9 rows of slots, pitch 57 px, first slot centre (858, 170).
Slot states: empty (flat), locked (grey X, low texture), item (icon, high texture).
"""
import os

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
_T = lambda n: cv2.imread(os.path.join(HERE, "templates", n))  # noqa: E731
SAFE_HEADER = _T("safe_header.png")
BAG_HEADER = _T("bag_header.png")
WEED = cv2.cvtColor(_T("weed_item.png"), cv2.COLOR_BGR2GRAY)
LOCKED_X = cv2.cvtColor(_T("locked_x.png"), cv2.COLOR_BGR2GRAY)

BAG_X0, BAG_Y0, PITCH, COLS, ROWS = 858, 170, 57, 6, 9


def _present(img, tpl, region, thresh=0.8) -> bool:
    x0, y0, x1, y1 = region
    roi = img[y0:y1, x0:x1]
    return cv2.minMaxLoc(cv2.matchTemplate(roi, tpl, cv2.TM_CCOEFF_NORMED))[1] >= thresh


def safe_open(img) -> bool:
    """The LARGE SAFE panel is showing."""
    return _present(img, SAFE_HEADER, (430, 100, 560, 145))


def bag_open(img) -> bool:
    """The BAG panel is showing (Tab, or at the safe)."""
    return _present(img, BAG_HEADER, (810, 100, 890, 145))


def bag_slots(img):
    """[(row, col, x, y, state, is_weed)] with state in {'empty', 'locked', 'item'}.
    Locked slots come as whole rows at the bottom of the bag, each showing an X; the panel is
    see-through, so a row counts as locked when most of its slots show the X."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = []
    for r in range(ROWS):
        y = BAG_Y0 + PITCH * r
        xs = [BAG_X0 + PITCH * c for c in range(COLS)]
        xscores = [cv2.minMaxLoc(cv2.matchTemplate(g[y - 26:y + 26, x - 26:x + 26], LOCKED_X,
                                                   cv2.TM_CCOEFF_NORMED))[1] for x in xs]
        row_locked = sum(v >= 0.45 for v in xscores) >= COLS // 2
        for c, x in enumerate(xs):
            sd = float(g[y - 22:y + 22, x - 22:x + 22].std())
            if row_locked:
                state = "locked"
            elif sd >= 15:
                state = "item"
            else:
                state = "empty"
            weed = False
            if state == "item":
                roi = g[y - 28:y + 28, x - 28:x + 28]
                weed = cv2.minMaxLoc(cv2.matchTemplate(roi, WEED, cv2.TM_CCOEFF_NORMED))[1] >= 0.8
            out.append((r, c, x, y, state, weed))
    return out


def bag_summary(img) -> dict:
    s = bag_slots(img)
    return {
        "free": sum(1 for t in s if t[4] == "empty"),
        "usable": sum(1 for t in s if t[4] != "locked"),
        "weed": [(t[2], t[3]) for t in s if t[5]],
        "other_items": sum(1 for t in s if t[4] == "item" and not t[5]),
    }


SAFE_X0 = 481  # safe grid: same pitch/rows as the bag, first slot centre (481, 170)


def safe_empty_slot(img):
    """Centre (x, y) of the first empty slot in the open safe's visible grid, or None."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    for r in range(ROWS):
        for c in range(COLS):
            x, y = SAFE_X0 + PITCH * c, BAG_Y0 + PITCH * r
            if float(g[y - 22:y + 22, x - 22:x + 22].std()) < 15:
                return (x, y)
    return None


# ---- safe door (world object, no icon): multi-scale match of door templates cut from screenshots
import glob  # noqa: E402
DOORS = [cv2.imread(f) for f in sorted(glob.glob(os.path.join(HERE, "templates", "safe_door_*.png")))]
SAFE_MENU = _T("safe_menu.png")   # "LARGE SAFE" prompt header shown when E would open the safe
DOOR_THRESH = 0.70


def safe_prompt(img) -> bool:
    """The 'LARGE SAFE  [E] Open' prompt is showing: pressing E now opens the safe."""
    return _present(img, SAFE_MENU, (700, 400, 960, 520), 0.8)


def find_safe_door(img):
    """Best (score, x, y, w, h) of the safe door, or None. Uses farm_bot's coarse-to-fine matcher."""
    from farm_bot import find
    best = None
    for t in DOORS:
        for h in find(img, t, (0.35, 0.45, 0.55, 0.7, 0.85, 1.0, 1.2), DOOR_THRESH, best_only=True):
            if best is None or h[0] > best[0]:
                best = h
    return best


def find_safe_door_slow(img):
    """Original full-size version (reference)."""
    best = None
    for t in DOORS:
        for s in (0.35, 0.45, 0.55, 0.7, 0.85, 1.0, 1.2):
            tt = cv2.resize(t, None, fx=s, fy=s)
            if tt.shape[0] >= img.shape[0] or tt.shape[1] >= img.shape[1]:
                continue
            res = cv2.matchTemplate(img, tt, cv2.TM_CCOEFF_NORMED)
            _, sc, _, (x, y) = cv2.minMaxLoc(res)
            if sc >= DOOR_THRESH and (best is None or sc > best[0]):
                best = (float(sc), x, y, tt.shape[1], tt.shape[0])
    return best


def find_blueprint(img):
    """The blue blueprint poster on the wall next to the safe: (x, y, w, h) or None.
    Used as a landmark when the safe itself is hidden behind a pillar."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (95, 120, 90), (118, 255, 255))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(m)
    best = None
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in st[i])
        if a < 1500 or w < h * 1.1 or a / (w * h) < 0.5:
            continue
        if best is None or a > best[2] * best[3]:
            best = (x, y, w, h)
    return best


QWEN = os.environ.get("ROBRUN_QWEN", "")  # optional Ollama vision model (e.g. qwen3.5:4b); empty = Qwen off
QWEN_TIMEOUT = 20  # s: a stalled answer counts as "not found" instead of freezing the bot
_ASK_FOUND = ("Image of a video game. Is there a tall black metal SAFE (a dark cabinet-like strongbox with a "
              "dial/keypad and the letters RS) visible? Answer ONLY JSON: {\"found\": true/false}")
_ASK_BOX = ('Locate the black metal safe (tall dark strongbox with a keypad, letters "RS") in this game '
            'screenshot. Output ONLY JSON: {"bbox_2d": [x1, y1, x2, y2]}')


_QWEN_FAILS = [0, 0.0]  # consecutive timeouts, skip-until time


def _qwen(img, prompt, max_tokens=None):
    """Ask Qwen; after 2 timeouts in a row (GPU busy with the game) skip it for 10 minutes."""
    import time
    if not QWEN:
        raise RuntimeError("qwen off (set ROBRUN_QWEN to a model name to use it)")
    if time.time() < _QWEN_FAILS[1]:
        raise TimeoutError("qwen skipped (timed out repeatedly; GPU busy)")
    try:
        out = _qwen_call(img, prompt, max_tokens)
        _QWEN_FAILS[0] = 0
        return out
    except Exception as e:
        if "timed out" in str(e).lower():
            _QWEN_FAILS[0] += 1
            if _QWEN_FAILS[0] >= 2:
                _QWEN_FAILS[1] = time.time() + 600
                _QWEN_FAILS[0] = 0
        raise


def _qwen_call(img, prompt, max_tokens=None):
    import base64
    import json
    import urllib.request
    _, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    body = {"model": QWEN, "stream": False, "think": False, "format": "json", "keep_alive": "30m",
            "options": {"temperature": 0, **({"num_predict": max_tokens} if max_tokens else {})},
            "messages": [{"role": "user", "content": prompt, "images": [base64.b64encode(jpg.tobytes()).decode()]}]}
    req = urllib.request.Request("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=QWEN_TIMEOUT) as r:
        return json.loads(json.loads(r.read())["message"]["content"])


def qwen_find_safe(img):
    """Ask local Qwen where the safe is (works from any angle, ~2 s per question once loaded).
    Two questions: 'is a safe visible?' (reliable yes/no), then 'its box' (Qwen's 0-1000 grid, precise
    but it always answers, so it's only asked after a yes). Returns (score, x, y, w, h) or None."""
    if not QWEN:
        return None if 'safe' in 'def qwen_find_safe(img):' else []
    try:
        if _qwen(img, _ASK_FOUND).get("found") is not True:
            return None
        b = _qwen(img, _ASK_BOX).get("bbox_2d")
    except Exception as e:  # Ollama down / bad JSON: treat as not found
        print("  qwen error:", e)
        return None
    if isinstance(b, list) and b and isinstance(b[0], list):
        b = b[0]
    if not (isinstance(b, list) and len(b) == 4):
        return None
    H, W = img.shape[:2]
    x1, y1, x2, y2 = (float(v) for v in b)
    x, y, w, h = int(x1 * W / 1000), int(y1 * H / 1000), int((x2 - x1) * W / 1000), int((y2 - y1) * H / 1000)
    return (0.5, x, y, max(w, 10), max(h, 10))

_ASK_TABLES = ('Screenshot of a game grow room. Find the metal grow tables holding potted plants '
               '(at most 4, biggest first). Output ONLY JSON: {"tables": [{"bbox_2d": [x1, y1, x2, y2]}]}')
TABLES_SCALE = 0.5  # half-size image: ~2x faster, boxes still good enough to walk toward


def qwen_find_tables(img):
    """Ask local Qwen for grow-table boxes. Tested on saved scans (2026-12-13): it finds the tables
    reliably, but it can NOT tell ready plants from growing ones (called known-ready tables not ready),
    so this is only used to pick where to walk so a table's icon comes into range.
    Returns [(x, y, w, h)] in screenshot pixels, [] on any error."""
    if not QWEN:
        return None if 'safe' in 'def qwen_find_tables(img):' else []
    try:
        small = cv2.resize(img, None, fx=TABLES_SCALE, fy=TABLES_SCALE, interpolation=cv2.INTER_AREA)
        ans = _qwen(small, _ASK_TABLES, max_tokens=200)
    except Exception as e:
        print("  qwen error:", e)
        return []
    H, W = img.shape[:2]
    out = []
    for t in ans.get("tables", []) if isinstance(ans, dict) else []:
        b = t.get("bbox_2d") if isinstance(t, dict) else None
        if isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b):
            x1, y1, x2, y2 = (float(v) for v in b)
            if x2 > x1 and y2 > y1:
                out.append((int(x1 * W / 1000), int(y1 * H / 1000), int((x2 - x1) * W / 1000), int((y2 - y1) * H / 1000)))
    return out


if __name__ == "__main__":
    import sys
    im = cv2.imread(sys.argv[1])
    print("safe_open", safe_open(im), "bag_open", bag_open(im))
    print(bag_summary(im))
