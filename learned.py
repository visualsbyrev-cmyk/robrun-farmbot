"""Facts about THIS player's base, learned while the bot plays, saved to learned.json.

Every base is built the same: the grow room, its tables and its safe sit in the same place of the building.
What differs is which way the building faces on the map, and everything here is saved in map directions
(east, north). So at every Start the bot first reads which way this base faces (check_base): then it knows
the grow room without having to learn it, and what it saved at a base facing another way is thrown out
instead of sending it to the wrong place. In a building of another size it still learns everything itself.

  base_dir      the way the building faces (deg, 0-360): see "which way the base faces" below
  angle_sum     minimap outline angle + compass heading (deg, mod 180); fixed per building
  outline_wh    size of the building outline on the minimap (px)
  tables        minimap spots (east, north) where harvests happened
  safe          minimap spot + heading where the LARGE SAFE prompt showed
  safe_route    points walked through just before reaching the safe
"""
import json
import math
import os
import shutil
import statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "learned.json")
_D = {}


def _load():
    global _D
    try:
        with open(PATH, encoding="utf-8") as f:
            _D = json.load(f)
    except (OSError, ValueError):
        _D = {}


def _save():
    """Atomic write. On Windows the replace fails while another process (the app) is reading the
    file at that instant: retry briefly, and never crash the bot over it (next save catches up)."""
    import time
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_D, f, indent=1)
    for i in range(20):
        try:
            os.replace(tmp, PATH)
            return
        except PermissionError:
            time.sleep(0.05 * (i + 1))
    print("  learned.json is busy, saving later")


_load()


# ---------------------------------------------------------------- minimap calibration
def add_angle_sample(outline_angle, heading, outline_w, outline_h):
    """Called whenever the compass N and the minimap outline are both readable."""
    s = _D.setdefault("angle_samples", [])
    s.append(round((outline_angle + heading) % 180, 2))
    del s[:-60]
    wh = _D.setdefault("wh_samples", [])
    wh.append([round(outline_w, 1), round(outline_h, 1)])
    del wh[:-60]
    if len(s) in (5, 20, 60) or len(s) % 30 == 0:
        _save()


def angle_sum():
    """Learned outline-angle + heading, or None until 5 samples agree."""
    s = _D.get("angle_samples", [])
    if len(s) < 5:
        return None
    # circular median on a 180-degree circle
    ref = s[-1]
    d = sorted(((v - ref + 90) % 180) - 90 for v in s)
    return (ref + d[len(d) // 2]) % 180


def outline_wh():
    wh = _D.get("wh_samples", [])
    if len(wh) < 5:
        return None
    return st.median(w for w, _ in wh), st.median(h for _, h in wh)


# ---------------------------------------------------------------- which way the base faces
# Measured on three players' bases (2026-12-16..18), which face 56, 70 and 177 degrees: seen from the building
# itself, the tables, the stairs and the door of the grow room are in the same places. These are those places
# in minimap px from the building's centre, with the long side level and the grow room at the top right:
# (right, up). The spots are where the bot stood for its harvests (200 of them).
OUTLINE = (77.5, 49.3)      # the building's size on the minimap
ROOM = (17.6, 16.9)         # middle of the grow room
ROOM_BOX = (13.5, 22.0, 11.5, 23.0)
SPOTS = [(16.2, 18.6), (17.5, 15.5), (19.7, 15.4), (18.6, 18.4), (17.5, 12.5), (18.1, 21.7), (15.1, 12.8),
         (21.0, 16.7), (15.0, 21.0)]
SAFE = (11.2, 19.3, 174.0)  # in front of the grow room's large safe, and which way to face (from base_dir)


def _turned(p, deg):
    r = math.radians(deg)
    return p[0] * math.cos(r) - p[1] * math.sin(r), p[0] * math.sin(r) + p[1] * math.cos(r)


def to_building(p, d):
    """Map position (east, north) -> (right, up) in the building that faces `d`."""
    return _turned(p, d)


def to_map(q, d):
    """(right, up) in the building -> map position (east, north)."""
    return _turned(q, -d)


def base_dir():
    """Which way this base faces, or None (not read yet, or a building of another size)."""
    return _D.get("base_dir")


def _grow_side(p, d):
    """Is this map position in the half of the building with the grow room? (a misread heading puts it in
    the mirrored spot, on the other side)"""
    q = to_building(p, d)
    return q[0] * ROOM[0] + q[1] * ROOM[1] > 0


def in_grow_room(p, margin=3.0):
    """True/False, or None when we don't know which way the base faces."""
    d = base_dir()
    if d is None or p is None:
        return None
    x, y = to_building(p, d)
    x0, x1, y0, y1 = ROOM_BOX
    return x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin


def _apart(a, b, full=360.0):
    return abs(((a - b) + full / 2) % full - full / 2)


def read_base(reads):
    """(angle mod 180, direction or None) from readings taken at the start, standing in the grow room:
    [(outline angle, outline w, outline h, compass heading, (east, north))]. None: they don't agree, or it's
    another kind of building. No direction: not close enough to the grow room to tell the two ends apart."""
    if len(reads) < 2:
        return None
    s = [(a + h) % 180 for a, _, _, h, _ in reads]
    mid = min(s, key=lambda v: sum(_apart(v, w, 180) for w in s))
    good = [r for r, v in zip(reads, s) if _apart(v, mid, 180) < 4]
    if len(good) < 2 or len(good) * 2 <= len(reads):
        return None
    off = [((v - mid + 90) % 180) - 90 for v in s if _apart(v, mid, 180) < 4]
    angle = (mid + st.median(off)) % 180
    w, h = st.median(r[1] for r in good), st.median(r[2] for r in good)
    if abs(w / OUTLINE[0] - 1) > 0.08 or abs(h / OUTLINE[1] - 1) > 0.08:
        return None  # another kind of building: that one is learned the old way
    ways = []
    for d in (angle, angle + 180):  # the outline looks the same both ways round: the grow room decides
        ways.append((st.median(math.hypot(to_building(r[4], d)[0] - ROOM[0], to_building(r[4], d)[1] - ROOM[1])
                               for r in good), d))
    ways.sort()
    if ways[0][0] > 14 or ways[1][0] - ways[0][0] < 15:
        return angle, None  # not in or near the grow room: can't tell
    return angle, ways[0][1]


READER = 2  # version of the minimap reader (minimap.py) the saved spots were measured with


def _spoiled(d):
    """Was this map measured with the old minimap reader, and wrongly? It took a neighbour's outline for part of
    ours and missed lines at 1920x1080: a clanmate had 90 of 146 table spots outside the grow room."""
    t = _D.get("tables", [])
    if _D.get("reader", 1) >= READER or not t:
        return False
    b = [to_building(p, d) for p in t]
    mx, my = st.median(x for x, _ in b), st.median(y for _, y in b)
    return math.hypot(mx - ROOM[0], my - ROOM[1]) > 3.5 or sum(bool(in_grow_room(p, 1.5)) for p in t) < 0.8 * len(t)


def check_base(reads):
    """Start of a run: which way does this base face, and does what we saved fit it? Throws out what doesn't
    (the old file stays as .bak). Returns (what happened, text): "new" = another base than last time, "cleaned" =
    same base but some of it was on the wrong side, "ok", or "unknown" (nothing changed)."""
    got = read_base(reads)
    if got is None:
        return "unknown", "couldn't read which way the base faces"
    angle, d = got
    old_d, old_angle = base_dir(), angle_sum() if len(_D.get("angle_samples", [])) >= 5 else None
    if old_d is not None:
        old_angle = old_d % 180
    had = any(_D.get(k) for k in ("tables", "safe_samples", "storage_route"))
    if old_angle is not None and _apart(old_angle, angle, 180) > 6:  # readings of one base agree within 2
        _backup()
        walk = _D.get("walk_samples")  # how fast the character walks is the same everywhere
        _D.clear()
        if walk:
            _D["walk_samples"] = walk
        _remember(angle, d, reads)
        return ("new" if had else "ok"), (f"this base faces {angle:.0f} degrees (either way round), the saved one "
                                          f"{old_angle:.0f}: starting a new map")
    if d is None:
        if old_d is None:
            return "unknown", "can't tell which half of the building the grow room is in from here"
        d = old_d if _apart(old_d, angle) < 90 else (old_d + 180) % 360  # same base: keep the side we know
        return "ok", f"same base (faces {old_d:.0f} degrees)"
    before = json.dumps(_D)
    _D["base_dir"] = d
    n = 0
    if _spoiled(d):
        for key in ("tables", "safe_samples", "safe_routes", "storage_route", "prompt_spots", "angle_samples", "wh_samples"):
            n += len(_D.pop(key, []))
    for key, fits in (("tables", lambda v: in_grow_room(v)), ("safe_samples", lambda v: _grow_side(v[:2], d)),
                      ("safe_routes", lambda v: all(_grow_side(q, d) for q in v))):
        if key in _D:
            keep = [v for v in _D[key] if fits(v)]
            n += len(_D[key]) - len(keep)
            _D[key] = keep
    route = storage_route()
    first = next((s for s in route if "walk" in s or "door" in s), None)
    if first is not None and not _grow_side(first["walk"] if "walk" in first else first["door"]["a"][:2], d):
        n += 1
        _D.pop("storage_route", None)
        _D.pop("prompt_spots", None)
    if n:
        _backup(before)
    _remember(angle, d, reads)
    if n:
        return "cleaned", f"{n} saved spots didn't fit this base (faces {d:.0f} degrees): removed"
    return "ok", f"this base faces {d:.0f} degrees"


def _backup(text=None):
    try:
        if text is not None:
            with open(PATH + ".bak", "w", encoding="utf-8") as f:
                f.write(text)
        elif os.path.exists(PATH):
            shutil.copyfile(PATH, PATH + ".bak")
    except OSError:
        pass


def _remember(angle, d, reads):
    if d is not None:
        _D["base_dir"] = round(d, 2)
        _D["reader"] = READER
    if len(_D.get("angle_samples", [])) < 5:  # enough for the map to work from the first step
        _D["angle_samples"] = [round(angle, 2)] * 5
        _D["wh_samples"] = [[round(st.median(r[1] for r in reads), 1), round(st.median(r[2] for r in reads), 1)]] * 5
    _save()


def usual_safe():
    """(east, north, facing) where the grow room's large safe stands in every base, or None."""
    d = base_dir()
    if d is None:
        return None
    e, n = to_map(SAFE[:2], d)
    return e, n, ((SAFE[2] + d + 180) % 360) - 180


# ---------------------------------------------------------------- tables / room
def add_table(p):
    if p is None:
        return
    t = _D.setdefault("tables", [])
    t.append([round(p[0], 1), round(p[1], 1)])
    del t[:-200]
    _save()


def harvested():
    """How many harvest spots the bot saved at this base itself."""
    return len(_D.get("tables", []))


def _tables(own=False):
    """Where to stand for a harvest. own: only where this bot harvested at this base itself."""
    t = _D.get("tables", [])
    d = base_dir()
    if own and d is not None:
        return [(x, y) for x, y in t if in_grow_room((x, y))]
    if d is not None:  # the room is known: where everyone's tables are, plus our own harvests there
        return [to_map(q, d) for q in SPOTS] + [(x, y) for x, y in t if in_grow_room((x, y))]
    if len(t) < 4:
        return []
    mx, my = st.median(x for x, _ in t), st.median(y for _, y in t)
    # drop readings far from the rest (a misread heading mirrors the position)
    return [(x, y) for x, y in t if math.hypot(x - mx, y - my) < 15]


def table_spots(radius=2.0, own=False):
    """Distinct places to harvest from (one per table side), merged within `radius` px."""
    out = []  # [x_sum, y_sum, n]
    for x, y in _tables(own):
        for c in out:
            if math.hypot(c[0] / c[2] - x, c[1] / c[2] - y) < radius:
                c[0] += x; c[1] += y; c[2] += 1
                break
        else:
            out.append([x, y, 1])
    return [(c[0] / c[2], c[1] / c[2]) for c in out]


def room_box(margin=1.5):
    t = _tables()
    if len(t) < 4:
        return None
    xs, ys = [x for x, _ in t], [y for _, y in t]
    return (min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin)


def home():
    t = _tables()
    if len(t) < 4:
        return None
    return (st.median(x for x, _ in t), st.median(y for _, y in t))


# ---------------------------------------------------------------- safe
def nightstand():
    return bool(_D.get("safe_samples") and _D.get("nightstand_pose") == _D["safe_samples"][0][:3])


def teach_storage(p, heading, kind=None):
    """An explicit Teach replaces the old destination and its approach route."""
    _D.pop("nightstand_pose", None)
    if kind == "large_nightstand":
        _D["nightstand_pose"] = [round(p[0], 1), round(p[1], 1), round(heading, 1)]
    _D.pop("safe_samples", None)
    _D.pop("safe_routes", None)
    add_safe(p, heading, [])


def add_safe(p, heading, trail):
    """The safe just opened at minimap spot p. trail: recent positions (oldest first)."""
    if p is None:
        return
    s = _D.setdefault("safe_samples", [])
    s.append([round(p[0], 1), round(p[1], 1), round(heading or 0, 1)])
    del s[:-30]
    # route: the points we walked through ~3 and ~6 px before arriving
    route = []
    for want in (3.0, 6.0):
        for q in reversed(trail):
            if math.hypot(q[0] - p[0], q[1] - p[1]) >= want:
                route.append([round(q[0], 1), round(q[1], 1)])
                break
    if route:
        r = _D.setdefault("safe_routes", [])
        r.append(route)
        del r[:-10]
    _save()


def safe():
    """(east, north, facing) of the safe, or None until learned."""
    s = _D.get("safe_samples", [])
    if not s:
        return None
    x, y = st.median(v[0] for v in s), st.median(v[1] for v in s)
    good = [v for v in s if math.hypot(v[0] - x, v[1] - y) < 3] or s
    return (st.median(v[0] for v in good), st.median(v[1] for v in good), st.median(v[2] for v in good))


def safe_route():
    """Doorway points to walk through on the way to the safe (most recent successful route first)."""
    r = _D.get("safe_routes", [])
    return [tuple(p) for p in reversed(r[-1])] if r else []


# ---------------------------------------------------------------- storage safes (behind doors)
def set_storage_route(steps):
    """The way from the grow room to the extra safes, learned from a walk the player recorded
    (tools/learn_walk.py): [{"walk": [e, n]}, {"door": {"a": [e, n, facing], "b": [...]}},
    {"safe": {"kind", "pos", "facing"}}, ...]. Door "a" = where to stand to open it on the way out,
    "b" = where to stand on the other side to close it again."""
    _D["storage_route"] = steps
    _save()


def storage_route():
    return _D.get("storage_route") or []


# ---------------------------------------------------------------- learned from the bot's own moves
# Every walk step (W held for t seconds, then the minimap distance it moved) and every spot where a door
# or safe prompt actually showed up. The bot uses them to hold W for the right time in one go, and to walk
# straight to where the prompt shows next time instead of searching for it.
WALK_T0 = 0.08          # s of a W press before the character gets going
_walk_unsaved = 0


def add_walk_sample(secs, dist):
    global _walk_unsaved
    s = _D.setdefault("walk_samples", [])
    s.append([round(float(secs), 2), round(float(dist), 2)])
    del s[:-300]
    _walk_unsaved += 1
    if _walk_unsaved >= 5:  # not every step: the app reads this file every 1.5 s
        _walk_unsaved = 0
        _save()


def walk_model():
    """(speed px/s, slide px) from the bot's own steps: distance = slide + speed * seconds held. The
    character keeps sliding a bit after W is let go (0.15 s taps moved ~1.1 px in the first live trip), so
    a plain distance/time overestimates the speed. Robust fit (Theil-Sen: median of pairwise slopes), on
    steps that actually moved (into a wall = 0) and weren't misread. None until there are enough varied steps."""
    pts = [(t, d) for t, d in _D.get("walk_samples", []) if 0.25 <= d < 8 and t <= 2.5]
    if len(pts) < 12 or sum(1 for t, _ in pts if t >= 0.6) < 3:
        return None
    slopes = [(d2 - d1) / (t2 - t1) for i, (t1, d1) in enumerate(pts) for t2, d2 in pts[i + 1:] if abs(t2 - t1) >= 0.2]
    if len(slopes) < 10:
        return None
    v = st.median(slopes)
    if v <= 0.3:
        return None
    c = st.median(d - v * t for t, d in pts)
    return v, max(0.0, c)


def add_prompt_spot(key, p, heading):
    """Where (position, camera heading) the prompt of `key` (e.g. "door3a", "safe12") showed up."""
    if p is None or heading is None:
        return
    s = _D.setdefault("prompt_spots", {}).setdefault(key, [])
    s.append([round(p[0], 2), round(p[1], 2), round(heading, 1)])
    del s[:-10]
    _save()


def prompt_spot(key):
    """(east, north, heading) where that prompt usually shows, or None until it has been seen."""
    s = _D.get("prompt_spots", {}).get(key)
    if not s:
        return None
    hx = sum(math.cos(math.radians(v[2])) for v in s)
    hy = sum(math.sin(math.radians(v[2])) for v in s)
    return (st.median(v[0] for v in s), st.median(v[1] for v in s), math.degrees(math.atan2(hy, hx)))
