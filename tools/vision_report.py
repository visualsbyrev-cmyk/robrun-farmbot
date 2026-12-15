"""Offline vision report over ALL saved frames (runs/*/*.jpg). Sends no input, opens no connection.

  .venv/Scripts/python.exe tools/vision_report.py            # scan + CSV + contact sheets
  .venv/Scripts/python.exe tools/vision_report.py --ocr      # also OCR the safe value on *_safe_done frames
  .venv/Scripts/python.exe tools/vision_report.py --workers 4 --min-age 600

Writes runs/vision_report/:
  frames.csv               one row per frame (detections, compass, minimap, timing)
  sheet_weak_icons.png     icons matched with score < 0.82
  sheet_borderline_lime.png  ready icons with little lime / growing icons close to the ready threshold
  sheet_far_position.png   compass N found, minimap position far from the grow room
  sheet_angle_mismatch.png outline angle + compass heading far from the learned sum
  sheet_slow_detect.png    detect() > 400 ms (re-timed alone, best of 3)
  sheet_safe_screen.png    safe screen open (safe_done) but detect() still reports icons/menus
  sheet_ocr.png            (--ocr) safe value that differs from its neighbours or can't be read
Results are cached per frame (cache.jsonl, keyed by path + mtime) so re-runs only scan new frames.
Run folders modified in the last --min-age seconds are skipped (the bot may still be writing them).
The learned minimap state used for the scan is pinned in learned_pinned.json (refresh with --repin).
"""
import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import time
from multiprocessing import Pool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from tests import vision_fixtures as vf  # noqa: E402

OUT = vf.REPORT
WEAK = 0.82
SLOW_MS = 400
FAR_PX = 20          # minimap px from the grow-room centre
ANGLE_TOL = 6.0      # deg
MAX_CROPS = 60


# ------------------------------------------------------------------ scanning
def _init(state):
    try:  # be nice to the game / bot running on this PC
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    except Exception:
        pass
    vf.use_learned(state)


def _scan(path):
    img = cv2.imread(path)
    if img is None or img.shape[:2] != vf.FRAME_SHAPE:
        return {"path": path, "skip": True}
    a = vf.analyse(img, timed=True)
    a["purple"] = round(vf.purple_fraction(img), 4)
    a["path"] = path
    return a


def scan_all(paths, workers, state):
    os.makedirs(OUT, exist_ok=True)
    cache_p = os.path.join(OUT, "cache.jsonl")
    cache = {}
    if os.path.exists(cache_p):
        for line in open(cache_p, encoding="utf-8"):
            try:
                r = json.loads(line)
                cache[(r["path"], r["mtime"])] = r
            except ValueError:
                pass
    learned_key = json.dumps(state, sort_keys=True)
    todo, out = [], {}
    for p in paths:
        k = (p, os.path.getmtime(p))
        r = cache.get(k)
        if r and r.get("learned") == hash_str(learned_key):
            out[p] = r
        else:
            todo.append(p)
    print(f"{len(paths)} frames, {len(paths) - len(todo)} cached, scanning {len(todo)} with {workers} workers")
    t0 = time.time()
    with open(cache_p, "a", encoding="utf-8") as cf, Pool(workers, _init, (state,)) as pool:
        for i, r in enumerate(pool.imap_unordered(_scan, todo, chunksize=8)):
            r["mtime"] = os.path.getmtime(r["path"])
            r["learned"] = hash_str(learned_key)
            out[r["path"]] = r
            cf.write(json.dumps(r) + "\n")
            if (i + 1) % 1000 == 0:
                el = time.time() - t0
                print(f"  {i + 1}/{len(todo)}  {el:.0f}s  eta {el / (i + 1) * (len(todo) - i - 1):.0f}s", flush=True)
    return [out[p] for p in paths if not out[p].get("skip")]


def hash_str(s):
    import hashlib
    return hashlib.sha1(s.encode()).hexdigest()[:12]


# ------------------------------------------------------------------ OCR (own temp files; never app.py's)
def ocr_value(img, scale):
    """Same preprocessing as app._ocr_value, but writes to runs/vision_report/_ocr/."""
    g = cv2.cvtColor(img[110:136, 690:800], cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    g = cv2.normalize(255 - g, None, 0, 255, cv2.NORM_MINMAX)
    g = cv2.copyMakeBorder(g, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=int(np.median(g)))
    d = os.path.join(OUT, "_ocr")
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f"ocr_{scale}.png")
    cv2.imwrite(tmp, g)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(ROOT, "ocr.ps1"), tmp], capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None, ""
    raw = r.stdout.strip()
    t = raw.replace(" ", "").replace("o", "0").replace("O", "0").replace(",", ".")
    m = re.fullmatch(r"\$(\d{1,3}(?:\.\d{3})*)", t)
    return (int(m[1].replace(".", "")) if m else None), raw


# ------------------------------------------------------------------ contact sheets
TILE = 150
CAP = 34


def tile(img, box, label, pad=0.6, draw=None):
    """Crop around box=(x,y,w,h) with context, scaled into a TILE x TILE cell with a caption."""
    x, y, w, h = box
    px, py = int(w * pad) + 6, int(h * pad) + 6
    H, W = img.shape[:2]
    x0, y0, x1, y1 = max(0, x - px), max(0, y - py), min(W, x + w + px), min(H, y + h + py)
    c = img[y0:y1, x0:x1].copy()
    if draw is not None:
        draw(c, x0, y0)
    else:
        cv2.rectangle(c, (x - x0, y - y0), (x - x0 + w, y - y0 + h), (0, 0, 255), 1)
    s = TILE / max(c.shape[:2])
    c = cv2.resize(c, None, fx=s, fy=s, interpolation=cv2.INTER_NEAREST if s > 1 else cv2.INTER_AREA)
    cell = np.zeros((TILE + CAP, TILE, 3), np.uint8)
    cell[:c.shape[0], :c.shape[1]] = c
    for i, line in enumerate(label.split("\n")[:2]):
        cv2.putText(cell, line[:26], (2, TILE + 13 + i * 15), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (255, 255, 255), 1)
    return cell


def write_sheet(name, cells, title):
    p = os.path.join(OUT, name)
    if not cells:
        if os.path.exists(p):
            os.remove(p)
        return None
    cells = cells[:MAX_CROPS]
    cols = 10
    rows = math.ceil(len(cells) / cols)
    sheet = np.full((rows * (TILE + CAP) + 24, cols * TILE, 3), 40, np.uint8)
    cv2.putText(sheet, title, (4, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
    for i, c in enumerate(cells):
        r, k = divmod(i, cols)
        sheet[24 + r * (TILE + CAP):24 + (r + 1) * (TILE + CAP), k * TILE:(k + 1) * TILE] = c
        cv2.rectangle(sheet, (k * TILE, 24 + r * (TILE + CAP)), ((k + 1) * TILE - 1, 24 + (r + 1) * (TILE + CAP) - 1),
                      (90, 90, 90), 1)
    cv2.imwrite(p, sheet)
    return p


def short(path):
    return os.path.basename(os.path.dirname(path))[4:] + "/" + os.path.basename(path).split("_")[0]


def spread(items, key, n=MAX_CROPS):
    """Most suspicious first, but at most a few per run folder so one bad run doesn't fill the sheet."""
    items = sorted(items, key=key)
    per_run, out, rest = {}, [], []
    cap = max(4, n // 8)
    for it in items:
        run = os.path.dirname(it[0]["path"])
        if per_run.get(run, 0) < cap:
            per_run[run] = per_run.get(run, 0) + 1
            out.append(it)
        else:
            rest.append(it)
    return (out + rest)[:n]


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--min-age", type=float, default=600)
    ap.add_argument("--ocr", action="store_true")
    ap.add_argument("--repin", action="store_true",
                    help="re-read learned.json (the live bot keeps adding samples; that invalidates the whole cache)")
    a = ap.parse_args()
    fb, mm, L = vf.vision()
    pin_p = os.path.join(OUT, "learned_pinned.json")
    if os.path.exists(pin_p) and not a.repin:
        with open(pin_p, encoding="utf-8") as f:
            state = json.load(f)
    else:
        state = vf.learned_snapshot()
        os.makedirs(OUT, exist_ok=True)
        with open(pin_p, "w", encoding="utf-8") as f:
            json.dump(state, f)
    paths = vf.list_frames(a.min_age)
    home, room = L.home(), L.room_box()  # from the full learned.json (tables), before pinning
    rows = scan_all(paths, a.workers, state)
    vf.use_learned(state)
    asum = L.angle_sum()
    print(f"learned angle_sum={asum}  home={home}  room_box={room}")

    # --- CSV
    csv_p = os.path.join(OUT, "frames.csv")
    with open(csv_p, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["run", "file", "tag", "n_ready", "n_growing", "harvest_menu", "table_menu", "min_icon_score",
                    "min_ready_lime", "compass", "has_outline", "outline_angle", "pos_e", "pos_n", "angle_res",
                    "purple", "detect_ms", "compass_ms", "minimap_ms", "ready", "growing"])
        for r in rows:
            sc = [h[0] for h in r["ready"] + r["growing"]]
            res = ""
            if r["compass"] is not None and r["outline"] and asum is not None:
                res = round(vf.angle_residual(r["outline"][2], r["compass"], asum), 2)
            r["angle_res"] = res
            w.writerow([os.path.basename(os.path.dirname(r["path"])), os.path.basename(r["path"]),
                        vf.tag_of(r["path"]), len(r["ready"]), len(r["growing"]), int(bool(r["harvest_menu"])),
                        int(bool(r["table_menu"])), min(sc) if sc else "",
                        min(r["ready_lime"]) if r["ready_lime"] else "",
                        "" if r["compass"] is None else r["compass"], int(r["outline"] is not None),
                        r["outline"][2] if r["outline"] else "",
                        r["position"][0] if r["position"] else "", r["position"][1] if r["position"] else "",
                        res, r["purple"], round(r["ms"]["detect"], 1), round(r["ms"]["compass"], 2),
                        round(r["ms"]["minimap"], 2),
                        " ".join(f"{h[1]+h[3]//2},{h[2]+h[4]//2}:{h[0]:.2f}" for h in r["ready"]),
                        " ".join(f"{h[1]+h[3]//2},{h[2]+h[4]//2}:{h[0]:.2f}" for h in r["growing"])])
    print("csv:", csv_p, len(rows), "rows")

    imgs = {}

    def im(p):
        if p not in imgs:
            if len(imgs) > 400:
                imgs.clear()
            imgs[p] = cv2.imread(p)
        return imgs[p]

    sheets, counts = {}, {}

    # --- weak icon matches
    weak = [(r, "ready", h, lm) for r in rows for h, lm in zip(r["ready"], r["ready_lime"]) if h[0] < WEAK]
    weak += [(r, "growing", h, lm) for r in rows for h, lm in zip(r["growing"], r["growing_lime"]) if h[0] < WEAK]
    counts["weak_icons"] = len(weak)
    cells = [tile(im(r["path"]), h[1:], f"{short(r['path'])} {kind[0].upper()}\ns{h[0]:.3f} lime{lm:.3f} y{h[2]}")
             for r, kind, h, lm in spread(weak, key=lambda t: t[2][0])]
    sheets["weak_icons"] = write_sheet("sheet_weak_icons.png", cells,
                                       f"icon matches with score < {WEAK} (R=ready G=growing), weakest first; {len(weak)} total")

    # --- borderline lime
    T = fb.READY_LIME
    bl = [(r, "ready", h, lm) for r in rows for h, lm in zip(r["ready"], r["ready_lime"]) if lm < 2 * T + 0.002]
    bl += [(r, "growing", h, lm) for r in rows for h, lm in zip(r["growing"], r["growing_lime"]) if lm > T / 2]
    counts["borderline_lime"] = len(bl)
    cells = [tile(im(r["path"]), h[1:], f"{short(r['path'])} {kind[0].upper()}\nlime{lm:.4f} s{h[0]:.2f}")
             for r, kind, h, lm in spread(bl, key=lambda t: abs(t[3] - T))]
    sheets["borderline_lime"] = write_sheet("sheet_borderline_lime.png", cells,
                                            f"ready/growing decided by lime near READY_LIME={T}; closest first; {len(bl)} total")

    # --- far position / angle mismatch (minimap crops)
    def mm_tile(r, label):
        x0, y0, x1, y1 = mm.MM

        def draw(c, ox, oy):
            o = r["outline"]
            if o:
                pts = cv2.boxPoints(((o[0] + x0 - ox, o[1] + y0 - oy), (o[3], o[4]), o[2])).astype(np.int32)
                cv2.polylines(c, [pts], True, (0, 0, 255), 1)
            cv2.circle(c, (int(mm.PLAYER[0] + x0 - ox), int(mm.PLAYER[1] + y0 - oy)), 2, (0, 255, 0), -1)
        return tile(im(r["path"]), (x0, y0, x1 - x0, y1 - y0), label, pad=0.0, draw=draw)

    if home:
        far = [(r, math.hypot(r["position"][0] - home[0], r["position"][1] - home[1]))
               for r in rows if r["position"]]
        far = [t for t in far if t[1] > FAR_PX]
        counts["far_position"] = len(far)
        cells = [mm_tile(r, f"{short(r['path'])} {vf.tag_of(r['path'])[:9]}\nd{dist:.0f} ({r['position'][0]:.0f},"
                            f"{r['position'][1]:.0f}) h{r['compass']:.0f}")
                 for r, dist in spread(far, key=lambda t: -t[1])]
        sheets["far_position"] = write_sheet("sheet_far_position.png", cells,
                                             f"compass N found, position > {FAR_PX}px from grow-room centre "
                                             f"{tuple(round(v, 1) for v in home)}; farthest first; {len(far)} total")
    am = [(r, r["angle_res"]) for r in rows if r["angle_res"] != "" and abs(r["angle_res"]) > ANGLE_TOL]
    counts["angle_mismatch"] = len(am)
    cells = [mm_tile(r, f"{short(r['path'])} res{res:+.0f}\nh{r['compass']:.0f} a{r['outline'][2]:.0f}")
             for r, res in spread(am, key=lambda t: -abs(t[1]))]
    sheets["angle_mismatch"] = write_sheet("sheet_angle_mismatch.png", cells,
                                           f"|outline angle + heading - {asum:.1f}| > {ANGLE_TOL} deg; {len(am)} total")

    # --- slow detect: re-time alone (parallel scan inflates times)
    cand = sorted((r for r in rows if r["ms"]["detect"] > SLOW_MS * 0.8), key=lambda r: -r["ms"]["detect"])[:150]
    slow = []
    for r in cand:
        img = im(r["path"])
        ts = []
        for _ in range(3):
            t = time.perf_counter()
            fb.detect(img)
            ts.append((time.perf_counter() - t) * 1000)
        if min(ts) > SLOW_MS:
            slow.append((r, min(ts)))
    counts["slow_detect"] = f"{len(slow)} of {len(cand)} re-timed candidates"
    cells = [tile(im(r["path"]), (0, 0, 1430, 560), f"{short(r['path'])}\n{ms:.0f}ms ic{len(r['ready']) + len(r['growing'])}"
                  , pad=0.0, draw=lambda c, ox, oy: None) for r, ms in sorted(slow, key=lambda t: -t[1])]
    sheets["slow_detect"] = write_sheet("sheet_slow_detect.png", cells,
                                        f"detect() > {SLOW_MS} ms (best of 3, alone); {len(slow)} frames")

    # --- safe screen with detections
    ss = [r for r in rows if vf.tag_of(r["path"]) == "safe_done" and (r["ready"] or r["growing"] or r["harvest_menu"])]
    counts["safe_screen"] = f"{len(ss)} of {sum(vf.tag_of(r['path']) == 'safe_done' for r in rows)} safe_done frames"
    cells = []
    for r in ss:
        for kind in ("ready", "growing", "harvest_menu"):
            for h in r[kind]:
                cells.append(tile(im(r["path"]), h[1:], f"{short(r['path'])} {kind[:7]}\ns{h[0]:.2f}"))
    sheets["safe_screen"] = write_sheet("sheet_safe_screen.png", cells, "safe screen open but detect() reports these")

    # --- OCR (optional)
    if a.ocr:
        sd = sorted((r for r in rows if vf.tag_of(r["path"]) == "safe_done"), key=lambda r: r["path"])
        vals = []
        for r in sd:
            img = im(r["path"])
            v4, raw4 = ocr_value(img, 4)
            v6, raw6 = ocr_value(img, 6)
            v = v4 if v4 is not None and (v4 == v6 or v6 is None) else (v6 if v4 is None else None)
            vals.append((r, v, f"{raw4}|{raw6}"))
        with open(os.path.join(OUT, "ocr.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["frame", "value", "raw4|raw6"])
            for r, v, raw in vals:
                w.writerow([short(r["path"]), v, raw])
        odd = []
        for i, (r, v, raw) in enumerate(vals):
            nb = [vals[j][1] for j in (i - 1, i + 1) if 0 <= j < len(vals) and vals[j][1] is not None]
            # the safe only grows: flag unreadable values, and values that break the order with BOTH neighbours
            if v is None or (len(nb) == 2 and not (nb[0] <= v <= nb[1]) and nb[0] <= nb[1]):
                odd.append((r, v, raw))
        counts["ocr_odd"] = f"{len(odd)} of {len(vals)}"
        cells = [tile(im(r["path"]), (690, 110, 110, 26), f"{short(r['path'])}\n{v} {raw[:14]}", pad=0.3)
                 for r, v, raw in odd]
        sheets["ocr"] = write_sheet("sheet_ocr.png", cells, "safe value OCR unreadable or out of order vs neighbours")

    # --- timing summary
    def pct(v, q):
        v = sorted(v)
        return v[min(len(v) - 1, int(len(v) * q))]
    tsum = {k: (round(pct([r["ms"][k] for r in rows], .5), 2), round(pct([r["ms"][k] for r in rows], .9), 2))
            for k in ("detect", "compass", "minimap")}
    summary = {"frames": len(rows), "runs": len({os.path.dirname(r["path"]) for r in rows}),
               "counts": counts, "sheets": {k: v for k, v in sheets.items() if v},
               "timing_ms_median_p90_parallel_scan": tsum}
    json.dump(summary, open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
