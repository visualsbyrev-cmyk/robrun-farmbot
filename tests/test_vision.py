"""Vision regression tests (offline: saved frames only, no WindowPilot, no game input).

  .venv/Scripts/python.exe -m unittest tests.test_vision -v

  benchset   hand-labelled frames in benchset/ (truth.json): ready icons + Harvest menu
  snapshot   tests/fixtures/frames/*.jpg vs tests/fixtures/expected.json (current outputs, with tolerances);
             skipped when the frames folder is absent (it is local-only, see tests/fixtures/.gitignore)
  invariant  facts that must hold whatever the detector version
  speed      per-call budgets on this PC (numbers are printed)

After an intended detector change: python -m tests.vision_fixtures --build --keep-selection
"""
import json
import math
import os
import statistics as st
import sys
import time
import unittest

from tests import vision_fixtures as vf

import cv2  # noqa: E402  (after vision_fixtures: it puts the project folder on sys.path)

BOX_PX = 4          # icon / menu box x, y, w, h tolerance
SCORE_TOL = 0.03
COMPASS_TOL = 1.0   # deg
POS_TOL = 0.5  # px; the snapshots are from the reader before 1.7.3, the sharper one differs by up to 0.4
ANGLE_TOL = 6.0     # deg, outline angle + heading vs the learned sum
READY_X_TOL = 30    # benchset: ready icon centre vs labelled x
BUDGET_MS = {"detect": 300, "compass": 20, "minimap": 20}

BENCH = os.path.join(vf.ROOT, "benchset")


def _load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


EXP = _load_json(vf.EXPECTED) if os.path.exists(vf.EXPECTED) else None
HAVE_FRAMES = EXP is not None and os.path.isdir(vf.FRAMES) and any(
    os.path.exists(os.path.join(vf.FRAMES, k)) for k in EXP["frames"])
_saved_learned = None
_cache = {}


def setUpModule():
    global _saved_learned
    fb, mm, L = vf.vision()
    _saved_learned = L._D
    if EXP is not None:
        vf.use_learned(EXP["learned"])  # results must not drift as the live bot keeps learning


def tearDownModule():
    fb, mm, L = vf.vision()
    L._D = _saved_learned


def fixtures():
    """[(name, expected, img)] for every fixture frame present on disk (images cached)."""
    out = []
    for k, e in sorted(EXP["frames"].items()):
        if k not in _cache:
            _cache[k] = cv2.imread(os.path.join(vf.FRAMES, k))
        if _cache[k] is not None:
            out.append((k, e, _cache[k]))
    return out


_actual = {}


def actual(k, img):
    if k not in _actual:
        _actual[k] = vf.analyse(img)
    return _actual[k]


def box_diff(e, a):
    """Mismatch text for two [score, x, y, w, h] boxes, or ''."""
    bad = []
    if abs(e[0] - a[0]) > SCORE_TOL:
        bad.append(f"score {e[0]:.3f}->{a[0]:.3f}")
    if max(abs(e[i] - a[i]) for i in range(1, 5)) > BOX_PX:
        bad.append(f"box {e[1:]}->{a[1:]}")
    return ", ".join(bad)


def match_lists(exp, act):
    """Compare two lists of boxes (order-free). Returns mismatch text or ''."""
    if len(exp) != len(act):
        return f"count {len(exp)}->{len(act)} exp={[e[1:3] for e in exp]} act={[a[1:3] for a in act]}"
    left = list(act)
    out = []
    for e in exp:
        j = min(range(len(left)), key=lambda i: abs(left[i][1] - e[1]) + abs(left[i][2] - e[2]))
        d = box_diff(e, left.pop(j))
        if d:
            out.append(d)
    return "; ".join(out)


def report(test, fails, what, total):
    if fails:
        lines = "\n  ".join(fails[:25])
        more = f"\n  ... and {len(fails) - 25} more" if len(fails) > 25 else ""
        test.fail(f"{len(fails)}/{total} fixtures differ in {what}:\n  {lines}{more}")


# ====================================================================== (a) benchset truth
@unittest.skipUnless(os.path.exists(os.path.join(BENCH, "truth.json")), "benchset/ not present")
class Benchset(unittest.TestCase):
    def test_ready_icons_and_menu(self):
        fb, _, _ = vf.vision()
        truth = _load_json(os.path.join(BENCH, "truth.json"))
        found = missed = false_ready = menu_ok = 0
        notes = []
        for k, t in sorted(truth.items()):
            img = cv2.imread(os.path.join(BENCH, k + ".jpg"))
            self.assertIsNotNone(img, k)
            d = fb.detect(img)
            xs = [h[1] + h[3] // 2 for h in d["ready"]]
            free = list(xs)
            for tx in t["ready_x"]:
                near = [x for x in free if abs(x - tx) <= READY_X_TOL]
                if near:
                    found += 1
                    free.remove(near[0])
                else:
                    missed += 1
                    notes.append(f"{k}: ready at x={tx} missed (got {xs})")
            false_ready += len(free)
            notes += [f"{k}: false ready at x={x}" for x in free]
            if bool(d["harvest_menu"]) == t["menu"]:
                menu_ok += 1
            else:
                notes.append(f"{k}: harvest menu {bool(d['harvest_menu'])}, truth {t['menu']}")
        n_truth = sum(len(t["ready_x"]) for t in truth.values())
        print(f"\n    benchset: ready {found}/{n_truth} found, {false_ready} false; menu {menu_ok}/{len(truth)}",
              file=sys.stderr)
        self.assertEqual(n_truth, 12, "benchset truth changed?")
        self.assertEqual((found, false_ready, menu_ok), (12, 0, 15), "\n".join(notes))


# ====================================================================== (b) snapshot regression
@unittest.skipUnless(HAVE_FRAMES, "tests/fixtures/frames/ absent (local only): snapshot tests skipped")
class Snapshot(unittest.TestCase):
    def test_fixture_count(self):
        n = len(fixtures())
        self.assertGreaterEqual(n, 0.95 * len(EXP["frames"]), f"only {n}/{len(EXP['frames'])} fixture frames on disk")

    def test_icons(self):
        fails, fx = [], fixtures()
        for k, e, img in fx:
            a = actual(k, img)
            for kind in ("ready", "growing"):
                d = match_lists(e[kind], a[kind])
                if d:
                    fails.append(f"{k} {kind}: {d}")
        report(self, fails, "ready/growing icons", len(fx))

    def test_menus(self):
        fails, fx = [], fixtures()
        for k, e, img in fx:
            a = actual(k, img)
            for kind in ("harvest_menu", "table_menu"):
                d = match_lists(e[kind], a[kind])
                if d:
                    fails.append(f"{k} {kind}: {d}")
        report(self, fails, "menus", len(fx))

    def test_compass(self):
        fails, fx = [], fixtures()
        for k, e, img in fx:
            a = actual(k, img)
            if (e["compass"] is None) != (a["compass"] is None):
                fails.append(f"{k}: compass {e['compass']} -> {a['compass']}")
            elif e["compass"] is not None and abs(e["compass"] - a["compass"]) > COMPASS_TOL:
                fails.append(f"{k}: compass {e['compass']:.2f} -> {a['compass']:.2f}")
        report(self, fails, "compass heading", len(fx))

    def test_minimap(self):
        fails, fx = [], fixtures()
        for k, e, img in fx:
            a = actual(k, img)
            if (e["outline"] is None) != (a["outline"] is None):
                fails.append(f"{k}: outline {e['outline']} -> {a['outline']}")
            elif (e["position"] is None) != (a["position"] is None):
                fails.append(f"{k}: position {e['position']} -> {a['position']}")
            elif e["position"] is not None and math.dist(e["position"], a["position"]) > POS_TOL:
                fails.append(f"{k}: position {e['position']} -> {a['position']}")
        report(self, fails, "minimap outline/position", len(fx))


# ====================================================================== (c) invariants
def _invariant_frames():
    """Fixture frames if present, else the benchset frames (so invariants also run on another PC)."""
    if HAVE_FRAMES:
        return [(k, img) for k, _, img in fixtures()]
    out = []
    for i in range(1, 16):
        img = cv2.imread(os.path.join(BENCH, f"f{i:02d}.jpg"))
        if img is not None:
            out.append((f"f{i:02d}", img))
    return out


class Invariants(unittest.TestCase):
    def setUp(self):
        self.frames = _invariant_frames()
        if not self.frames:
            self.skipTest("no frames available")

    def test_icons_never_below_y560(self):
        fb, _, _ = vf.vision()
        bad = []
        for k, img in self.frames:
            a = actual(k, img)
            for kind in ("ready", "growing"):
                bad += [f"{k} {kind} y={h[2]} h={h[4]}" for h in a[kind] if h[2] + h[4] > fb.ICON_YMAX]
        self.assertEqual(bad, [])

    def test_ready_means_lime_or_ready_shape(self):
        """Ready = green check by colour, or (pale check under purple light) the ready template clearly
        beats the clock one. Growing icons must have neither. Weak matches never count as ready."""
        fb, _, _ = vf.vision()
        bad = []
        for k, img in self.frames:
            a = actual(k, img)
            for h, lm in zip(a["ready"], a["ready_lime"]):
                if h[0] < fb.READY_MIN_SCORE:
                    bad.append(f"{k} weak ready s={h[0]}")
                elif lm <= fb.READY_LIME and h[0] < fb.READY_TPL_MIN:
                    bad.append(f"{k} ready without colour or shape evidence s={h[0]} lime={lm}")
            bad += [f"{k} growing lime={lm}" for lm in a["growing_lime"] if lm > fb.READY_LIME]
        self.assertEqual(bad, [])

    def test_harvest_menu_implies_table_menu(self):
        bad = [k for k, img in self.frames if actual(k, img)["harvest_menu"] and not actual(k, img)["table_menu"]]
        self.assertEqual(bad, [])

    def test_compass_range(self):
        bad = [(k, actual(k, img)["compass"]) for k, img in self.frames
               if actual(k, img)["compass"] is not None and not -95 <= actual(k, img)["compass"] <= 95]
        self.assertEqual(bad, [])

    @unittest.skipUnless(HAVE_FRAMES, "needs fixture frames")
    def test_compass_minimap_angle_relation(self):
        _, mm, L = vf.vision()
        asum = L.angle_sum()
        self.assertIsNotNone(asum, "learned angle_sum missing from expected.json")
        both = bad = 0
        msgs = []
        for k, img in self.frames:
            a = actual(k, img)
            if a["compass"] is None or a["outline"] is None:
                continue
            both += 1
            res = vf.angle_residual(a["outline"][2], a["compass"], asum)
            if abs(res) > ANGLE_TOL:
                bad += 1
                msgs.append(f"{k}: outline {a['outline'][2]:.1f} + heading {a['compass']:.1f} - {asum:.1f} = {res:+.1f}")
            # heading_from_outline must give back the compass heading
            h2 = mm.heading_from_outline(a["outline"][2], a["compass"])
            if abs(((h2 - a["compass"]) + 180) % 360 - 180) > ANGLE_TOL:
                msgs.append(f"{k}: heading_from_outline {h2:.1f} vs compass {a['compass']:.1f}")
                bad += 1
        print(f"\n    angle relation checked on {both} frames (sum {asum:.1f})", file=sys.stderr)
        self.assertGreater(both, 10)
        self.assertEqual(bad, 0, "\n".join(msgs))

    @unittest.skipUnless(HAVE_FRAMES, "needs fixture frames")
    def test_safe_screen_has_no_harvest_menu(self):
        bad = [k for k, img in self.frames if vf.tag_of(k) == "safe_done" and actual(k, img)["harvest_menu"]]
        self.assertEqual(bad, [])


# ====================================================================== (d) speed
class Speed(unittest.TestCase):
    def test_budgets(self):
        fb, mm, _ = vf.vision()
        frames = [img for _, img in _invariant_frames()]
        if not frames:
            self.skipTest("no frames available")
        frames = frames[::max(1, len(frames) // 80)][:80]
        fb.detect(frames[0])  # warm template caches
        ms = {"detect": [], "compass": [], "minimap": []}
        for img in frames:
            t0 = time.perf_counter()
            fb.detect(img)
            t1 = time.perf_counter()
            hd = fb.compass_heading(img)
            t2 = time.perf_counter()
            mm.position(img, hd if hd is not None else 0.0)
            t3 = time.perf_counter()
            ms["detect"].append((t1 - t0) * 1000)
            ms["compass"].append((t2 - t1) * 1000)
            ms["minimap"].append((t3 - t2) * 1000)
        lines, over = [], []
        for k, v in ms.items():
            v.sort()
            med, p90 = st.median(v), v[min(len(v) - 1, int(len(v) * 0.9))]
            lines.append(f"{k} median {med:.1f} ms p90 {p90:.1f} ms max {v[-1]:.1f} ms")
            if med >= BUDGET_MS[k]:
                over.append(f"{k} median {med:.1f} ms >= {BUDGET_MS[k]} ms")
        print(f"\n    speed on {len(frames)} frames: " + "; ".join(lines), file=sys.stderr)
        self.assertEqual(over, [])


if __name__ == "__main__":
    unittest.main()
