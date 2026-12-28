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
  house_slots   at which places in the house a safe really stands (basemap.SLOTS)
  best_spots, trouble, storage_tilt   where harvesting goes quickest and where the bot gets stuck (spots.py)
"""
import json
import math
import os
import shutil
import statistics as st
import time

import basemap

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


# A player can have two grow farms. The second is the same room turned half round, on the other side of the gate: a spot q
# of the first one is at TURN - q there (from where both stand on the minimap, 2026-12-23). So everything known about the
# room holds for both. use_farm() says which one is meant by "the building's coordinates" from then on.
TURN = (46.95, 1.15)
_farm = 1


def use_farm(n):
    global _farm
    _farm = 2 if n == 2 else 1


def farm():
    return _farm


def here():
    """What was learned in the farm we're in (its harvest spots, its storage, best and trouble spots)."""
    return _D if _farm == 1 else _D.setdefault("farm2", {})


def farm_at(p):
    """In or near which farm is this map position: 1, 2, or None when we don't know which way the base faces."""
    d = _D.get("base_dir")
    if d is None or p is None:
        return None
    x, y = _turned(p, d)
    return min((math.hypot(x - ROOM[0], y - ROOM[1]), 1), (math.hypot(TURN[0] - x - ROOM[0], TURN[1] - y - ROOM[1]), 2))[1]


def timers_of(n):
    """From now on schedule.json is about farm n. True: until now it was about the other one."""
    was = _D.get("timers_of", 1)
    if was != n:
        _D["timers_of"] = n
        _save()
    return was != n


def _turned(p, deg):
    r = math.radians(deg)
    return p[0] * math.cos(r) - p[1] * math.sin(r), p[0] * math.sin(r) + p[1] * math.cos(r)


def to_building(p, d):
    """Map position (east, north) -> (right, up) in the building that faces `d` (see base_dir)."""
    x, y = _turned(p, d)
    return (x, y) if _farm == 1 else (x + TURN[0], y + TURN[1])


def to_map(q, d):
    """(right, up) in the building -> map position (east, north)."""
    return _turned(q if _farm == 1 else (q[0] - TURN[0], q[1] - TURN[1]), -d)


def base_dir():
    """Which way this base faces, or None (not read yet, or a building of another size). In the second farm: the other
    way round, so positions and directions there read like in the first one."""
    d = _D.get("base_dir")
    return d if d is None or _farm == 1 else (d + 180) % 360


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
        at = [_turned(r[4], d) for r in good]
        ways.append((min(st.median(math.hypot(x - rx, y - ry) for x, y in at)
                         for rx, ry in (ROOM, (TURN[0] - ROOM[0], TURN[1] - ROOM[1]))), d))
    ways.sort()
    if ways[0][0] > 14 or ways[1][0] - ways[0][0] < 15:
        return angle, None  # not in or near the grow room: can't tell
    return angle, ways[0][1]


# Version of the minimap reader (minimap.py) and compass the saved map was measured with. 3: the minimap's stretch taken out,
# and the compass's exact scale.
READER = 3


def _spoiled(d):
    """Was this map measured with the old minimap reader, and wrongly? It took a neighbour's outline for part of
    ours and missed lines at 1920x1080: a clanmate had 90 of 146 table spots outside the grow room."""
    t = _D.get("tables", [])
    if _D.get("reader", 1) >= 2 or not t:
        return False
    b = [to_building(p, d) for p in t]
    mx, my = st.median(x for x, _ in b), st.median(y for _, y in b)
    return math.hypot(mx - ROOM[0], my - ROOM[1]) > 3.5 or sum(bool(in_grow_room(p, 1.5)) for p in t) < 0.8 * len(t)


def check_base(reads):
    """Start of a run: which way does this base face, and does what we saved fit it? Throws out what doesn't
    (the old file stays as .bak). Returns (what happened, text): "new" = another base than last time, "cleaned" =
    same base but some of it was on the wrong side, "ok", or "unknown" (nothing changed)."""
    use_farm(1)  # what's checked here are the first farm's spots
    got = read_base(reads)
    if got is None:
        return "unknown", "couldn't read which way the base faces"
    angle, d = got
    old_d, old_angle = base_dir(), angle_sum() if len(_D.get("angle_samples", [])) >= 5 else None
    if old_d is not None:
        old_angle = old_d % 180
    had = any(_D.get(k) for k in ("tables", "safe_samples"))
    if old_angle is not None and _apart(old_angle, angle, 180) > 6:  # readings of one base agree within 2
        _backup()
        # Not about this base: how fast the character walks, and which places in the house hold a safe or nightstand
        # (named places in building coordinates; 2026-12-21: a new server turned the base 90 degrees and the house
        # list was lost, though the nightstands stood where they were)
        keep = {k: _D[k] for k in ("walk_samples", "house_slots", "best_spots") if _D.get(k)}
        if _D.get("farm2", {}).get("best_spots"):
            keep["farm2"] = {"best_spots": _D["farm2"]["best_spots"]}
        _D.clear()
        _D.update(keep)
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
    for key, fits in (("tables", lambda v: in_grow_room(v)), ("safe_samples", lambda v: _grow_side(v[:2], d) and farm_at(v[:2]) == 1),
                      ("safe_routes", lambda v: all(_grow_side(q, d) for q in v))):
        if key in _D:
            keep = [v for v in _D[key] if fits(v)]
            n += len(_D[key]) - len(keep)
            _D[key] = keep
    if _D.get("reader", 1) < READER:  # which way the base faces was read up to 1.5 degrees off: from now on only new readings
        _D.pop("angle_samples", None)
        _D.pop("wh_samples", None)
    _D.pop("storage_route", None)  # up to 1.7.5 the player had to record the way to the house's safes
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


def storage_spots():
    """[(map position to stand, map position of the storage)]: where every grow room has its safe or nightstand, from
    two sides. Empty when we don't know which way the base faces."""
    d = base_dir()
    if d is None:
        return []
    return [(to_map(q, d), to_map(basemap.STORAGE, d)) for q in basemap.STORAGE_STANDS]


def in_building(p, heading):
    """A map reading as (building position, facing), or None when we don't know which way the base faces."""
    d = base_dir()
    return None if d is None or p is None or heading is None else (to_building(p, d), (heading - d) % 360)


def body(p, heading):
    """Where the player really stands on the map: the reading is a little behind them (basemap.BEHIND)."""
    a = math.radians(heading)
    return p[0] + basemap.BEHIND * math.sin(a), p[1] + basemap.BEHIND * math.cos(a)


# ---------------------------------------------------------------- tables / room
def add_table(p):
    if p is None:
        return
    t = here().setdefault("tables", [])
    t.append([round(p[0], 1), round(p[1], 1)])
    del t[:-200]
    _save()


def harvested():
    """How many harvest spots the bot saved at this base itself."""
    return len(here().get("tables", []))


def _tables(own=False):
    """Where to stand for a harvest. own: only where this bot harvested at this base itself."""
    t = here().get("tables", [])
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
    return bool(here().get("safe_samples") and here().get("nightstand_pose") == here()["safe_samples"][0][:3])


def teach_storage(p, heading, kind=None):
    """An explicit Teach replaces the old destination and its approach route."""
    here().pop("nightstand_pose", None)
    if kind and kind.endswith("nightstand"):
        here()["nightstand_pose"] = [round(p[0], 1), round(p[1], 1), round(heading, 1)]
    here().pop("safe_samples", None)
    here().pop("safe_routes", None)
    add_safe(p, heading, [])


def add_safe(p, heading, trail):
    """The safe just opened at minimap spot p. trail: recent positions (oldest first)."""
    if p is None:
        return
    s = here().setdefault("safe_samples", [])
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
        r = here().setdefault("safe_routes", [])
        r.append(route)
        del r[:-10]
    _save()


def safe():
    """(east, north, facing) of the safe, or None until learned."""
    s = here().get("safe_samples", [])
    if not s:
        return None
    x, y = st.median(v[0] for v in s), st.median(v[1] for v in s)
    good = [v for v in s if math.hypot(v[0] - x, v[1] - y) < 3] or s
    return (st.median(v[0] for v in good), st.median(v[1] for v in good), st.median(v[2] for v in good))


def safe_route():
    """Doorway points to walk through on the way to the safe (most recent successful route first)."""
    r = here().get("safe_routes", [])
    return [tuple(p) for p in reversed(r[-1])] if r else []


# ---------------------------------------------------------------- the way to the house's safes (behind doors)
def room_path(p, target, trouble=()):
    """Map points to walk through from p to target in the grow room, round the tables and the stair wall
    (target last). Just [target] when we don't know which way the base faces, or one of them isn't in there."""
    d = base_dir()
    if d is None or p is None or not (in_grow_room(p, 6.0) and in_grow_room(target, 6.0)):
        return [tuple(target[:2])]
    way = basemap.room_path(to_building(p, d), to_building(target[:2], d), trouble)
    return [to_map(q, d) for q in way[:-1]] + [tuple(target[:2])]


def storage_route():
    """The way from the grow room to the house's safes in map positions (basemap.HOUSE turned the way this base
    faces): [{"walk": [e, n]}, {"door": {"a": [e, n, facing], "b": [...]}, "key"}, {"safe": {"kind", "pos",
    "facing"}, "key"}, ...]. Door "a" = where to stand to open it on the way out, "b" = where to stand on the
    other side to close it again. Nobody has to show it any more: it's the same in every house."""
    d = base_dir()
    if d is None or _farm != 1:  # the way to the house starts in the first farm
        return []
    out = []
    for s in basemap.HOUSE:
        if "walk" in s:
            out.append({"walk": list(to_map(s["walk"], d))})
        elif "door" in s:
            door = {k: [*to_map(v[:2], d), _heading(v[2] + d)] for k, v in s["door"].items() if k != "at"}
            out.append({"door": {**door, "at": list(to_map(s["door"]["at"], d))}, "key": s["name"]})
        else:
            x, y, f = s["safe"]
            out.append({"safe": {"kind": "storage", "pos": list(to_map((x, y), d)), "facing": _heading(f + d),
                                 "at": [*to_map(s["at"], d), *to_map(s.get("out", (0, 0)), d)]}, "key": s["name"]})
    return out


def bedroom_door():
    """The door of the room where the player wakes up, in map positions (like the doors of storage_route)."""
    d = base_dir()
    if d is None or _farm != 1:
        return None
    door = basemap.BEDROOM["door"]
    return {**{k: [*to_map(door[k][:2], d), _heading(door[k][2] + d)] for k in "ab"}, "at": list(to_map(door["at"], d))}


def in_bedroom(p):
    """p: where the player really stands, on the map."""
    d = base_dir()
    return d is not None and _farm == 1 and basemap.in_bedroom(to_building(p, d))


def _heading(h):
    return (h + 180) % 360 - 180


def farm_door():
    """The way out of the farm we're in, in map positions: ([points up the stairs], door). Door "a": inside, "b": outside.
    The second farm's door is the first one's turned half round, like the rest of it."""
    d = base_dir()
    if d is None:
        return None
    up, door = [to_map(s["walk"], d) for s in basemap.HOUSE[:3]], basemap.HOUSE[3]["door"]
    return up, {**{k: [*to_map(door[k][:2], d), _heading(door[k][2] + d)] for k in "ab"}, "at": list(to_map(door["at"], d))}


SLOT_RECHECK = 24 * 3600  # s: a place where no safe stood is looked at again after a day (they can be bought)


def house_slot(name, there, low=False):
    """Remember whether a safe stands at this place of the house. low: a nightstand, only seen looking down."""
    _D.setdefault("house_slots", {})[name] = [bool(there), round(time.time()), bool(low)]
    _save()


def slot_low(name):
    """Look down first at this place? Yes for a nightstand; a place not seen yet goes by what was found elsewhere."""
    s = _D.get("house_slots", {})
    if slot_known(name):
        return bool(s[name][2])
    return any(_seen(v) and v[0] and v[2] for v in s.values())


def slot_empty(name):
    """We looked there lately and no safe stood there."""
    s = _D.get("house_slots", {}).get(name)
    return _seen(s) and not s[0] and time.time() - s[1] < SLOT_RECHECK


def slot_known(name):
    """A safe has been seen there before."""
    s = _D.get("house_slots", {}).get(name)
    return _seen(s) and bool(s[0])


def _seen(s):
    """1.8 looked at fewer places, under other names, and noted only two things: what it noted doesn't count."""
    return bool(s) and len(s) > 2


def house_safes():
    """How many safes the bot found in the house, or None if it hasn't looked yet."""
    s = _D.get("house_slots")
    s = [v for v in (s or {}).values() if _seen(v)]
    return sum(1 for v in s if v[0]) if s else None


def slots():
    """{place: "safe" / "nightstand" / None} for the places looked at so far."""
    return {k: ("nightstand" if slot_low(k) else "safe") if v[0] else None for k, v in _D.get("house_slots", {}).items() if _seen(v)}


def forget_slots():
    if _D.pop("house_slots", None) is not None:
        _save()


def add_stored(place, shot):
    """The newest picture (run folder/file) of an open storage with the weed in it; the app reads its $ from that.
    `place`: "1" / "2" for the grow farms' own storage, otherwise the house's place."""
    import time
    _D.setdefault("stored", {})[str(place)] = [shot, round(time.time())]
    _save()


def stored():
    """{place: (picture, when)}, only of this base."""
    return {k: tuple(v) for k, v in _D.get("stored", {}).items()}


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
    # long and short steps each keep their own places: a night of short ones in the grow room used to push out every
    # long one, and without those there's no walking speed (2026-12-21: 300 short ones, so the yard in 0.45 s steps too)
    same = [k for k, (t, _) in enumerate(s) if (t >= 0.6) == (secs >= 0.6)]
    for k in reversed(same[:-150]):
        del s[k]
    _walk_unsaved += 1
    if _walk_unsaved >= 5:  # not every step: the app reads this file every 1.5 s
        _walk_unsaved = 0
        _save()


def walk_model():
    """(speed px/s, slide px) from the bot's own steps: distance = slide + speed * seconds held. The
    character keeps sliding a bit after W is let go (0.15 s taps moved ~1.1 px in the first live trip), so
    a plain distance/time overestimates the speed. Robust fit (Theil-Sen: median of pairwise slopes), on
    steps that actually moved (into a wall = 0) and weren't misread. None until there are enough varied steps."""
    pts = [(t, d) for t, d in _D.get("walk_samples", []) if 0.25 <= d < 14 and t <= 3.5]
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
