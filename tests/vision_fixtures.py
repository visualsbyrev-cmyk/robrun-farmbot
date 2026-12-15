"""Shared helpers for the vision regression tests and tools/vision_report.py.

Offline only: reads saved frames, never talks to WindowPilot or the game.

  .venv/Scripts/python.exe -m tests.vision_fixtures --build   # pick fixtures from runs/vision_report/frames.csv
                                                              # (run tools/vision_report.py first), copy them to
                                                              # tests/fixtures/frames/ and record expected.json

expected.json stores the CURRENT detector outputs (a snapshot, not ground truth): when the detector is
changed on purpose, re-run --build --keep-selection to refresh the numbers for the same frames.
"""
import argparse
import csv
import glob
import json
import math
import os
import random
import shutil
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
FRAMES = os.path.join(FIX, "frames")
EXPECTED = os.path.join(FIX, "expected.json")
RUNS = os.path.join(ROOT, "runs")
REPORT = os.path.join(RUNS, "vision_report")
FRAME_SHAPE = (804, 1430)

_fb = _mm = _learned = None


def vision():
    """(farm_bot, minimap, learned), imported lazily. Importing them opens no connection."""
    global _fb, _mm, _learned
    if _fb is None:
        import farm_bot
        import learned
        import minimap
        _fb, _mm, _learned = farm_bot, minimap, learned
    return _fb, _mm, _learned


# ------------------------------------------------------------------ learned.json is live data
def learned_snapshot():
    """The parts of learned.json the vision code reads (minimap size gate + angle sum)."""
    _, _, L = vision()
    return {k: list(L._D.get(k, [])) for k in ("angle_samples", "wh_samples")}


def use_learned(state):
    """Pin learned's in-memory state (never written to disk) so results don't drift as the bot learns."""
    _, _, L = vision()
    L._D = {k: [list(v) if isinstance(v, (list, tuple)) else v for v in vals] for k, vals in state.items()}


# ------------------------------------------------------------------ frames
def tag_of(fname):
    """'00123_goto_ready.jpg' -> 'goto_ready'."""
    b = os.path.splitext(os.path.basename(fname))[0]
    return b.split("_", 1)[1] if "_" in b else ""


def list_frames(min_age_s=600):
    """All saved run frames, skipping run folders touched in the last min_age_s (the bot may be writing)."""
    now = time.time()
    out = []
    for d in sorted(glob.glob(os.path.join(RUNS, "2*"))):
        if not os.path.isdir(d) or now - os.path.getmtime(d) < min_age_s:
            continue
        out += sorted(glob.glob(os.path.join(d, "*.jpg")))
    return out


def purple_fraction(img):
    """Share of saturated purple/magenta pixels (UV grow-light scenes)."""
    hsv = cv2.cvtColor(img[::4, ::4], cv2.COLOR_BGR2HSV)
    return float(cv2.inRange(hsv, (125, 80, 60), (165, 255, 255)).mean() / 255)


def _r(h):
    s, x, y, w, hh = h
    return [round(float(s), 4), int(x), int(y), int(w), int(hh)]


def analyse(img, timed=False):
    """Everything the vision code says about one frame, JSON-friendly."""
    fb, mm, _ = vision()
    t0 = time.perf_counter()
    d = fb.detect(img)
    t1 = time.perf_counter()
    hd = fb.compass_heading(img)
    t2 = time.perf_counter()
    o = mm.outline(img)
    pos = mm.position(img, hd) if (o is not None and hd is not None) else None
    t3 = time.perf_counter()
    lime = lambda h: round(fb.icon_lime(img[h[2]:h[2] + h[4], h[1]:h[1] + h[3]]), 4)  # noqa: E731
    r = {
        "ready": [_r(h) for h in d["ready"]],
        "growing": [_r(h) for h in d["growing"]],
        "harvest_menu": [_r(h) for h in d["harvest_menu"]],
        "table_menu": [_r(h) for h in d["table_menu"]],
        "ready_lime": [lime(h) for h in d["ready"]],
        "growing_lime": [lime(h) for h in d["growing"]],
        "compass": None if hd is None else round(float(hd), 3),
        "outline": None if o is None else [round(float(v), 3) for v in o],
        "position": None if pos is None else [round(float(v), 3) for v in pos],
    }
    if timed:
        r["ms"] = {"detect": (t1 - t0) * 1000, "compass": (t2 - t1) * 1000, "minimap": (t3 - t2) * 1000}
    return r


def angle_residual(outline_angle, heading, angle_sum):
    """(outline angle + heading) - learned sum, wrapped to -90..90."""
    return ((outline_angle + heading - angle_sum) + 90) % 180 - 90


# ------------------------------------------------------------------ fixture selection
def _select(rows, seed=7):
    rnd = random.Random(seed)
    picked = {}

    def take(pool, n, why):
        pool = [r for r in pool if r["key"] not in picked]
        # spread over runs: round-robin by run folder
        by_run = {}
        for r in pool:
            by_run.setdefault(r["run"], []).append(r)
        for v in by_run.values():
            rnd.shuffle(v)
        runs = sorted(by_run)
        rnd.shuffle(runs)
        got = 0
        while got < n and any(by_run.values()):
            for run in runs:
                if by_run[run] and got < n:
                    r = by_run[run].pop()
                    picked[r["key"]] = why
                    got += 1

    f = lambda c: float(c) if c not in ("", None) else None  # noqa: E731
    for tag in sorted({r["tag"] for r in rows}):
        take([r for r in rows if r["tag"] == tag], 6, "tag:" + tag)
    take([r for r in rows if f(r["min_icon_score"]) is not None and f(r["min_icon_score"]) < 0.85], 30, "weak icon")
    take([r for r in rows if int(r["n_ready"]) + int(r["n_growing"]) >= 4], 15, "many icons")
    take([r for r in rows if int(r["n_ready"]) >= 2], 8, "several ready")
    take([r for r in rows if r["harvest_menu"] == "1"], 15, "harvest menu active")
    take([r for r in rows if r["table_menu"] == "1" and r["harvest_menu"] == "0"], 15, "table menu greyed")
    take([r for r in rows if f(r["purple"]) > 0.25], 12, "purple light")
    take([r for r in rows if r["tag"] == "safe_done"], 10, "safe screen")
    take([r for r in rows if r["compass"] and r["has_outline"] == "1"], 15, "compass+minimap")
    take([r for r in rows if f(r["min_ready_lime"]) is not None and f(r["min_ready_lime"]) < 0.02], 15, "borderline lime")
    take([r for r in rows if f(r["detect_ms"]) > 400], 8, "slow detect")
    return picked


def build(keep_selection=False):
    fb, mm, L = vision()
    if keep_selection and os.path.exists(EXPECTED):
        with open(EXPECTED, encoding="utf-8") as f:
            old = json.load(f)
        chosen = {k: v["why"] for k, v in old["frames"].items()}
        state = old["learned"]
    else:
        csv_path = os.path.join(REPORT, "frames.csv")
        if not os.path.exists(csv_path):
            sys.exit("run tools/vision_report.py first (it writes runs/vision_report/frames.csv)")
        with open(csv_path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            r["key"] = f"{r['run']}_{r['file']}"
        chosen = _select(rows)
        state = learned_snapshot()
        os.makedirs(FRAMES, exist_ok=True)
        for k in chosen:
            run, fname = k.split("_", 1)  # run folder names have no "_"
            src = os.path.join(RUNS, run, fname)
            shutil.copy2(src, os.path.join(FRAMES, k))
    use_learned(state)
    frames = {}
    for k in sorted(chosen):
        img = cv2.imread(os.path.join(FRAMES, k))
        if img is None:
            continue
        a = analyse(img)
        a.update(tag=tag_of(k), why=chosen[k])
        frames[k] = a
    os.makedirs(FIX, exist_ok=True)
    with open(os.path.join(FIX, ".gitignore"), "w", encoding="utf-8") as f:
        f.write("# saved game frames stay local (large); expected.json is committed\nframes/\n")
    doc = {"note": "snapshot of CURRENT vision outputs (not ground truth); rebuild with "
                   "python -m tests.vision_fixtures --build --keep-selection after an intended detector change",
           "built": time.strftime("%Y-%m-%d %H:%M"), "learned": state, "frames": frames}
    with open(EXPECTED, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=0, separators=(",", ":"))
    whys = {}
    for v in chosen.values():
        whys[v.split(":")[0]] = whys.get(v.split(":")[0], 0) + 1
    print(f"{len(frames)} fixtures -> {FRAMES}\n  by reason: {whys}\n  expected: {EXPECTED}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--keep-selection", action="store_true", help="re-record expected.json for the same frames")
    a = ap.parse_args()
    if a.build:
        build(a.keep_selection)
    else:
        ap.print_help()
