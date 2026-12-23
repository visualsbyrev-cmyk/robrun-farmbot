"""What the bot learns about getting around the grow room from its own runs: best spots and trouble spots.

Best spots: at every table (and at the storage) it notes where it stood when the menu showed at the first look. Once
enough of those lie together, that place gets a trial against the usual one: taking turns, each timed. The quicker one
is used from then on, and the timing goes on, so the choice can still flip. A place that isn't clearly quicker is dropped.

Trouble spots: where it got stuck, how much time that cost, and which side got it past. The way through the room bends
round such a spot when the detour costs less than getting stuck there does on average. An old spot counts for less every
day, so it's tried again in the end.

Only for the grow room. Doors, the way to the house, what goes into the storage: none of that is touched by this.
Everything is in building coordinates (basemap.py), kept in learned.json, so "Forget my base" clears it.
ROBRUN_LEARN=0 switches it off."""
import math
import os
import statistics as st

import basemap
import learned

ON = os.environ.get("ROBRUN_LEARN", "1") != "0"
PACE = 3.0          # px a second, looks and turns included: what a walk without trouble takes
KEEP = 12           # times kept per place
TRIAL = 4           # times each place is tried before they're compared
FAILED = 15.0       # s a visit counts when the menu didn't show at all
BETTER = 0.5        # s quicker on average, or it's not worth changing
WORTH = 1.5         # s the usual place wastes on average before another one is tried at all
NEAR = 0.6          # px: the same trouble spot
AROUND = 1.0        # px to stay away from one
HALF_LIFE = 7 * 86400.0
MAX_TROUBLE = 40


# ---------------------------------------------------------------- best spots
def _place(key):
    return learned.here().setdefault("best_spots", {}).setdefault(str(key), {"seen": [], "usual": [], "own": [], "at": None, "rest": 0})


def _mean(v):
    """Average time, the single worst one left out: one moth in front of the camera shouldn't decide."""
    v = sorted(v)
    return st.mean(v[:-1] if len(v) > 3 else v)


def _group(seen):
    """The middle of the densest bunch of places, or None while there are too few together."""
    best = max(([q for q in seen if math.dist(p, q) <= 0.45] for p in seen), key=len, default=[])
    if len(best) < 5:
        return None
    return round(st.median(q[0] for q in best), 2), round(st.median(q[1] for q in best), 2)


def _fits(key, at):
    """Is `at` a place that's clearly at this table (or in front of the storage)?"""
    if key == "storage":
        return math.dist(at, basemap.STORAGE_FRONT) < 1.2
    (far, k), (second, _) = basemap.nearest(at)[:2]
    return k == int(key) - 1 and 0.2 < far < basemap.CLOSE + 0.05 and second - far > 0.45


def choose(key, here, usual):
    """The learned place to stand at table `key` (1-6) or "storage", or None: take the usual one."""
    if not ON:
        return None
    p = learned.here().get("best_spots", {}).get(str(key))
    if not p or not p["at"] or not _fits(key, p["at"]):
        return None
    if basemap.way_length(here, p["at"]) > basemap.way_length(here, usual) + 1.5:
        return None  # we're on the other side of the table: not worth walking round
    if min(len(p["own"]), len(p["usual"])) < TRIAL:  # on trial: take turns
        return tuple(p["at"]) if len(p["own"]) < len(p["usual"]) else None
    return tuple(p["at"]) if _mean(p["own"]) + BETTER <= _mean(p["usual"]) else None


def result(key, own, secs, way, at=None, first=False):
    """One visit: `own` = it went to the learned place, `secs` = from setting off until the menu showed (None: it
    didn't), `way` = px to walk, `at` = where it stood then, `first` = the menu was there at the first look.
    Returns a line for the log when something was learned."""
    if not ON:
        return None
    if secs is None and str(key) not in learned.here().get("best_spots", {}):
        return None  # never seen anything there: there may be no table at all
    p = _place(key)
    v = p["own" if own else "usual"]
    v.append(round(FAILED if secs is None else min(FAILED, max(0.0, secs - way / PACE)), 1))
    del v[:-KEEP]
    if at is not None and first and _fits(key, at):
        p["seen"].append([round(at[0], 2), round(at[1], 2)])
        del p["seen"][:-20]
    p["rest"] = max(0, p["rest"] - 1)
    name = "the storage" if key == "storage" else f"table {key}"
    if p["at"] is None:
        at = _group(p["seen"]) if not p["rest"] and len(p["usual"]) >= TRIAL and _mean(p["usual"]) > WORTH else None
        if at and _fits(key, at):
            p["at"], p["own"] = list(at), []
            return f"trying a spot at {name} where it often worked at once"
        return None
    n = min(len(p["own"]), len(p["usual"]))
    if n < TRIAL:
        return None
    gain = _mean(p["usual"]) - _mean(p["own"])
    if gain < BETTER:
        p.update(at=None, own=[], seen=[], rest=20)
        return f"the usual spot at {name} is as quick: keeping that one"
    if own and len(p["own"]) == TRIAL:
        return f"found a better spot at {name}, {gain:.1f} s quicker"
    return None


# ---------------------------------------------------------------- how far down the storage's prompt shows
def tilt():
    """Counts to look down at the storage right away, or 0: what worked the last three times, if that was the same."""
    v = learned.here().get("storage_tilt", [])[-3:]
    return v[0] if ON and len(v) == 3 and len(set(v)) == 1 else 0


def tilt_worked(counts):
    if ON:
        v = learned.here().setdefault("storage_tilt", [])
        v.append(int(counts))
        del v[:-3]


# ---------------------------------------------------------------- trouble spots
def _weight(t, now):
    """How many of its hits still count today."""
    return t["hits"] * 0.5 ** (max(0.0, now - t["last"]) / HALF_LIFE)


def stuck(at, facing, now):
    """Got stuck at `at` (building) walking toward `facing`. The thing in the way is a little ahead. Returns the spot."""
    if not ON:
        return None
    a = math.radians(facing)
    q = at[0] + 0.3 * math.sin(a), at[1] + 0.3 * math.cos(a)
    all_ = learned.here().setdefault("trouble", [])
    t = min(all_, key=lambda t: math.dist(t["at"], q), default=None)
    if t is None or math.dist(t["at"], q) > NEAR:
        t = {"at": [round(q[0], 2), round(q[1], 2)], "hits": 0, "passes": 0, "lost": [], "last": now, "sides": []}
        all_.append(t)
        if len(all_) > MAX_TROUBLE:
            all_.remove(min((x for x in all_ if x is not t), key=lambda x: _weight(x, now)))
    t["hits"] = round(_weight(t, now) + 1, 2)
    t["last"] = now
    return t


def side(t, facing, usual):
    """Which way to step round this spot: the side that got the bot past it before, walking the same way."""
    if t is None:
        return usual
    v = [ok if s == usual else not ok for s, way, ok in t["sides"] if abs((way - facing + 180) % 360 - 180) < 60]
    other = "d" if usual == "a" else "a"
    return other if v and sum(v) * 2 < len(v) else usual


def side_worked(t, facing, key, ok):
    if t is not None:
        t["sides"].append([key, round(facing), bool(ok)])
        del t["sides"][:-6]


def walked(way, hit, lost):
    """A walk through the room is over. way: its points (building), hit: the first spot it got stuck at (or None),
    lost: s it took longer than a walk without trouble."""
    if not ON:
        return
    if hit is not None:
        hit["lost"].append(round(min(60.0, max(0.0, lost)), 1))
        del hit["lost"][:-8]
    for t in learned.here().get("trouble", []):
        if t is not hit and any(basemap.beside(t["at"], a, b, 0.4) for a, b in zip(way, way[1:])):
            t["passes"] += 1
            if t["passes"] + t["hits"] > 24:
                t["passes"], t["hits"] = t["passes"] / 2, t["hits"] / 2


def costly(now):
    """[(place, px a detour round it may cost)] for the spots worth going round."""
    out = []
    for t in learned.here().get("trouble", []) if ON else ():
        n = _weight(t, now)
        if n >= 2 and t["lost"]:
            out.append((tuple(t["at"]), PACE * st.mean(t["lost"]) * n / (n + t["passes"])))
    return out
