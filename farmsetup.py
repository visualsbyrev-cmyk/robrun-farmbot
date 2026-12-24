"""What the player says is on each of the six grow tables: its bushes and its upgrades (the Farm page in the app).

The upgrades give each table's grow time (roomtimes.py), so the timers are right from the first look at a table instead
of after a round or two. Nothing here has to be true: the bot still reads the bar on each table, goes by that when it
says something else, and tells the player.

Saved in farm_setup.json, the player's own file: updates, "Defaults" and "Forget my base" leave it alone.
"""
import json
import os

import roomtimes

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm_setup.json")
PATH2 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm_setup2.json")  # the second grow farm, same tables
KINDS = ("uncommon", "epic", "legendary")
UPGRADES = ("fan", "pump", "lamp")  # in the order of roomtimes.OFF
TABLES, POTS = 6, 6


def clean(d):
    """A complete setup out of whatever came in (the page, an old or broken file)."""
    d = d if isinstance(d, dict) else {}
    given = d.get("tables") if isinstance(d.get("tables"), dict) else {}
    tables = {}
    for i in range(1, TABLES + 1):
        t = given.get(str(i))
        t = t if isinstance(t, dict) else {}
        pots = t.get("pots") if isinstance(t.get("pots"), list) else []
        tables[str(i)] = {"pots": [k if k in KINDS else None for k in (pots + [None] * POTS)[:POTS]],
                          **{u: t.get(u) is True for u in UPGRADES}}
    return {"tables": tables, "reservoir": d.get("reservoir") is True}


def load(path=None):
    try:
        with open(path or PATH, encoding="utf-8") as f:
            return clean(json.load(f))
    except (OSError, ValueError):
        return clean({})


def save(d, path=None):
    path, d = path or PATH, clean(d)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, path)
    return d


def grow_time(table):
    """Seconds a table with these upgrades takes; 0 for one that wasn't filled in (nothing said about it)."""
    if not any(table["pots"]) and not any(table[u] for u in UPGRADES):
        return 0.0
    return roomtimes.BASE * (1 - sum(o for u, o in zip(UPGRADES, roomtimes.OFF) if table[u]))


def times(setup=None):
    """{table: seconds} for RoomTimes.plan()."""
    return {int(i): grow_time(t) for i, t in (setup or load())["tables"].items()}


def unplanted(setup):
    """The tables with no bush on them, when others have some. The bot doesn't go and look at those."""
    empty = {int(i) for i, t in setup["tables"].items() if not any(t["pots"])}
    return empty if len(empty) < TABLES else set()


def to_skip(sched, path):
    """The tables the bot needn't look at: nothing planted there on the Farm page. Unless it harvested one since that was
    filled in: then the page is wrong about it."""
    try:
        said = os.path.getmtime(path)
    except OSError:
        said = 0.0
    return {i for i in unplanted(load(path)) if (sched.tables[i].last or 0.0) <= said}


def upgrades_for(seconds):
    """The upgrades that most likely explain a real grow time. Fan and pump (or with the lamp) are nearly the same, so
    of two about as near it's the one bought first."""
    order = [(), ("fan",), ("fan", "pump"), ("fan", "pump", "lamp"), ("pump",), ("lamp",), ("fan", "lamp"), ("pump", "lamp")]

    def miss(ups):
        return abs(roomtimes.BASE * (1 - sum(o for u, o in zip(UPGRADES, roomtimes.OFF) if u in ups)) - seconds)
    best = min(map(miss, order))
    return next(ups for ups in order if miss(ups) < best + 90)


class Watch:
    """Tells the running bot when the player changed something on the Farm page."""

    def __init__(self, path=None):
        self.path, self.seen = path or PATH, None

    def changed(self):
        try:
            now = os.stat(self.path).st_mtime_ns
        except OSError:
            now = 0
        if now == self.seen:
            return None
        self.seen = now
        return times(load(self.path))
