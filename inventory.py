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


SAFE_HEADERS = {  # header of the safe panel, top left of the safe screen (grey text crops)
    "large_nightstand": cv2.imread(os.path.join(HERE, "templates", "safe_header_nightstand.png"), 0),
    "large_safe": cv2.cvtColor(SAFE_HEADER, cv2.COLOR_BGR2GRAY),
    "small_safe": cv2.imread(os.path.join(HERE, "templates", "safe_header_small.png"), cv2.IMREAD_GRAYSCALE),
    "medium_safe": cv2.imread(os.path.join(HERE, "templates", "safe_header_medium.png"), cv2.IMREAD_GRAYSCALE),
}


# "SMALL NIGHTSTAND" and "MEDIUM NIGHTSTAND" are read word by word: the size from the safes' headers
NIGHTSTAND_WORD = SAFE_HEADERS["large_nightstand"][:, 39:]
HEADER_SIZES = {"small": SAFE_HEADERS["small_safe"][:, :38], "medium": SAFE_HEADERS["medium_safe"][:, :48],
                "large": SAFE_HEADERS["large_nightstand"][:, :37]}


def safe_kind(img):
    """Which storage's screen is open ("small_safe" ... "large_nightstand"), or None."""
    g = cv2.cvtColor(img[100:145, 430:610], cv2.COLOR_BGR2GRAY)
    best, best_s = None, 0.8
    for k, t in SAFE_HEADERS.items():
        s = cv2.minMaxLoc(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED))[1]
        if s >= best_s:
            best, best_s = k, s
    if best in (None, "large_nightstand"):  # (the whole title also fits MEDIUM NIGHTSTAND well)
        _, s, _, (x, _) = cv2.minMaxLoc(cv2.matchTemplate(g, NIGHTSTAND_WORD, cv2.TM_CCOEFF_NORMED))
        if s >= 0.8:  # some nightstand is open, whatever its size reads as: that alone makes E dangerous
            def score(t):
                roi = g[:, max(0, x - t.shape[1] - 8):x + 4]
                if roi.shape[1] < t.shape[1]:
                    return 0.0
                return cv2.minMaxLoc(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED))[1]
            best = max(HEADER_SIZES, key=lambda k: score(HEADER_SIZES[k])) + "_nightstand"
    return best


def safe_open(img) -> bool:
    """A safe's panel is showing (a safe or a nightstand, any size). While it is, E means TAKE ALL."""
    return safe_kind(img) is not None


# The grow table's own screen ("Open" in its menu): six plants, each with a white bar that shows how far it has grown.
BARS = [(x, y) for y in (221, 334) for x in (461, 574, 687)]   # where each bar starts
BAR_LEN = 100.2


def _greenish(part, by):
    """Where the game's yellow-green is: green and red well over blue. Holds in every shade of it, players' colors differ."""
    a = part.astype(np.int16)
    return np.minimum(a[..., 1], a[..., 2]) - a[..., 0] > by


def growth(img):
    """How far the plant that's furthest behind has grown (0-1), or None: see plants()."""
    out = plants(img)
    return min(out) if out else None


def plants(img):
    """How far each plant of an opened grow table has grown (0-1), or None when that screen isn't open. Each grows on its
    own: they were planted at different times. A ripe one has no bar at all any more, not even its grey track: 1.0."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = []
    for x, y in BARS:
        # the green word TAKE under it (0.51-0.58 of this spot is green, 0.41 with much paler colors, 0.00 without a plant)
        if not 0.2 < _greenish(img[y + 9:y + 27, x + 34:x + 68], 45).mean() < 0.85:
            continue  # no plant in this pot
        # the panel shines through the grey track: a Legendary plant's gold one is bright itself (97, track 121), so its bar
        # looked covered up and the whole table couldn't be read (2026-12-24). Gold has next to no blue: panel 36-51 in the
        # darkest color, track 85-106, white 200-235.
        if img[y - 1:y + 2, x + 2:x + 98].min(axis=2).mean() < 70:
            out.append(1.0)
            continue
        low = 110 + 0.45 * max(0.0, float(g[y - 6:y - 3, x:x + 100].mean()) - 65)
        row = np.clip((g[y - 1:y + 2, x - 1:x + 103].mean(axis=0) - low) / (220 - low), 0, 1)  # half a pixel counts as half
        n = float(row.sum())
        if row[int(n) + 4:].sum() > 1.5:
            return None  # white further on: something else lies over it
        out.append(min(1.0, n / BAR_LEN))
    # a single plant only counts with the bag beside it, as on that screen (one green word somewhere isn't a table)
    if len(out) < 2 and not (out and bag_open(img)) or safe_open(img):  # (gold things in a safe look like the word)
        return None
    return out


def menu_choice(img):
    """Which line of a grow table's menu has the green frame: 0 Harvest, 1 Open, 2 Modification, or None.
    Told by the frame's long top and bottom line, not by its exact green: with a player whose colors are a little paler
    (2026-12-24) too few pixels were green enough, so half of his tables' growth was never read."""
    green = _greenish(img[478:572, 768:898], 40).mean(axis=1)  # how much of each row, 0-1
    n = [min(green[y + 3:y + 9].max(), green[y + 29:y + 35].max()) * (np.median(green[y + 12:y + 26]) < 0.35)
         for y in (0, 28, 56)]  # (nothing but green in between: a yellowish wall)
    k = int(np.argmax(n))
    return k if n[k] > 0.7 else None


def bag_open(img) -> bool:
    """The BAG panel is showing (Tab, or at the safe)."""
    return _present(img, BAG_HEADER, (810, 100, 890, 145))


def bag_slots(img):
    """[(row, col, x, y, state, is_weed)] with state in {'empty', 'locked', 'item'}.
    Locked slots come as whole rows at the bottom of the bag, each showing an X; the panel is
    see-through, so a row counts as locked when most of its slots show the X."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    out = []
    below_locked = False
    for r in range(ROWS):
        y = BAG_Y0 + PITCH * r
        xs = [BAG_X0 + PITCH * c for c in range(COLS)]
        xscores = [cv2.minMaxLoc(cv2.matchTemplate(g[y - 26:y + 26, x - 26:x + 26], LOCKED_X,
                                                   cv2.TM_CCOEFF_NORMED))[1] for x in xs]
        # every row under a locked one is locked too (2026-12-20: one between them read as 6 free slots)
        row_locked = below_locked or sum(v >= 0.45 for v in xscores) >= COLS // 2
        below_locked = row_locked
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
    boxes = overlay_boxes(img)  # a slot under the game's info box can't be seen: it doesn't count as free
    return {                    # (2026-12-20 18:04: 8 free read where 1 was, with the box over the bag)
        "free": sum(1 for t in s if t[4] == "empty" and not _covered(boxes, t[2], t[3])),
        "usable": sum(1 for t in s if t[4] != "locked"),
        "weed": [(t[2], t[3]) for t in s if t[5]],
        "other_items": sum(1 for t in s if t[4] == "item" and not t[5]),
    }


SAFE_X0 = 481  # safe grid: same pitch/rows as the bag, first slot centre (481, 170)


def safe_cell(r, c):
    """Centre (x, y) of the safe grid cell at row r, column c."""
    return SAFE_X0 + PITCH * c, BAG_Y0 + PITCH * r


def safe_cell_empty(img, x, y) -> bool:
    """An empty safe slot is flat dark grey. Big items fill several cells with a flat COLOURED tile (yellow,
    purple, green), which the old texture-only test took for empty (measured: empty std 1, saturation
    12-19; item tiles saturation >= 47)."""
    roi = img[y - 22:y + 22, x - 22:x + 22]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    return float(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).std()) < 8 and hsv[..., 1].mean() < 35 and hsv[..., 2].mean() < 75


def safe_empty_slots(img):
    """Centres (x, y) of the empty slots in the open safe's visible grid, from the top. Not the ones under an info box: its
    flat grey background looks just like an empty slot (2026-12-22 14:56)."""
    boxes = overlay_boxes(img)
    cells = [safe_cell(r, c) for r in range(ROWS) for c in range(COLS)]
    return [p for p in cells if safe_cell_empty(img, *p) and not _covered(boxes, *p)]


def safe_empty_slot(img):
    """Centre (x, y) of the first empty slot in the open safe's visible grid, or None."""
    return next(iter(safe_empty_slots(img)), None)


def scroll_bar(img):
    """(top, bottom) of the light bar right of the safe's grid, 0 to 1 of its height. None: no bar (everything is in view)."""
    g = cv2.cvtColor(img[142:655, 792:802], cv2.COLOR_BGR2GRAY).max(axis=1)
    y = np.where(g > 120)[0]
    return (y[0] / len(g), (y[-1] + 1) / len(g)) if len(y) > 20 else None


def safe_changed_cells(before, after, thresh=15.0):
    """Safe grid cells whose picture changed between two screenshots (not counting cells under a tooltip)."""
    a, b = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY), cv2.cvtColor(after, cv2.COLOR_BGR2GRAY)
    boxes = overlay_boxes(before) + overlay_boxes(after)
    out = []
    for r in range(ROWS):
        for c in range(COLS):
            x, y = safe_cell(r, c)
            if _covered(boxes, x, y):
                continue
            if float(cv2.absdiff(a[y - 22:y + 22, x - 22:x + 22], b[y - 22:y + 22, x - 22:x + 22]).mean()) > thresh:
                out.append((x, y))
    return out


def weed_at(img, x, y) -> bool:
    """A weed stack in the slot centred at (x, y) (bag or safe)."""
    g = cv2.cvtColor(img[y - 28:y + 28, x - 28:x + 28], cv2.COLOR_BGR2GRAY)
    return cv2.minMaxLoc(cv2.matchTemplate(g, WEED, cv2.TM_CCOEFF_NORMED))[1] >= 0.8


TOOLTIP_ALT = cv2.imread(os.path.join(HERE, "templates", "tooltip_alt.png"), cv2.IMREAD_GRAYSCALE)
TOAST_CANNOT = cv2.imread(os.path.join(HERE, "templates", "toast_cannot.png"), cv2.IMREAD_GRAYSCALE)


def tooltip_box(img):
    """(x0, y0, x1, y1) of the item tooltip ("HARVEST BAG ... PRICE ... ALT SPLIT") the game draws under the
    mouse, or None. It covers bag/safe cells and read as 4-6 items that weren't there (2026-12-16: a false
    "safe full" at 03:10 and a false "swap" at 08:55). Found by its ALT key: >= 0.79 with a tooltip, <= 0.49
    without (345 pictures). The word SPLIT next to it is smaller and grey on a safe's items: not found by that."""
    g = cv2.cvtColor(img[100:690, 430:1200], cv2.COLOR_BGR2GRAY)
    _, s, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(g, TOOLTIP_ALT, cv2.TM_CCOEFF_NORMED))
    if s < 0.65:
        return None
    ax, ay = x + 430, y + 100
    return ax - 16, ay - 150, ax + 246, ay + 33


def _toast(img):
    g = cv2.cvtColor(img[560:700, 440:1000], cv2.COLOR_BGR2GRAY)
    _, s, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(g, TOAST_CANNOT, cv2.TM_CCOEFF_NORMED))
    return s, (x + 440, y + 560)


def cannot_perform(img) -> bool:
    """The game's "Cannot perform action" message: a ctrl+click didn't go through (the safe is full).
    1.00 while it shows, <= 0.47 otherwise."""
    return _toast(img)[0] >= 0.8


def banner(img) -> bool:
    """One of the game's notices ("... is collecting tax", "new server available") slides across the whole screen at
    y 157-205, over the bag's and the safe's top row. See-through flat dark grey, told by the left edge, where no
    panel is (2026-12-21: read as 6 items pushed out of the safe). With something bright behind it the band isn't that
    flat (2026-12-24: 3 stacks of weed read as 8 other items), but then its writing tells: in 9,600 pictures 12-30% of the
    middle is white with a notice there, at most 8% without one."""
    s = img[166:196, 0:430].astype(np.float32)
    m = s.reshape(-1, 3).mean(axis=0)
    rows, cols, tint = s.std(axis=1).max(), s.std(axis=0).max(), m.max() - m.min()
    if rows < 4.5 and cols < 6 and tint <= 2.5 and 33 <= m.mean() <= 44:
        return True
    return bool(rows < 20 and cols < 22 and tint <= 12 and 33 <= m.mean() <= 50
                and (img[168:194, 520:900].min(axis=2) > 200).mean() > 0.1)


def stack_left(before, after) -> bool:
    """The bag holds fewer weed stacks than before. A full view makes the game swap our stack for one of the safe's own:
    the clicked slot empties, but another stack turns up in the next free one. Slots covered in either picture don't count."""
    boxes = overlay_boxes(before) + overlay_boxes(after)
    a, b = (sum(1 for t in bag_slots(i) if t[5] and not _covered(boxes, t[2], t[3])) for i in (before, after))
    return b < a


ATTACK_TEXT = cv2.imread(os.path.join(HERE, "templates", "under_attack.png"), cv2.IMREAD_GRAYSCALE)
ERROR_TITLE = cv2.imread(os.path.join(HERE, "templates", "error_title.png"), cv2.IMREAD_GRAYSCALE)


def _light_band(img):
    return all(s.mean() >= 215 and s.std() <= 12 for s in (img[300:460, 20:400:8], img[300:460, 1030:1410:8]))


def start_menu(img) -> bool:
    """Back at the game's start menu: the same band, with its "Early access" welcome, and everything above it dark (no
    minimap). The game went there by itself on 2026-12-23 at 10:08, without an error screen."""
    return _light_band(img) and not error_screen(img) and float(img[30:164, 32:189].mean()) < 60


def _red_button(part) -> bool:
    """The game's red buttons (SURRENDER, the places to respawn) are all of exactly one red."""
    part = part.reshape(-1, 3).astype(np.float32)
    return bool((np.abs(part - (72, 73, 254)).max(1) < 25).mean() > 0.5)


def knocked_out(img) -> bool:
    """Another player shot us down (KNOCKOUT, with a SURRENDER button), or it's over already (the FAIL! screen on its black
    column, with where to respawn). 2026-12-24 14:30, in the yard between the farms."""
    if _red_button(img[741:768, 770:824]) and _red_button(img[741:768, 606:660]):
        return True
    return int(img[60:200, 560:870].max()) < 12 and _red_button(img[508:536, 584:846])


def under_attack(img) -> bool:
    """The game's notice "YOUR BASE IS UNDER ATTACK!": black on a light strip across the whole screen, for a few seconds
    (2026-12-24 14:55, while raiders were in the house)."""
    if not all(p.mean() >= 215 and p.std() <= 6 for p in (img[209:240, 5:560:8], img[209:240, 870:1425:8])):
        return False
    g = cv2.cvtColor(img[200:248, 570:860], cv2.COLOR_BGR2GRAY)
    return cv2.minMaxLoc(cv2.matchTemplate(g, ATTACK_TEXT, cv2.TM_CCOEFF_NORMED))[1] >= 0.7


def error_screen(img) -> bool:
    """The game's own ERROR panel ("Server connection lost ... E-0201", with only Quit to desktop): a light band across
    the whole screen with that title. Nothing in the game works any more behind it."""
    if not _light_band(img):  # cheap look first: this runs on every screenshot
        return False
    g = cv2.cvtColor(img[305:385, 600:830], cv2.COLOR_BGR2GRAY)
    return cv2.minMaxLoc(cv2.matchTemplate(g, ERROR_TITLE, cv2.TM_CCOEFF_NORMED))[1] >= 0.8


def overlay_boxes(img):
    """Boxes the game draws over the bag and safe: the item tooltip and the "Cannot perform action"
    message (its box reaches into the bag's bottom-left slot). Cells under them can't be read."""
    out = []
    tb = tooltip_box(img)
    if tb:
        out.append(tb)
    s, (x, y) = _toast(img)
    if s >= 0.6:  # also while it fades out
        out.append((x - 80, y - 25, x + 260, y + 40))
    if banner(img):
        out.append((0, 157, img.shape[1], 183))  # _covered adds 28 px: the top row, not the second
    return out


def _covered(boxes, x, y):
    return any(b[0] - 28 <= x <= b[2] + 28 and b[1] - 28 <= y <= b[3] + 28 for b in boxes)


def other_items(img):
    """Bag cells holding something that isn't weed: {(row, col): (x, y)}. Cells under the tooltip don't
    count (can't see what's there)."""
    boxes = overlay_boxes(img)
    return {(r, c): (x, y) for r, c, x, y, state, weed in bag_slots(img)
            if state == "item" and not weed and not _covered(boxes, x, y)}


# ---- safe door (world object, no icon): multi-scale match of door templates cut from screenshots
import glob  # noqa: E402
DOORS = [cv2.imread(f) for f in sorted(glob.glob(os.path.join(HERE, "templates", "safe_door_*.png")))]
SAFE_MENU = _T("safe_menu.png")   # "LARGE SAFE" prompt header shown when E would open the safe
DOOR_THRESH = 0.70


def safe_prompt(img) -> bool:
    """A storage's prompt says Open (a safe or a nightstand, any size): pressing E now opens it."""
    import prompt
    if _present(img, SAFE_MENU, (700, 400, 960, 520), 0.8):
        return True
    head, btn = prompt.read(img)
    return head in prompt.SAFES and btn == "open"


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
