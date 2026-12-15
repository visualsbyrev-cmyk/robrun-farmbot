"""Facts about THIS player's base, learned while the bot plays, saved to learned.json.

Every base is different: where the safe is, where the tables are, and how the building is turned on
the minimap. Nothing here is hard-coded: until something is learned, the bot falls back to its visual
search (which works anywhere), and it gets faster once it knows the base.

  angle_sum     minimap outline angle + compass heading (deg, mod 180); fixed per building
  outline_wh    size of the building outline on the minimap (px)
  tables        minimap spots (east, north) where harvests happened
  safe          minimap spot + heading where the LARGE SAFE prompt showed
  safe_route    points walked through just before reaching the safe
"""
import json
import math
import os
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


# ---------------------------------------------------------------- tables / room
def add_table(p):
    if p is None:
        return
    t = _D.setdefault("tables", [])
    t.append([round(p[0], 1), round(p[1], 1)])
    del t[:-200]
    _save()


def _tables():
    t = _D.get("tables", [])
    if len(t) < 4:
        return []
    mx, my = st.median(x for x, _ in t), st.median(y for _, y in t)
    # drop readings far from the rest (a misread heading mirrors the position)
    return [(x, y) for x, y in t if math.hypot(x - mx, y - my) < 15]


def table_spots(radius=2.0):
    """Distinct places where harvests happened (one per table side), merged within `radius` px."""
    out = []  # [x_sum, y_sum, n]
    for x, y in _tables():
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
