"""Harvest schedule for the grow tables: which table is due when, learned from the bot's own harvests.

Pure logic, stdlib only, no game I/O. The bot tells it what happened; it answers "what is due, in
which order should I walk, and how long can I sleep". Saved as schedule.json next to learned.json
(user data, never shipped).

Conventions (same as minimap.py / learned.py)
  pos      (east, north) in minimap px relative to the building centre
  heading  camera heading in degrees, 0 = north, positive = east/clockwise
  t        time.time() seconds

How it learns the grow time
  * Two harvests of the same table t1 < t2:   grow <= t2 - t1   (an UPPER bound: it may have sat ready)
  * Seen ready at t (green check):             grow <= t - last_harvest   (upper bound)
  * Arrived / looked and it was not ready:     grow >  t - last_harvest   (a LOWER bound)
  The estimate is a low percentile of recent upper bounds, pulled a little earlier ("probe") so the
  schedule keeps discovering a shorter grow time (upgrades), and never below recent lower bounds.

Identity
  A table is a standing spot + the heading the bot faces when it presses E there. A harvest matches an
  existing table when the spot is within ~1.2 px and the heading within ~50 deg. A heading misread by
  180 deg is handled two ways: (a) the position came out right, only the heading flipped -> accepted
  if the spot matches very closely; (b) the position was computed with the flipped heading, so it is
  mirrored through the building centre (minimap.position() does this: (e, n) -> (-e, -n)) ->
  accepted if the un-mirrored spot matches.

Typical use (see sim/grow_room_sim.py for a full loop)
  s = Schedule.load(path)
  tid = s.register_harvest(pos, heading, time.time(), table_id=planned_id)   # after each harvest
  s.mark_not_ready(tid, time.time())                                         # walked there, clock icon
  due = s.due_tables(now, slack_s=60); route = s.plan_route(pos, due)
  sleep(min(s.seconds_until_next(now) or 600, 300)); s.save(path)
"""
from __future__ import annotations

import itertools
import json
import math
import os
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

Pos = Tuple[float, float]

FORMAT_VERSION = 1


# ------------------------------------------------------------------ small helpers
def _angdiff(a: float, b: float) -> float:
    """Absolute circular difference in degrees, 0..180."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _dist(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _median(v: Sequence[float]) -> float:
    s = sorted(v)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _percentile(v: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile, q in 0..1."""
    s = sorted(v)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * q
    lo = int(math.floor(k))
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def _circ_mean(v: Iterable[float]) -> Optional[float]:
    v = list(v)
    if not v:
        return None
    x = sum(math.cos(math.radians(a)) for a in v)
    y = sum(math.sin(math.radians(a)) for a in v)
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return v[-1] % 360.0
    return math.degrees(math.atan2(y, x)) % 360.0


# ------------------------------------------------------------------ table record
class Table:
    """One harvest spot. Fields are plain data so to_dict/from_dict stay trivial."""

    def __init__(self, tid: int):
        self.id = tid
        self.positions: List[List[float]] = []   # recent readings [e, n]
        self.headings: List[float] = []          # recent headings (flip-corrected)
        self.harvests: List[float] = []          # recent harvest times
        self.ubs: List[List[float]] = []         # [t, seconds]  grow <= seconds
        self.lbs: List[List[float]] = []         # [t, seconds]  grow >  seconds
        self.retry_after: Optional[float] = None  # not-ready backoff, cleared on harvest
        self.not_ready_streak = 0
        self.seen_ready_at: Optional[float] = None

    # running estimates
    @property
    def pos(self) -> Pos:
        return (_median([p[0] for p in self.positions]), _median([p[1] for p in self.positions]))

    @property
    def heading(self) -> Optional[float]:
        return _circ_mean(self.headings)

    @property
    def last_harvest(self) -> Optional[float]:
        return self.harvests[-1] if self.harvests else None

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "positions", "headings", "harvests", "ubs", "lbs",
                                               "retry_after", "not_ready_streak", "seen_ready_at")}

    @classmethod
    def from_dict(cls, d: dict) -> "Table":
        t = cls(int(d["id"]))
        for k in ("positions", "headings", "harvests", "ubs", "lbs", "retry_after",
                  "not_ready_streak", "seen_ready_at"):
            if k in d:
                setattr(t, k, d[k])
        return t


# ------------------------------------------------------------------ schedule
class Schedule:
    """Table identities, grow-time learning and route planning. All times in seconds."""

    def __init__(self, *, prior_grow_s: float = 25 * 60, min_grow_s: float = 5 * 60,
                 max_grow_s: float = 120 * 60, match_radius: float = 1.2, heading_tol: float = 50.0,
                 flip_radius: float = 0.5, merge_radius: float = 0.6, percentile: float = 0.15,
                 probe_frac: float = 0.02, lb_margin_s: float = 30.0, retry_base_s: float = 60.0,
                 retry_growth: float = 1.6, retry_max_s: float = 600.0, history: int = 15,
                 dup_window_s: float = 25.0, adopt_radius: float = 3.0):
        self.prior_grow_s = prior_grow_s
        self.min_grow_s = min_grow_s
        self.max_grow_s = max_grow_s
        self.match_radius = match_radius
        self.heading_tol = heading_tol
        self.flip_radius = flip_radius
        self.merge_radius = merge_radius
        self.percentile = percentile
        self.probe_frac = probe_frac
        self.lb_margin_s = lb_margin_s
        self.retry_base_s = retry_base_s
        self.retry_growth = retry_growth
        self.retry_max_s = retry_max_s
        self.history = history
        self.dup_window_s = dup_window_s
        self.adopt_radius = adopt_radius
        self.tables: Dict[int, Table] = {}
        self.aliases: Dict[int, int] = {}       # merged-away id -> surviving id
        self._next_id = 1

    # -------------------------------------------------------------- identity
    def resolve(self, table_id: int) -> Optional[int]:
        """Current id for an id the caller may hold from before a merge (None if unknown)."""
        seen = set()
        while table_id in self.aliases and table_id not in seen:
            seen.add(table_id)
            table_id = self.aliases[table_id]
        return table_id if table_id in self.tables else None

    def find_table(self, pos: Pos, heading_deg: Optional[float]) -> Tuple[Optional[int], Pos, Optional[float]]:
        """Match a reading to a known table. Returns (id or None, corrected pos, corrected heading).
        The corrected values undo a detected 180-degree flip."""
        best = None  # (score, tid, pos, heading)
        mirrored = (-pos[0], -pos[1])
        for tb in self.tables.values():
            th = tb.heading
            cands = []
            d = _dist(pos, tb.pos)
            if heading_deg is None or th is None:
                if d <= self.match_radius:
                    cands.append((d, pos, heading_deg))
            else:
                if d <= self.match_radius and _angdiff(heading_deg, th) <= self.heading_tol:
                    cands.append((d + _angdiff(heading_deg, th) / 200.0, pos, heading_deg))
                flipped = (heading_deg + 180.0) % 360.0
                if _angdiff(flipped, th) <= self.heading_tol:
                    if d <= self.flip_radius:                       # heading-only flip
                        cands.append((d + 0.5, pos, flipped))
                    dm = _dist(mirrored, tb.pos)
                    if dm <= self.match_radius:                     # position mirrored by the flip
                        cands.append((dm + 0.25, mirrored, flipped))
            for score, p, h in cands:
                if best is None or score < best[0]:
                    best = (score, tb.id, p, h)
        if best is None:
            return None, self._unmirror_if_implausible(pos), heading_deg
        return best[1], best[2], best[3]

    def _unmirror_if_implausible(self, pos: Pos) -> Pos:
        """A new spot far from the room while its mirror is inside it is a flipped-heading reading."""
        if len(self.tables) < 2:
            return pos
        cx = _median([t.pos[0] for t in self.tables.values()])
        cy = _median([t.pos[1] for t in self.tables.values()])
        if _dist(pos, (cx, cy)) > 12 and _dist((-pos[0], -pos[1]), (cx, cy)) < 8:
            return (-pos[0], -pos[1])
        return pos

    def register_harvest(self, pos: Pos, heading_deg: Optional[float], t: float,
                         table_id: Optional[int] = None) -> int:
        """Record a harvest at `pos` facing `heading_deg` at time t; returns the table id.

        Pass table_id when the bot walked to a planned table: it is trusted only if the reading is within
        match_radius of that table (or of its mirror) and the heading agrees within heading_tol (tables
        are only 2-5 px apart, so a looser hint would book a neighbour's harvest here); otherwise normal
        matching applies."""
        tid = None
        if table_id is not None:
            tid = self.resolve(table_id)
            if tid is not None:
                tb0 = self.tables[tid]
                th = tb0.heading
                ok_h = lambda h: h is None or th is None or _angdiff(h, th) <= self.heading_tol
                if _dist(pos, tb0.pos) <= self.match_radius and ok_h(heading_deg):
                    pass
                else:
                    mpos = (-pos[0], -pos[1])
                    mh = None if heading_deg is None else (heading_deg + 180.0) % 360.0
                    if _dist(mpos, tb0.pos) <= self.match_radius and ok_h(mh):
                        pos, heading_deg = mpos, mh
                    else:
                        tid = None
        if tid is None:
            tid, pos, heading_deg = self.find_table(pos, heading_deg)
        # The same harvest seen twice (E didn't register and was pressed again a few seconds later):
        # one harvest, not a second table.
        if tid is not None and self.tables[tid].last_harvest is not None \
                and 0 <= t - self.tables[tid].last_harvest < self.dup_window_s:
            return tid
        # A table can't regrow within min_grow_s: if the matched spot was harvested more recently than
        # that, this is a different table harvested from (almost) the same place -> its own spot.
        if tid is not None and self.tables[tid].last_harvest is not None \
                and 0 <= t - self.tables[tid].last_harvest < self.min_grow_s:
            tid = None
        adopted = False
        if tid is None:
            # The same table is often reached from a new spot. If a known spot nearby is due (or overdue)
            # right now, this harvest is almost certainly that table: the spot moves here (future visits
            # use this pose) and keeps its history, instead of a new spot plus a stale one.
            def across_aisle(tb):  # nearly the same spot but facing away: the table on the other side
                return (_dist(pos, tb.pos) < 1.5 and heading_deg is not None and tb.heading is not None
                        and _angdiff(heading_deg, tb.heading) > 90)
            cands = [tb for tb in self.tables.values()
                     if _dist(pos, tb.pos) <= self.adopt_radius and not across_aisle(tb)
                     and (d := self.due_time(tb.id)) is not None and d <= t + 60
                     and tb.last_harvest is not None and t - tb.last_harvest >= self.min_grow_s]
            if cands:
                tid = min(cands, key=lambda tb: _dist(pos, tb.pos)).id
                adopted = True
        if tid is None:
            tid = self._next_id
            self._next_id += 1
            self.tables[tid] = Table(tid)
        tb = self.tables[tid]
        if adopted:
            tb.positions, tb.headings = [], []
        tb.positions.append([round(pos[0], 2), round(pos[1], 2)])
        if heading_deg is not None:
            tb.headings.append(round(heading_deg % 360.0, 1))
        last = tb.last_harvest
        if last is not None and t > last:
            tb.ubs.append([t, t - last])
        tb.harvests.append(t)
        tb.retry_after = None
        tb.not_ready_streak = 0
        tb.seen_ready_at = None
        self._trim(tb)
        return self._maybe_merge(tid)

    def _trim(self, tb: Table) -> None:
        h = self.history
        del tb.positions[:-h], tb.headings[:-h], tb.harvests[:-h], tb.ubs[:-h], tb.lbs[:-h]

    def _maybe_merge(self, tid: int) -> int:
        """Merge `tid` with another table at the same spot+heading, if their harvests never overlap
        (two harvests closer than min_grow_s apart would prove they are different tables)."""
        a = self.tables[tid]
        for other in list(self.tables.values()):
            if other.id == tid or _dist(a.pos, other.pos) > self.merge_radius:
                continue
            if a.heading is not None and other.heading is not None and \
                    _angdiff(a.heading, other.heading) > self.heading_tol:
                continue
            times = sorted(a.harvests + other.harvests)
            if any(b - x < self.min_grow_s for x, b in zip(times, times[1:])):
                continue
            keep, gone = (a, other) if a.id < other.id else (other, a)
            keep.positions += gone.positions
            keep.headings += gone.headings
            keep.harvests = times
            keep.ubs = sorted(keep.ubs + gone.ubs) + \
                [[b, b - x] for x, b in zip(times, times[1:])
                 if not any(abs(u[0] - b) < 1e-6 for u in keep.ubs + gone.ubs)]
            keep.ubs.sort()
            keep.lbs = sorted(keep.lbs + gone.lbs)
            self._trim(keep)
            del self.tables[gone.id]
            self.aliases[gone.id] = keep.id
            return keep.id
        return tid

    # -------------------------------------------------------------- observations
    def mark_not_ready(self, table_id: int, t: float, visited: bool = True) -> None:
        """The table was checked at t and was still growing (estimate too low).

        visited=True (walked there): due moves to t + backoff (60 s, x1.6 per repeat, max 10 min).
        visited=False (merely seen growing from afar): only the lower bound is recorded, plus a short
        hold so it is not visited in the next minute."""
        tid = self.resolve(table_id)
        if tid is None:
            return
        tb = self.tables[tid]
        if tb.last_harvest is not None and t > tb.last_harvest:
            tb.lbs.append([t, t - tb.last_harvest])
        if visited:
            back = min(self.retry_max_s, self.retry_base_s * self.retry_growth ** tb.not_ready_streak)
            tb.not_ready_streak += 1
        else:
            back = self.retry_base_s
        tb.retry_after = max(tb.retry_after or 0.0, t + back)
        tb.seen_ready_at = None
        self._trim(tb)
        # Stale spot: the same physical table is often harvested from another standing spot, which
        # becomes a separate entry; this one then never turns ready again. A real table is always ready
        # one grow time after its harvest, so not ready on 2 visits in a row, 1.5 grow times after its
        # last harvest -> drop it (a wrong drop costs little: the next harvest there re-creates it).
        if visited and tb.not_ready_streak >= 2 and tb.last_harvest is not None \
                and t - tb.last_harvest > 1.5 * self._interval_estimate():
            self.retire(tid)

    def postpone(self, table_id: int, t: float, seconds: float = 90.0) -> None:
        """We went to check the table but couldn't (blocked, table not in view): try again later. Unlike
        mark_not_ready this says nothing about the grow time. Unreachable for long -> forget it."""
        tid = self.resolve(table_id)
        if tid is None:
            return
        tb = self.tables[tid]
        back = min(self.retry_max_s, seconds * self.retry_growth ** min(tb.not_ready_streak, 8))
        tb.retry_after = max(tb.retry_after or 0.0, t + back)  # longer each time it can't be checked
        tb.not_ready_streak += 1
        if tb.not_ready_streak >= 4 and tb.last_harvest is not None \
                and t - tb.last_harvest > 2.0 * self._interval_estimate():
            self.retire(tid)

    def _interval_estimate(self) -> float:
        """Grow time from harvest intervals alone (or the prior): unaffected by not-ready visits."""
        all_ubs = self._valid_ubs([s for tb in self.tables.values() for _, s in tb.ubs[-8:]])
        return self._clamp(_percentile(all_ubs, self.percentile) if all_ubs else self.prior_grow_s)

    def retire(self, table_id: int) -> None:
        """Forget a table (stale duplicate spot)."""
        tid = self.resolve(table_id)
        if tid is not None:
            del self.tables[tid]
            self.aliases = {k: v for k, v in self.aliases.items() if v != tid}

    def drop_outside(self, inside) -> int:
        """Forget spots that aren't in this base's grow room (saved at another base, or misread).
        `inside(pos)` -> True / False / None (can't tell: kept). Returns how many went."""
        out = [tid for tid, tb in self.tables.items() if inside(tb.pos) is False]
        for tid in out:
            self.retire(tid)
        return len(out)

    def note_seen_growing(self, table_id: int, t: float) -> None:
        """Clock icon seen on a known table without walking to it (same as mark_not_ready(visited=False))."""
        self.mark_not_ready(table_id, t, visited=False)

    def note_seen_ready(self, table_id: int, t: float) -> None:
        """Green check seen on a known table: it is due now, and grow <= t - last harvest."""
        tid = self.resolve(table_id)
        if tid is None:
            return
        tb = self.tables[tid]
        if tb.seen_ready_at is None:
            tb.seen_ready_at = t
            if tb.last_harvest is not None and t > tb.last_harvest:
                tb.ubs.append([t, t - tb.last_harvest])
                self._trim(tb)
        tb.retry_after = None

    # -------------------------------------------------------------- grow time
    def _clamp(self, s: float) -> float:
        return max(self.min_grow_s, min(self.max_grow_s, s))

    def _valid_ubs(self, values: List[float]) -> List[float]:
        v = [x for x in values if self.min_grow_s <= x <= self.max_grow_s]
        if len(v) >= 3:                       # outlier guard: an implausibly short interval
            m = _median(v)                    # (misidentified table) must not drag the estimate down
            v = [x for x in v if x >= 0.6 * m]
        return v

    def _recent_lbs(self, tb: Table) -> List[float]:
        """Lower bounds from the last ~3 grow cycles (older ones may predate an upgrade)."""
        since = tb.harvests[-3] if len(tb.harvests) >= 3 else -math.inf
        return [s for (t, s) in tb.lbs if t >= since]

    def grow_time(self, table_id: Optional[int] = None) -> float:
        """Estimated grow time in seconds: global, or for one table when it has >= 2 upper bounds."""
        all_ubs = self._valid_ubs([s for tb in self.tables.values() for _, s in tb.ubs[-8:]])
        if all_ubs:
            est = _percentile(all_ubs, self.percentile) * (1.0 - self.probe_frac)
        else:
            est = self.prior_grow_s
        # only "not ready at t" evidence from tables that were harvested after t (a stale duplicate spot
        # never turns ready, so its lower bounds just keep growing and would drag everything up)
        all_lbs = [s for tb in self.tables.values() for (lt, s) in tb.lbs
                   if (len(tb.harvests) < 3 or lt >= tb.harvests[-3]) and any(h > lt for h in tb.harvests)]
        if all_lbs and table_id is None:
            est = max(est, _median(all_lbs) + self.lb_margin_s)
        if table_id is not None:
            tid = self.resolve(table_id)
            if tid is not None:
                tb = self.tables[tid]
                own = self._valid_ubs([s for _, s in tb.ubs[-4:]])
                if len(own) >= 2:
                    est = min(own) * (1.0 - self.probe_frac)
                lbs = self._recent_lbs(tb)
                if lbs:
                    est = max(est, max(lbs) + self.lb_margin_s)
        return self._clamp(est)

    # -------------------------------------------------------------- planning
    def due_time(self, table_id: int) -> Optional[float]:
        """When this table should next be harvested (None if never harvested: unschedulable)."""
        tid = self.resolve(table_id)
        if tid is None:
            return None
        tb = self.tables[tid]
        if tb.seen_ready_at is not None:
            return tb.seen_ready_at
        if tb.last_harvest is None:
            return None
        due = tb.last_harvest + self.grow_time(tid)
        if tb.retry_after is not None:
            due = max(due, tb.retry_after)
        return due

    def due_tables(self, now: float, slack_s: float = 60.0) -> List[int]:
        """Ids due by now + slack_s, earliest first. Use slack ~ the walk time of a round."""
        out = [(d, tid) for tid in self.tables
               if (d := self.due_time(tid)) is not None and d <= now + slack_s]
        return [tid for _, tid in sorted(out)]

    def next_due_time(self, now: float) -> Optional[float]:
        """Earliest due time of any schedulable table (may be in the past), or None."""
        ds = [d for tid in self.tables if (d := self.due_time(tid)) is not None]
        return min(ds) if ds else None

    def seconds_until_next(self, now: float) -> Optional[float]:
        """Seconds the bot may sleep before something is due (0 if overdue, None if nothing known)."""
        d = self.next_due_time(now)
        return None if d is None else max(0.0, d - now)

    def table_pos(self, table_id: int) -> Pos:
        """Running (median) standing spot of a table."""
        return self.tables[self.resolve(table_id)].pos

    def table_heading(self, table_id: int) -> Optional[float]:
        """Running (circular mean) heading the bot faces when harvesting there."""
        return self.tables[self.resolve(table_id)].heading

    def plan_route(self, start_pos: Pos, table_ids: Sequence[int]) -> List[int]:
        """Order to visit `table_ids` from start_pos minimising walking (open path, minimap px).
        Exact for <= 7 tables, nearest-neighbour + 2-opt above that."""
        ids = []
        for i in table_ids:
            r = self.resolve(i)
            if r is not None and r not in ids:
                ids.append(r)
        if len(ids) <= 1:
            return ids
        pts = {i: self.tables[i].pos for i in ids}

        def length(order: Sequence[int]) -> float:
            p, s = start_pos, 0.0
            for i in order:
                s += _dist(p, pts[i])
                p = pts[i]
            return s

        if len(ids) <= 7:
            return list(min(itertools.permutations(ids), key=length))
        order, p, left = [], start_pos, set(ids)
        while left:
            nxt = min(left, key=lambda i: (_dist(p, pts[i]), i))
            order.append(nxt)
            left.remove(nxt)
            p = pts[nxt]
        improved = True
        while improved:
            improved = False
            for i in range(len(order) - 1):
                for j in range(i + 1, len(order)):
                    cand = order[:i] + order[i:j + 1][::-1] + order[j + 1:]
                    if length(cand) < length(order) - 1e-9:
                        order, improved = cand, True
        return order

    @staticmethod
    def route_length(start_pos: Pos, points: Sequence[Pos]) -> float:
        """Walking distance (px) through `points` in order."""
        s, p = 0.0, start_pos
        for q in points:
            s += _dist(p, q)
            p = q
        return s

    # -------------------------------------------------------------- persistence
    def to_dict(self) -> dict:
        return {"version": FORMAT_VERSION, "next_id": self._next_id,
                "aliases": {str(k): v for k, v in self.aliases.items()},
                "tables": [tb.to_dict() for tb in self.tables.values()]}

    @classmethod
    def from_dict(cls, d: dict, **params) -> "Schedule":
        s = cls(**params)
        for td in d.get("tables", []):
            tb = Table.from_dict(td)
            s.tables[tb.id] = tb
        s.aliases = {int(k): int(v) for k, v in d.get("aliases", {}).items()}
        s._next_id = max([int(d.get("next_id", 1))] + [i + 1 for i in s.tables])
        return s

    def save(self, path: str) -> None:
        """Atomic JSON write (temp file + os.replace)."""
        import time as _time
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=1)
        for i in range(20):  # Windows: fails while another process (the app) is reading the file
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                _time.sleep(0.05 * (i + 1))

    @classmethod
    def load(cls, path: str, **params) -> "Schedule":
        """Load from path; a missing or corrupt file gives an empty schedule."""
        try:
            with open(path, encoding="utf-8") as f:
                return cls.from_dict(json.load(f), **params)
        except (OSError, ValueError, KeyError, TypeError):
            return cls(**params)
