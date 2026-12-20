"""For developers: turn a recorded walk (tools/record_walk.py) into a route for basemap.py: the way from the grow
room to the extra safes, every door on it (where to stand to open it, and where to stand on the other side
to close it again), and every safe (where to stand and which way to face). Players never need this: every house is
built the same, so the way in basemap.HOUSE works for all of them.

  .venv\\Scripts\\python.exe tools\\learn_walk.py runs\\walk-<time>            # print it
  ... --building                                                                     # as lines for basemap.py
  ... --picture out.png                                                              # draw it

Positions: the minimap gives the heading only up to 180 deg without the compass N, and the two choices put
the player at mirrored spots on the property. The walk is continuous (4 frames a second), so the path that
never jumps is the right one: a small Viterbi over the two choices per frame picks it.
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cv2  # noqa: E402

import inventory  # noqa: E402
import learned  # noqa: E402
import minimap  # noqa: E402
import prompt  # noqa: E402
from farm_bot import compass_heading  # noqa: E402

JUMP = 2.0  # minimap px a walking player can move between two frames (a quarter second apart)


def candidates(img):
    """[(heading, (east, north))]: one with the compass N in view, else the outline's two choices."""
    h = compass_heading(img)
    if h is not None:
        p = minimap.position(img, h)
        return [(h, p)] if p is not None else []
    o = minimap.outline(img)
    if o is None:
        return []
    out = []
    for near in (0, 180):
        hh = minimap.heading_from_outline(o[2], near)
        p = None if hh is None else minimap.position(img, hh)
        if p is not None and all(abs(p[0] - q[1][0]) > 0.01 for q in out):
            out.append((hh, p))
    return out


def best_path(cands):
    """Pick one candidate per frame so the path never jumps (frames without candidates are skipped)."""
    idx = [i for i, c in enumerate(cands) if c]
    cost = {(idx[0], k): 0.0 for k in range(len(cands[idx[0]]))}
    back = {}
    for a, b in zip(idx, idx[1:]):
        gap = b - a
        for kb, (_, pb) in enumerate(cands[b]):
            best = None
            for ka, (_, pa) in enumerate(cands[a]):
                d = math.hypot(pb[0] - pa[0], pb[1] - pa[1])
                c = cost[(a, ka)] + (d if d <= JUMP * gap else 10 * d)
                if best is None or c < best[0]:
                    best = (c, ka)
            cost[(b, kb)] = best[0]
            back[(b, kb)] = best[1]
    last = idx[-1]
    k = min(range(len(cands[last])), key=lambda kk: cost[(last, kk)])
    pick = {}
    for b in reversed(idx):
        pick[b] = cands[b][k]
        if (b, k) in back:
            k = back[(b, k)]
    return pick  # frame index -> (heading, (east, north))


def smooth(pick, i, r=2):
    pts = [pick[j][1] for j in range(i - r, i + r + 1) if j in pick]
    if not pts:
        return None
    xs, ys = sorted(p[0] for p in pts), sorted(p[1] for p in pts)
    return (xs[len(xs) // 2], ys[len(ys) // 2])


def learn(walk_dir):
    rows = [json.loads(line) for line in open(os.path.join(walk_dir, "walk.jsonl"), encoding="utf-8")]
    frames = {r["frame"]: r for r in rows if "press" not in r}
    presses = [r["frame"] for r in rows if "press" in r]
    n = max(frames)
    imgs = {i: cv2.imread(os.path.join(walk_dir, f"{i:05d}.jpg")) for i in range(1, n + 1)}
    cands = [[] for _ in range(n + 1)]
    reads, kinds = {}, {}
    for i, img in imgs.items():
        if img is None:
            continue
        cands[i] = candidates(img)
        reads[i] = prompt.read(img)
        kinds[i] = inventory.safe_kind(img)
    pick = best_path(cands)

    def pose(i):
        """Smoothed position and the heading at frame i (nearest frame with one)."""
        for j in sorted(pick, key=lambda j: abs(j - i)):
            if abs(j - i) > 4:
                break
            return smooth(pick, j), pick[j][0]
        return None, None

    def first_read(js):
        for j in js:
            if reads.get(j, (None, None))[0]:
                return j, reads[j]
        return None, (None, None)

    events, used_screens = [], set()
    for p in presses:
        pos, h = pose(p)
        if pos is None:
            continue
        # a safe whose screen opens right after the press (the prompt may never have been caught)
        opened = next((j for j in range(p + 1, p + 9) if kinds.get(j)), None)
        if opened is not None and kinds.get(p) is None:
            start = opened
            while kinds.get(start - 1):
                start -= 1
            if start not in used_screens:
                used_screens.add(start)
                events.append({"frame": p, "type": "safe", "kind": kinds[opened], "pos": pos, "heading": h})
            continue
        # the prompt just before the press (or right after it: pressed the moment it showed up),
        # and what it turned into: a door's button flips between Open and Close
        _, (head, btn) = first_read(range(p, p - 4, -1))
        if head is None:
            _, (head, btn) = first_read(range(p + 1, p + 3))
        later = [reads[j] for j in range(p + 2, p + 12) if j in reads]
        if head == "door" and btn == "open" and ("door", "close") in later:
            events.append({"frame": p, "type": "door_open", "pos": pos, "heading": h})
        elif head == "door" and btn == "close" and (("door", "open") in later or (None, None) in later):
            events.append({"frame": p, "type": "door_close", "pos": pos, "heading": h})
        elif head == "gate":
            events.append({"frame": p, "type": "gate", "pos": pos, "heading": h})
    # a door opened twice in a row (E pressed again before it moved): keep the first press
    events = [e for k, e in enumerate(events)
              if not (k and e["type"] == "door_open" and events[k - 1]["type"] == "door_open")]
    # the way out: from the start to the last safe; doors as (open side, close side) pairs
    last_safe = max((e["frame"] for e in events if e["type"] == "safe"), default=None)
    if last_safe is None:
        raise SystemExit("no safe was opened on this walk")
    if any(e["type"] == "gate" and e["frame"] < last_safe for e in events):
        raise SystemExit("the walk to the safes goes through a gate: its prompt says Press both ways, so the "
                         "bot can't check it's shut. Record a walk that only uses doors.")
    steps, last_pt, opened = [], None, None
    ev = {e["frame"]: e for e in events}
    for i in range(1, last_safe + 1):
        e = ev.get(i)
        if e and e["type"] == "door_open":
            opened = e
            continue
        if e and e["type"] == "door_close" and opened:
            steps.append({"door": {"a": [*map(_r, opened["pos"]), _r(opened["heading"])],
                                   "b": [*map(_r, e["pos"]), _r(e["heading"])]}})
            opened, last_pt = None, e["pos"]
            continue
        if e and e["type"] == "safe":
            steps.append({"safe": {"kind": e["kind"], "pos": list(map(_r, e["pos"])), "facing": _r(e["heading"])}})
            last_pt = e["pos"]
            continue
        if opened or i not in pick:
            continue  # inside a doorway: the door step walks from its open side to its close side
        p = smooth(pick, i)
        if p and (last_pt is None or math.hypot(p[0] - last_pt[0], p[1] - last_pt[1]) >= 2.0):
            steps.append({"walk": list(map(_r, p))})
            last_pt = p
    if opened:
        raise SystemExit(f"a door opened at frame {opened['frame']} was never closed on the way out")
    return {"steps": steps, "events": events, "path": {i: pick[i][1] for i in pick}}


def _r(v):
    return round(float(v), 1)


def picture(route, out):
    import numpy as np
    S = 14
    img = np.full((620, 700, 3), 30, np.uint8)
    to = lambda p: (int(260 + p[0] * S), int(330 - p[1] * S))  # noqa: E731
    pts = [route["path"][k] for k in sorted(route["path"])]
    for a, b in zip(pts, pts[1:]):
        cv2.line(img, to(a), to(b), (90, 90, 90), 1)
    prev = None
    for s in route["steps"]:
        if "walk" in s:
            q = s["walk"]
            cv2.circle(img, to(q), 3, (200, 200, 200), -1)
        elif "door" in s:
            a, b = s["door"]["a"], s["door"]["b"]
            cv2.line(img, to(a), to(b), (0, 140, 255), 3)
            cv2.putText(img, "door", to(b), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 140, 255), 1)
            q = b
        else:
            q = s["safe"]["pos"]
            cv2.circle(img, to(q), 6, (0, 220, 0), 2)
            cv2.putText(img, s["safe"]["kind"].split("_")[0], to(q), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 220, 0), 1)
        if prev:
            cv2.line(img, to(prev), to(q), (255, 255, 255), 1)
        prev = q if "door" not in s else s["door"]["b"]
    home = learned.home()
    if home:
        cv2.circle(img, to(home), 8, (255, 0, 255), 2)
        cv2.putText(img, "grow room", to(home), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 0, 255), 1)
    cv2.imwrite(out, img)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("walk_dir")
    ap.add_argument("--building", action="store_true", help="in building coordinates, for basemap.py (the bot has to "
                    "have been started at this base before, so it knows which way it faces)")
    ap.add_argument("--picture")
    a = ap.parse_args()
    route = learn(a.walk_dir)
    for e in route["events"]:
        print(f"frame {e['frame']:4d}  {e['type']:10s} {e.get('kind', ''):12s} at ({e['pos'][0]:.1f},{e['pos'][1]:.1f}) heading {e['heading']:.0f}")
    print(f"\n{len(route['steps'])} steps:")
    for s in route["steps"]:
        print("  ", s)
    if a.picture:
        picture(route, a.picture)
    if a.building:
        d = learned.base_dir()
        if d is None:
            raise SystemExit("start the bot once in the grow room first: it doesn't know which way this base faces")
        at = lambda v: tuple(round(q, 1) for q in learned.to_building(v[:2], d))  # noqa: E731
        turn = lambda h: round((h - d + 180) % 360 - 180)  # noqa: E731
        for s in route["steps"]:
            if "walk" in s:
                print(f'    {{"walk": {at(s["walk"])}}},')
            elif "door" in s:
                print('    {"door": {' + ", ".join(f'"{k}": {(*at(v), turn(v[2]))}' for k, v in s["door"].items()) + "}},")
            else:
                print(f'    {{"safe": {(*at(s["safe"]["pos"]), turn(s["safe"]["facing"]))}}},  # {s["safe"]["kind"]}')


if __name__ == "__main__":
    main()
