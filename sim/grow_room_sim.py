"""Offline grow-room simulator: BASELINE (today's bot) vs SCHEDULE (schedule.py).

No game, no WindowPilot. Run from the project folder:
    .venv\\Scripts\\python.exe -m sim.grow_room_sim            # 10 h, seeds 1..5
    .venv\\Scripts\\python.exe -m sim.grow_room_sim --hours 4 --seeds 1 2 3

Model
  * 6 tables at real standing spots; each has its own grow time ~N(25 min, 1.5 min) plus +-20 s per
    cycle, and staggered first-ready times. A harvested table replants and grows again.
  * Bot: walks 1 minimap px per 1.5 s, harvest 8 s, look-around 5 s, sees table icons within 4 px.
    Position readings +-0.2 px; heading noise sd 6 deg; 4% of readings have the heading off by
    180 deg (half of those also mirror the position through the building centre, as minimap.position
    does when given a flipped heading).
  * Not-ready visits happen naturally when the bot arrives before a table is ready.
"""
from __future__ import annotations

import argparse
import math
import os
import random
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from schedule import Schedule  # noqa: E402

SPOTS = [(22.3, 1.5), (24.5, -0.1), (24.6, -2.7), (27.3, -1.5), (25.8, -4.7), (23.1, -7.1)]
FACING = [200.0, 110.0, 290.0, 20.0, 160.0, 250.0]   # heading the bot faces at each table
START = (25.0, -2.5)
WALK_S_PER_PX = 1.5
HARVEST_S = 8.0
LOOK_S = 5.0
VIEW_PX = 4.0
BASELINE_WAIT_S = 600.0


class Room:
    def __init__(self, rng: random.Random, grow_mean_s: float = 1500.0):
        self.rng = rng
        self.grow = [rng.gauss(grow_mean_s, 90.0) for _ in SPOTS]
        self.ready_at = [rng.uniform(0, grow_mean_s) for _ in SPOTS]

    def is_ready(self, i: int, t: float) -> bool:
        return t >= self.ready_at[i]

    def harvest(self, i: int, t: float) -> float:
        """Returns latency (ready -> harvest)."""
        lat = t - self.ready_at[i]
        self.ready_at[i] = t + self.grow[i] + self.rng.uniform(-20, 20)
        return lat


class Bot:
    def __init__(self, room: Room, rng: random.Random):
        self.room, self.rng = room, rng
        self.t = 0.0
        self.pos = START
        self.walk_s = 0.0
        self.harvests = 0
        self.lat = []
        self.wasted = 0
        self.flips = 0

    def walk(self, p):
        d = math.hypot(p[0] - self.pos[0], p[1] - self.pos[1])
        self.t += d * WALK_S_PER_PX
        self.walk_s += d * WALK_S_PER_PX
        self.pos = p

    def wait(self, s):
        self.t += max(0.0, s)

    def look(self):
        """Look around: (ready, growing) table indices in view."""
        self.t += LOOK_S
        near = [i for i, s in enumerate(SPOTS) if math.dist(s, self.pos) <= VIEW_PX]
        return ([i for i in near if self.room.is_ready(i, self.t)],
                [i for i in near if not self.room.is_ready(i, self.t)])

    def nearest_spot(self, p, max_d=1.5):
        i = min(range(len(SPOTS)), key=lambda k: math.dist(SPOTS[k], p))
        return i if math.dist(SPOTS[i], p) <= max_d else None

    def try_harvest(self, i):
        """At spot i. True if harvested, False if not ready (a wasted visit)."""
        if not self.room.is_ready(i, self.t):
            self.wasted += 1
            self.t += 2.0
            return False
        self.lat.append(self.room.harvest(i, self.t))
        self.t += HARVEST_S
        self.harvests += 1
        return True

    def reading(self, i):
        """Noisy (pos, heading) the real bot would report standing at table i."""
        e = SPOTS[i][0] + self.rng.uniform(-0.2, 0.2)
        n = SPOTS[i][1] + self.rng.uniform(-0.2, 0.2)
        h = (FACING[i] + self.rng.gauss(0, 6)) % 360
        if self.rng.random() < 0.04:
            self.flips += 1
            h = (h + 180) % 360
            if self.rng.random() < 0.5:
                e, n = -e, -n
        return (e, n), h


# ------------------------------------------------------------------ policies
def run_baseline(seed: int, hours: float) -> dict:
    rng = random.Random(seed)
    room = Room(rng)
    bot = Bot(room, random.Random(seed + 1000))
    end = hours * 3600
    while bot.t < end:
        ready, _ = bot.look()
        if ready:
            i = min(ready, key=lambda k: math.dist(SPOTS[k], bot.pos))
            bot.walk(SPOTS[i])
            bot.try_harvest(i)
            continue
        bot.wait(BASELINE_WAIT_S)
        # tour every known spot (nearest-neighbour order)
        left = list(range(len(SPOTS)))
        while left and bot.t < end:
            i = min(left, key=lambda k: math.dist(SPOTS[k], bot.pos))
            left.remove(i)
            bot.walk(SPOTS[i])
            bot.try_harvest(i)
    return _result("baseline", seed, bot, hours, room)


def run_schedule(seed: int, hours: float, sched: Schedule | None = None) -> dict:
    rng = random.Random(seed)
    room = Room(rng)
    bot = Bot(room, random.Random(seed + 1000))
    s = sched or Schedule()
    end = hours * 3600
    spot_tid = {}      # sim-side: physical spot -> table id, only to feed look-around observations

    def harvest_at(i, planned=None):
        if bot.try_harvest(i):
            p, h = bot.reading(i)
            tid = s.register_harvest(p, h, bot.t, table_id=planned)
            spot_tid[i] = tid
            return True
        if planned is not None:
            s.mark_not_ready(planned, bot.t)
        return False

    def unknown_spots():
        known = [s.table_pos(t) for t in s.tables]
        return [i for i, sp in enumerate(SPOTS) if not any(math.dist(sp, k) < 1.5 for k in known)]

    last_discovery = -1e9
    while bot.t < end:
        # 1. opportunistic look-around: harvest anything ready in view, learn from growing icons
        ready, growing = bot.look()
        for i in growing:
            if i in spot_tid:
                s.note_seen_growing(spot_tid[i], bot.t)
        if ready:
            i = min(ready, key=lambda k: math.dist(SPOTS[k], bot.pos))
            bot.walk(SPOTS[i])
            harvest_at(i, spot_tid.get(i))
            continue
        # 2. due tables, walked in planned order
        est_round = 60.0
        due = s.due_tables(bot.t, slack_s=est_round)
        if due:
            for tid in s.plan_route(bot.pos, due):
                if bot.t >= end:
                    break
                bot.walk(s.table_pos(tid))
                d = s.due_time(tid)
                if d is not None and d > bot.t:     # arrived early: wait at the table (<= slack)
                    bot.wait(d - bot.t)
                i = bot.nearest_spot(bot.pos)
                if i is None:
                    s.mark_not_ready(tid, bot.t)
                    continue
                harvest_at(i, tid)
            continue
        # 3. discovery: spots with no table yet (never harvested)
        unk = unknown_spots()
        if unk and bot.t - last_discovery >= 180:
            last_discovery = bot.t
            for i in unk:
                bot.walk(SPOTS[i])
                harvest_at(i)
            continue
        # 4. sleep until next due (capped so discovery / look-arounds still happen)
        nxt = s.seconds_until_next(bot.t)
        cap = 180.0 if unk else 600.0
        bot.wait(min(cap, nxt if nxt is not None else cap) + 0.5)
    r = _result("schedule", seed, bot, hours, room)
    r["tables_learned"] = len(s.tables)
    r["grow_est_min"] = s.grow_time() / 60
    r["grow_true_min"] = st.mean(room.grow) / 60
    return r


def _result(name, seed, bot, hours, room):
    lat = sorted(bot.lat)
    max_rate = sum(3600.0 / g for g in room.grow)
    return {"policy": name, "seed": seed, "harvests": bot.harvests,
            "per_hour": bot.harvests / hours, "max_per_hour": max_rate,
            "lat_mean_s": st.mean(lat) if lat else float("nan"),
            "lat_p90_s": lat[int(0.9 * (len(lat) - 1))] if lat else float("nan"),
            "walk_min": bot.walk_s / 60, "wasted": bot.wasted, "flips": bot.flips}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=10.0)
    ap.add_argument("--seeds", type=int, nargs="*", default=[1, 2, 3, 4, 5])
    a = ap.parse_args(argv)
    print(f"{'seed':>4} {'policy':>9} {'harv/h':>7} {'max/h':>6} {'eff%':>5} {'lat_mean':>8} "
          f"{'lat_p90':>7} {'walk_min':>8} {'wasted':>6} {'tables':>6} {'grow est/true':>13}")
    rows = []
    for seed in a.seeds:
        for fn in (run_baseline, run_schedule):
            r = fn(seed, a.hours)
            rows.append(r)
            extra = (f"{r['tables_learned']:>6} {r['grow_est_min']:6.1f}/{r['grow_true_min']:4.1f}"
                     if "tables_learned" in r else "")
            print(f"{seed:>4} {r['policy']:>9} {r['per_hour']:7.2f} {r['max_per_hour']:6.2f} "
                  f"{100 * r['per_hour'] / r['max_per_hour']:5.0f} {r['lat_mean_s']:8.0f} "
                  f"{r['lat_p90_s']:7.0f} {r['walk_min']:8.1f} {r['wasted']:6d} {extra}")
    for pol in ("baseline", "schedule"):
        rs = [r for r in rows if r["policy"] == pol]
        print(f"MEAN {pol:>9} {st.mean(r['per_hour'] for r in rs):7.2f} "
              f"{st.mean(r['max_per_hour'] for r in rs):6.2f} "
              f"{100 * st.mean(r['per_hour'] / r['max_per_hour'] for r in rs):5.0f} "
              f"{st.mean(r['lat_mean_s'] for r in rs):8.0f} {st.mean(r['lat_p90_s'] for r in rs):7.0f} "
              f"{st.mean(r['walk_min'] for r in rs):8.1f} {st.mean(r['wasted'] for r in rs):6.1f}")
    return rows


if __name__ == "__main__":
    main()
