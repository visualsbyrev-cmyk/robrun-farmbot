"""ROB RUN harvest bot, v1 (stand-and-harvest).

You park your character at a grow table. The bot watches the window in the background
(WindowPilot screenshots, no focus change) and, when the table is ready and the
"[E] Harvest" menu is showing, presses E through WindowPilot's foreground mode.

  .venv/Scripts/python.exe farm_bot.py --watch          # detect only, never presses anything
  .venv/Scripts/python.exe farm_bot.py --run            # press E when ready
  .venv/Scripts/python.exe farm_bot.py --run --qwen     # ask Qwen to confirm before each press
  .venv/Scripts/python.exe farm_bot.py --test-image shot.jpg   # run detection on a saved image

Stop: Ctrl+C here, or Ctrl+Alt+End (WindowPilot pause: every key press is refused).
"""
import argparse
import asyncio
import base64
import io
import json
import os
import time
import urllib.request

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = open(os.path.expanduser("~/.windowpilot/token"), encoding="utf-8").read().strip()
WP_URL = "http://127.0.0.1:47823/mcp"
OLLAMA = "http://127.0.0.1:11434/api/chat"
QWEN = os.environ.get("ROBRUN_QWEN", "")  # optional Ollama vision model (e.g. qwen3.5:4b); empty = Qwen off

# Templates were cut from a 1430x804 WindowPilot screenshot of a 2560x1440 window.
TPL = {k: cv2.imread(os.path.join(HERE, "templates", f"{k}.png")) for k in ("ready", "growing", "harvest_menu")}
ICON_SCALES = [0.6, 0.7, 0.8, 0.9, 1.0, 1.15, 1.3, 1.5]  # world icons shrink/grow with distance
MENU_SCALES = [0.9, 1.0, 1.1]
ICON_THRESH = 0.72
MENU_THRESH = 0.90       # active Harvest menu scores ~0.92 (also gate for pressing E)
TABLE_MENU_THRESH = 0.80  # any GROW TABLE menu incl. greyed (finished / not ready) ~0.85


def lime_fraction(bgr: np.ndarray) -> float:
    """Share of pixels that are the bright lime green used for the check mark / menu border."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (30, 90, 120), (50, 255, 255))
    return float(mask.mean() / 255)


def white_text(img: np.ndarray, h) -> float:
    """Share of bright white pixels inside a menu box (active option text is white, disabled is grey)."""
    _, x, y, w, hh = h
    roi = cv2.cvtColor(img[y + 5:y + hh - 5, x + 20:x + w - 20], cv2.COLOR_BGR2HSV)
    return float(((roi[..., 2] > 200) & (roi[..., 1] < 50)).mean())


OPEN_WORD = (795, 517, 838, 532)  # the line under Harvest in a grow table's menu


def _word_lit(img, box):
    x0, y0, x1, y1 = box
    return float((cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY) > 200).mean()) > 0.08


COARSE = 0.5        # fast search runs on a half-size grey image ...
COARSE_SLACK = 0.15  # ... with a looser threshold, then each candidate is re-scored at full size in colour
_SCALED = {}


def _scaled(tpl: np.ndarray, s: float):
    """Cached (full-size colour, half-size grey) copies of a template at scale s."""
    key = (id(tpl), s)
    if key not in _SCALED:
        t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        c = cv2.resize(cv2.cvtColor(t, cv2.COLOR_BGR2GRAY), None, fx=COARSE, fy=COARSE, interpolation=cv2.INTER_AREA)
        _SCALED[key] = (t, c)
    return _SCALED[key]


def _coarse(img: np.ndarray):
    """Half-size grey copy of the frame, cached for the last frame (detect() matches several templates)."""
    global _LAST
    if _LAST[0] is not img:
        g = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), None, fx=COARSE, fy=COARSE, interpolation=cv2.INTER_AREA)
        _LAST = (img, g)
    return _LAST[1]


_LAST = (None, None)


def find(img: np.ndarray, tpl: np.ndarray, scales, thresh, best_only=False):
    """Multi-scale template match. Returns [(score, x, y, w, h)] after non-max suppression.
    Coarse-to-fine: same answers as find_slow (checked on all saved frames), ~10x faster."""
    g = _coarse(img)
    hits = []
    for s in scales:
        t, tc = _scaled(tpl, s)
        th, tw = t.shape[:2]
        if th > img.shape[0] or tw > img.shape[1] or tc.shape[0] < 4 or tc.shape[1] < 4:
            continue
        res = cv2.matchTemplate(g, tc, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= thresh - COARSE_SLACK)
        if len(xs) > 400:  # very busy frame: keep the strongest candidates only
            top = np.argsort(res[ys, xs])[-400:]
            ys, xs = ys[top], xs[top]
        done = set()
        for cx, cy in zip(xs, ys):
            x0, y0 = int(cx / COARSE) - 3, int(cy / COARSE) - 3
            if (x0 // 6, y0 // 6) in done:
                continue
            done.add((x0 // 6, y0 // 6))
            x0, y0 = max(0, x0), max(0, y0)
            roi = img[y0:y0 + th + 6, x0:x0 + tw + 6]
            if roi.shape[0] < th or roi.shape[1] < tw:
                continue
            r = cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED)
            if best_only:
                _, sc, _, (bx, by) = cv2.minMaxLoc(r)
                if sc >= thresh:
                    hits.append((float(sc), x0 + bx, y0 + by, tw, th))
                continue
            for by, bx in zip(*np.where(r >= thresh)):
                hits.append((float(r[by, bx]), x0 + int(bx), y0 + int(by), tw, th))
    hits.sort(reverse=True)
    if best_only:
        return hits[:1]
    keep = []
    for h in hits:
        if all(abs(h[1] - k[1]) > k[3] // 2 or abs(h[2] - k[2]) > k[4] // 2 for k in keep):
            keep.append(h)
    return keep


def find_slow(img: np.ndarray, tpl: np.ndarray, scales, thresh):
    """Original full-size colour multi-scale match (reference for find)."""
    hits = []
    for s in scales:
        t = cv2.resize(tpl, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
        th, tw = t.shape[:2]
        if th > img.shape[0] or tw > img.shape[1]:
            continue
        res = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        ys, xs = np.where(res >= thresh)
        for x, y in zip(xs, ys):
            hits.append((float(res[y, x]), int(x), int(y), tw, th))
    hits.sort(reverse=True)
    keep = []
    for h in hits:
        if all(abs(h[1] - k[1]) > k[3] // 2 or abs(h[2] - k[2]) > k[4] // 2 for k in keep):
            keep.append(h)
    return keep


def icon_lime(bgr: np.ndarray) -> float:
    """Share of check-mark green in an icon box. Looser than lime_fraction: under purple light the check
    is pale (S~80). Measured on 396 icons: ready >= 0.013, growing <= 0.005."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return float(cv2.inRange(hsv, (30, 50, 150), (52, 255, 255)).mean() / 255)


READY_LIME = 0.009
READY_TPL_MIN = 0.80       # ...or the ready template matches at least this well
READY_TPL_MARGIN = 0.05    # ...and clearly better than the growing (clock) template
READY_MIN_SCORE = 0.75     # ready icons score >= 0.75; a yellow ceiling light matched at 0.73
ICON_YMAX = 560           # search icons only above this y
MENU_ROI = (700, 430, 1000, 560)  # x0, y0, x1, y1 around the GROW TABLE menu


def detect(img: np.ndarray) -> dict:
    # Match both icon templates, keep the best hit per spot, then let the check-mark colour decide
    # ready vs growing (the old rule threw away pale ready icons and then called them growing).
    top = img[:ICON_YMAX]  # icons float above tables: all 396 seen had their bottom edge at y<=294
    hr = find(top, TPL["ready"], ICON_SCALES, ICON_THRESH)
    hg = find(top, TPL["growing"], ICON_SCALES, ICON_THRESH)
    hits = sorted(hr + hg, reverse=True)
    icons = []
    for h in hits:
        if all(abs(h[1] - k[1]) > k[3] // 2 or abs(h[2] - k[2]) > k[4] // 2 for k in icons):
            icons.append(h)

    def best_at(hs, k):  # best score of one template's hits on this icon
        cx, cy = k[1] + k[3] / 2, k[2] + k[4] / 2
        return max((h[0] for h in hs if abs(h[1] + h[3] / 2 - cx) <= k[3] / 2
                    and abs(h[2] + h[4] / 2 - cy) <= k[4] / 2), default=0.0)

    ready, growing = [], []
    for h in icons:
        lime = icon_lime(img[h[2]:h[2] + h[4], h[1]:h[1] + h[3]])
        if h[0] < READY_MIN_SCORE and lime > READY_LIME:
            continue  # weak match with a yellow-green glow: a ceiling light by the doorway, not an icon
        # Ready = green check. Under purple grow light the check can be so pale that the colour test
        # misses it; the shape still matches the ready template clearly better than the clock one.
        sr, sg = best_at(hr, h), best_at(hg, h)
        is_ready = lime > READY_LIME or (sr >= READY_TPL_MIN and sr - sg >= READY_TPL_MARGIN)
        (ready if is_ready else growing).append(h)
    mx0, my0, mx1, my1 = MENU_ROI  # the menu always sits at (764, 482): search just around it
    any_menu = [(s_, x + mx0, y + my0, w, h) for s_, x, y, w, h in
                find(img[my0:my1, mx0:mx1], TPL["harvest_menu"], MENU_SCALES, TABLE_MENU_THRESH)]
    any_menu = [h for h in any_menu if lime_fraction(img[h[2]:h[2] + h[4], h[1]:h[1] + h[3]]) > 0.03]
    # active Harvest: strong match (0.90, as before) + white text; greyed-out "Harvest" has no white text
    # A leaf behind the see-through menu can spoil the match (0.87 for 30 s, 2026-12-20: a ready table was left for an
    # hour). Then the words decide: lit 0.074-0.078, greyed 0.000; "Open" under it is always white in a table's menu.
    menu = [h for h in any_menu if (h[0] >= MENU_THRESH and white_text(img, h) > 0.02)
            or (white_text(img, h) > 0.05 and _word_lit(img, OPEN_WORD))]
    return {"ready": ready, "growing": growing, "harvest_menu": menu[:1], "table_menu": any_menu[:1]}


LAMP_YMAX = 440  # lamps hang from the ceiling; far ones (seen through the doorway) sit as low as y~430


def find_lamps(img: np.ndarray):
    """Bright purple grow-lamp tubes (every grow table has them, visible from across the room even when
    the table's icon isn't drawn). Returns [(x, y, w, h)], smallest (= farthest) first.
    Measured live: lamps hue 129-136 with bright cores (V90 >= 233); pink-lit pipes/rails are hue ~160
    and dimmer (V90 <= 207), so both hue and brightness are checked. Blobs cut by the screen edge are
    skipped (a near lamp half off-screen looks small, i.e. falsely far)."""
    band = img[:LAMP_YMAX]
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, (124, 120, 170), (148, 255, 255))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((5, 15), np.uint8))
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    out = []
    W = img.shape[1]
    for i in range(1, n):
        x, y, w, h, a = (int(v) for v in st[i])
        if a < 80 or w < 2 * h or w < 25:
            continue
        if y <= 1 or x <= 1 or x + w >= W - 1:
            continue
        v = hsv[..., 2][lab == i]
        if np.percentile(v, 90) < 225:
            continue
        out.append((x, y, w, h))
    return sorted(out, key=lambda b: b[2])


COMPASS_N = cv2.imread(os.path.join(HERE, "templates", "compass_N.png"), cv2.IMREAD_GRAYSCALE)
# The compass has a label every 15 degrees, 39.1 px apart. Up to 1.9.3 this was 2.67: right looking north, 1.5 degrees off
# looking 65 degrees to the side, so the direction the base faces came out 93.8 to 96.5 depending on where the bot last stood
# still, and a door 25 px away moved by up to 0.9 px. With 2.606 compass and minimap agree within 0.1 (1,599 pictures of a
# walk on 2026-12-23 and 598 of that night).
COMPASS_PX_PER_DEG = 2.606


def compass_heading(img: np.ndarray):
    """Camera heading in degrees east of north (-95..+95) from the bold "N" on the HUD compass, or None
    when N is off the compass strip. Measured: real N scores >= 0.9, NE/NW/none <= 0.8."""
    g = cv2.cvtColor(img[24:66, 430:1000], cv2.COLOR_BGR2GRAY)
    r = cv2.matchTemplate(g, COMPASS_N, cv2.TM_CCOEFF_NORMED)
    _, sc, _, (x, _) = cv2.minMaxLoc(r)
    if sc < 0.88:
        return None
    return (715 - (430 + x + COMPASS_N.shape[1] // 2)) / COMPASS_PX_PER_DEG


def detect_v1(img: np.ndarray) -> dict:
    """Previous rule (kept for comparison)."""
    ready = [h for h in find(img, TPL["ready"], ICON_SCALES, ICON_THRESH)
             if lime_fraction(img[h[2]:h[2] + h[4], h[1]:h[1] + h[3]]) > 0.02]
    growing = [h for h in find(img, TPL["growing"], ICON_SCALES, ICON_THRESH)
               if lime_fraction(img[h[2]:h[2] + h[4], h[1]:h[1] + h[3]]) < 0.01]
    any_menu = find(img, TPL["harvest_menu"], MENU_SCALES, MENU_THRESH)
    any_menu = [h for h in any_menu if lime_fraction(img[h[2]:h[2] + h[4], h[1]:h[1] + h[3]]) > 0.03]
    menu = [h for h in any_menu if white_text(img, h) > 0.02]
    return {"ready": ready, "growing": growing, "harvest_menu": menu[:1], "table_menu": any_menu[:1]}


def fmt(d: dict) -> str:
    def p(hs):
        return ",".join(f"({x + w // 2},{y + h // 2}) {s:.2f}" for s, x, y, w, h in hs) or "-"
    return f"ready[{len(d['ready'])}] {p(d['ready'])} | growing[{len(d['growing'])}] {p(d['growing'])} | menu {p(d['harvest_menu'])}"


def ask_qwen(jpeg_b64: str) -> bool:
    prompt = ("Screenshot of the game ROB RUN. Is the interaction menu near the center showing a highlighted "
              '"Harvest" option for a grow table whose plants are ready? Answer ONLY JSON: '
              '{"harvest_ready": true/false, "why": "short"}')
    body = {"model": QWEN, "stream": False, "think": False, "format": "json", "keep_alive": "30m",
            "options": {"temperature": 0}, "messages": [{"role": "user", "content": prompt, "images": [jpeg_b64]}]}
    req = urllib.request.Request(OLLAMA, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        ans = json.loads(json.loads(r.read())["message"]["content"])
    print(f"    qwen: {ans}")
    return ans.get("harvest_ready") is True


def decode(b64: str) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(base64.b64decode(b64), np.uint8), cv2.IMREAD_COLOR)


async def main(a):
    if a.test_image:
        img = cv2.imread(a.test_image)
        d = detect(img)
        print(fmt(d))
        out = img.copy()
        for key, col in (("ready", (0, 255, 0)), ("growing", (255, 200, 0)), ("harvest_menu", (0, 0, 255))):
            for s, x, y, w, h in d[key]:
                cv2.rectangle(out, (x, y), (x + w, y + h), col, 2)
                cv2.putText(out, f"{key} {s:.2f}", (x, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1)
        dst = os.path.splitext(a.test_image)[0] + "_detect.jpg"
        cv2.imwrite(dst, out)
        print("annotated:", dst)
        return

    # Loaded here, not at the top: it takes longer than everything else together, and most who use this file only want
    # its picture reading ("Show it my storage" ran out of time on a friend's PC, 2026-12-24).
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(WP_URL, http_client=hc) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()

                async def tool(name, **args):
                    r = await s.call_tool(name, args)
                    return r

                r = await tool("select_window", process="ROB RUN.exe")
                print(" ".join(c.text for c in r.content if c.type == "text")[:160])
                presses, last_press = 0, 0.0
                print(f"mode: {'RUN (presses E)' if a.run else 'WATCH (no input)'}; Ctrl+C to stop\n")
                while True:
                    r = await tool("screenshot")
                    b64 = next(c.data for c in r.content if c.type == "image")
                    img = decode(b64)
                    d = detect(img)
                    stamp = time.strftime("%H:%M:%S")
                    print(f"[{stamp}] {fmt(d)}")
                    can = bool(d["harvest_menu"]) and bool(d["ready"])
                    if can and a.run and time.time() - last_press > a.cooldown:
                        if a.qwen and not ask_qwen(b64):
                            print("    skipped: Qwen says not ready")
                        else:
                            r = await tool("press_key", keys="e", mode="foreground")
                            txt = " ".join(c.text for c in r.content if c.type == "text")
                            presses += 1
                            last_press = time.time()
                            print(f"    >>> pressed E ({presses}/{a.max_presses}) {txt[:100]}")
                            # save before/after so we can see what the press did
                            cv2.imwrite(os.path.join(HERE, f"press{presses}_before.jpg"), img)
                            await asyncio.sleep(1.5)
                            r = await tool("screenshot")
                            after = decode(next(c.data for c in r.content if c.type == "image"))
                            cv2.imwrite(os.path.join(HERE, f"press{presses}_after.jpg"), after)
                            print(f"    after: {fmt(detect(after))}")
                            if presses >= a.max_presses:
                                print("max presses reached, stopping")
                                return
                    elif can and not a.run:
                        print("    (would press E)")
                    await asyncio.sleep(a.interval)
                    if a.once:
                        return


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true", help="actually press E (foreground input)")
    ap.add_argument("--watch", action="store_true", help="detect only (default)")
    ap.add_argument("--qwen", action="store_true", help="ask Qwen to confirm before each press")
    ap.add_argument("--once", action="store_true", help="one check then exit")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--cooldown", type=float, default=15.0)
    ap.add_argument("--max-presses", type=int, default=3)
    ap.add_argument("--test-image")
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("stopped")


# The game's "HARVEST" progress label (bottom middle, above the bar) shows from the moment a harvest
# really starts. Measured on every saved frame (2026-12-15): real harvests under 5 s after the key press
# match 0.92-1.00; 3,772 other frames 0.56 at most; a friend's frames where the key did nothing 0.50 at most.
HARVEST_BAR = cv2.imread(os.path.join(HERE, "templates", "harvest_bar.png"), cv2.IMREAD_GRAYSCALE)
HARVEST_BAR_MIN = 0.75


def harvest_bar(img: np.ndarray) -> float:
    """How well the HARVEST progress label matches (0..1) in a 1430x804 frame."""
    h, w = img.shape[:2]
    if (w, h) != (1430, 804):
        img = cv2.resize(img, (1430, 804), interpolation=cv2.INTER_AREA)
    g = img[637:672, 675:757].min(axis=2)  # white text: all three channels high
    return float(cv2.matchTemplate(g, HARVEST_BAR, cv2.TM_CCOEFF_NORMED).max())
