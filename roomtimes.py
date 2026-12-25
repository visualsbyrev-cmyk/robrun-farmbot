"""When each of the grow room's six tables is ready.

Every grow room has the same six tables (basemap.TABLES), so there is nothing to find or to guess any more: the bot
books each harvest on the table it looked at, and goes back one grow time later. (The older schedule.py learned spots
from where harvests happened: 8 to 13 of them for six tables. On two nights only 23 of 148 trips to a "due" spot found
something to harvest. It's still used when the bot can't tell which way the base faces.)

Grow time: 60 min, and each upgrade on a table takes a part off: Fan 12%, Water Pump 14%, UV Lamp 24% (measured: 60.2 min
without, 30.1 with all three). So a table whose time isn't known yet is checked at those times instead of every few
minutes, and after every Start one table is checked early, in case upgrades were bought in between.

The player can pick each table's upgrades in the app (farmsetup.py): then that time is used from the start (`pick`). The
bar on the table's own screen still has the last word: a table that really takes another time gets that time (`real`),
and the player is told.

A table's six bushes needn't be of the same age (2026-12-22: one at 37%, five at 97%): a harvest only takes the ripe ones,
the others go on growing. `last` is when the youngest ones were planted (the last harvest); `rest` has the older ones.

Times are seconds (time.time()), tables are numbered 1-6.
"""
import copy
import json
import math
import os
import time

import basemap

BASE = 60.2 * 60
OFF = (0.12, 0.14, 0.24)
STEPS = sorted({round(BASE * (1 - sum(o for k, o in enumerate(OFF) if m >> k & 1))) for m in range(8)})
LONGEST = 125 * 60        # nothing grows longer; a table that still isn't ready then is checked every few minutes
AFTER = 3                 # s after the expected time
UNKNOWN_EVERY = 7 * 60    # s between checks of a growing table we have never harvested
MISSING_FOR = 60 * 60     # s: no table there (fewer than six bought): look again after this
MIN_AGE = 5 * 60          # a harvest sooner than this after the last one was another table
TOGETHER = 45             # s: bushes that ripen this close together count as one lot


class T:
    KEYS = ("harvests", "hi", "lo", "retry", "tries", "blind", "missing", "pose", "takes", "pick", "since", "real", "guess", "rest", "sure")

    def __init__(self):
        self.harvests = []    # the last ones
        self.hi = []          # ages at which it was ready: the grow time is at most that
        self.lo = 0.0         # age at which it was still growing (this round or an earlier one)
        self.retry = 0.0      # not before this time
        self.tries = 0        # checks in a row that found it growing
        self.blind = 0        # checks in a row that didn't see a table at all
        self.missing = 0.0    # no table there until then
        self.pose = None      # (x, y, facing) in the building: where its prompt last worked, if easy to walk to
        self.seen = 0.0       # its ready icon showed at this time, before we expected it
        self.takes = 0.0      # its grow time, read off the bar on its own screen (0: not read)
        self.read = 0         # that was read in this session (1), or couldn't be (-1, -2: tries)
        self.bar = None       # (time, part) of the last reading: two readings give the grow time by themselves
        self.pick = 0.0       # its grow time with the upgrades picked in the app (0: none picked)
        self.since = 0.0      # that was changed at this time: what was planted before says nothing about it
        self.real = 0.0       # what it really takes, when that's clearly not what was picked
        self.guess = False    # its last harvest wasn't seen, only worked out with the pick
        self.told = 0.0       # the player was told so in this session
        self.rest = []        # bushes older than the last harvest: when each lot of them was planted, oldest first
        self.sure = False     # we know how old all its bushes are
        self.undo = None      # what the last harvest changed in the grow times, in case it only took a part of the bushes

    @property
    def last(self):
        return self.harvests[-1] if self.harvests else None


class RoomTimes:
    """Same calls as schedule.Schedule, so the farm loop and the app use either."""
    room = True

    def __init__(self):
        self.tables = {i + 1: T() for i in range(len(basemap.TABLES))}
        self.probe = None     # the table that's checked early this session, until it has shown its grow time
        self.started = time.time()
        self.stood = None     # (table, position, facing, time) of the last harvest
        self.doubt = None     # (booked on, may have been this one, time, the first one's notes before): harvested between two ripe tables
        self.skip = set()     # tables with nothing planted on them (the second farm, as filled in): never looked at
        self.path = None      # where this timetable is saved

    # ------------------------------------------------------------ grow time
    def _own(self, t):
        """This table's grow time, or None. The bot may have come a while after it was ready, so it's most likely
        the possible time just below; unless the table was still growing then."""
        if t.takes:
            return t.takes
        hi = min(t.hi[-3:]) if t.hi else None
        if t.pick and (hi is None or hi > t.pick - 90):
            return t.pick
        if hi is None:
            return None
        return next((s for s in reversed(STEPS) if t.lo + 5 < s <= hi + 60), None) or hi

    @staticmethod
    def _after(lo):
        """It was still growing at age lo: when to look next. A moment later if one of the possible times has just
        passed (we may have come seconds too early), else at the next possible time."""
        if any(0 <= lo + 15 - s < 130 for s in STEPS):
            return lo + 50
        return next((s for s in STEPS if s > lo), lo + 4 * 60)

    def grow_time(self, table_id=None):
        """Expected grow time: the table's own, else like the other tables, else the next possible one."""
        t = self.tables.get(table_id) if table_id else None
        known = sorted(v for v in (self._own(x) for x in self.tables.values()) if v)
        lo = t.lo if t else 0.0
        est = (self._own(t) if t else None) or (known[len(known) // 2] if known else None)
        if est is None:  # nothing known yet: what one table showed goes for all of them
            lo = max([lo, *(x.lo for x in self.tables.values())])
            return min(self._after(lo) if lo else STEPS[0], LONGEST)
        return min(est if lo < est - 10 else self._after(lo), LONGEST)

    def plan(self, times, now=None):
        """The player's picks, {table: seconds} (0: nothing picked). A changed one replaces what was measured before."""
        for i, x in self.tables.items():
            pick = times.get(i) or 0.0
            if abs(pick - x.pick) < 1:
                continue
            x.since = (now or time.time()) if x.pick else 0.0  # the first pick says how it has been all along
            x.pick, x.real = pick, 0.0
            if pick:
                x.hi, x.lo, x.takes, x.read, x.bar = [], 0.0, 0.0, 0, None
                x.sure = x.sure and not x.rest
        if self.probe and self.tables[self.probe].pick:
            self.probe = None  # no early check needed: we've been told

    def news(self, table_id):
        """Once a session: a table that doesn't grow as fast as the upgrades picked for it."""
        x = self.tables.get(table_id)
        if not x or not x.real or abs(x.real - x.told) < 60:
            return None
        x.told = x.real
        return f"table {table_id} really takes {x.real / 60:.0f} min, not the {x.pick / 60:.0f} you picked"

    def timers(self, now):
        """For the app: each table's grow time and when it's ready (seconds, 0: now). Not for one that has been ready for
        long: the bot wasn't there, and the player may well have harvested it."""
        out = {}
        for i, x in self.tables.items():
            if x.last and not x.missing:
                takes = self.grow_time(i)
                if now - x.last - takes > 30 * 60:
                    continue
                out[i] = {"grow": round(takes), "in": 0 if x.seen else max(0, round(min([x.last, *x.rest]) + takes - now)), "real": round(x.real)}
        return out

    # ------------------------------------------------------------ planning
    def due_time(self, table_id):
        t = self.tables[table_id]
        if table_id in self.skip:
            return math.inf
        if t.seen:
            return t.seen
        if t.missing:
            return t.missing
        if t.last is None:
            return t.retry  # never harvested: look at it as soon as possible
        due = min([t.last, *t.rest]) + self.grow_time(table_id) + AFTER
        if table_id == self.probe:
            due = min(due, t.last + (self._after(t.lo) if t.lo else STEPS[0]) + AFTER)
        return max(due, t.retry)

    def due_tables(self, now, slack_s=30.0):
        return [i for d, i in sorted((self.due_time(i), i) for i in self.tables) if d <= now + min(slack_s, 10)]

    def seconds_until_next(self, now):
        return max(0.0, min(self.due_time(i) for i in self.tables) - now)

    def next_table(self):
        return min(self.tables, key=self.due_time)

    def resolve(self, table_id):
        return table_id if table_id in self.tables else None

    def _again(self, table_id, t):
        """Something on this table can be ready, even if it was harvested just now."""
        x = self.tables[table_id]
        return not x.last or t - x.last >= MIN_AGE or bool(x.rest and min(x.rest) + self.grow_time(table_id) <= t + 90)

    @staticmethod
    def lots(parts):
        """Bushes that were planted together, youngest first: (how far they have grown, how many). One bar is about 1% exact."""
        lots = []
        for p in sorted(parts):
            if lots and p - lots[-1][-1] <= 0.02:
                lots[-1].append(p)
            else:
                lots.append([p])
        return [(sum(v) / len(v), len(v)) for v in lots]

    def _lots(self, parts):
        return [p for p, _ in self.lots(parts)]

    def _planted(self, table_id, t, lots):
        """When the older lots were planted, going by their bars. If that's about when it was harvested, exactly then: a bar
        is only good for half a minute."""
        x, takes = self.tables[table_id], self.grow_time(table_id)
        out = []
        for p in lots:
            at = t - p * takes
            seen = min(x.harvests[:-1], key=lambda h: abs(h - at), default=None)
            out.append(seen if seen is not None and p < 1 and abs(seen - at) < 40 else at)
        return sorted(out)

    # ------------------------------------------------------------ what the bot saw
    def which(self, p, facing, t, hint=None):
        """The table of a harvest from building position p looking toward `facing`."""
        if self.stood and t - self.stood[3] < 60 and math.dist(p, self.stood[1]) < 0.6 \
                and abs((facing - self.stood[2] + 180) % 360 - 180) < 8:
            return self.stood[0]  # still in the same place: a few more of its bushes got ripe just after
        fits = [(m, i) for m, i in basemap.looked_at(p, facing) if i + 1 not in self.skip] or basemap.looked_at(p, facing)
        free = [(m, i + 1) for m, i in fits if self._again(i + 1, t)]
        if hint and any(i == hint and m < free[0][0] + 0.15 for m, i in free):
            return hint
        # Only a table that's ready can be harvested: of two about as near, the one that's due (2026-12-20 13:53: booked
        # on a table that had 3 minutes to go, while the one being harvested had just become ready)
        due = [(m, i) for m, i in free if m < free[0][0] + 0.7 and self.due_time(i) <= t + 90]
        if due and free and self.due_time(free[0][1]) > t + 90:
            return due[0][1]
        if not hint and len(due) > 1:  # right between two ripe tables, before going to either: the bars will tell (mixed_up)
            self.doubt = due[0][1], due[1][1], t, copy.deepcopy(self.tables[due[0][1]])
        return free[0][1] if free else fits[0][1] + 1

    def _in_doubt(self, table_id, t, part):
        _, maybe, at, _ = self.doubt or (None, None, 0.0, None)
        return maybe == table_id and t - at < 900 and part * STEPS[-1] < t - at + 90

    def mixed_up(self, table_id, t, part):
        """`table_id` was due, but its bar (seen from its own side) began when we booked a harvest on the table next to it: so
        it was this one that was harvested, and the other one is still ripe. Puts that right and says which one that is."""
        if not self._in_doubt(table_id, t, part):
            return None
        booked, _, at, before = self.doubt
        self.doubt = self.stood = None
        self.tables[booked] = before
        self.harvested(table_id, at)
        return booked

    def harvested(self, table_id, t, p=None, facing=None):
        x = self.tables[table_id]
        self.stood = None
        if p is not None:
            self.stood = (table_id, tuple(p), facing, t)
            bx, by = basemap.body(p, facing)
            near = min(abs(by - w) for w in basemap.WALKWAYS) < 0.9 and 13.5 < bx < 21.2
            x.pose = [round(bx, 2), round(by, 2), round(facing % 360, 1)] if near else None
        age = t - x.last if x.last else None
        before = self.grow_time(table_id)
        if x.rest and age < before - TOGETHER:  # only older ones can have been ripe: the others go on growing
            left = [r for r in x.rest if r + before > t + TOGETHER]
            if len(left) == len(x.rest):  # none of them, by our count
                left = x.rest[1:]
            x.rest = left + [x.last]
            x.guess = x.sure = False  # until the bars have been looked at
            self._booked(x, t)
            return
        if age is not None and age < 25:
            x.sure = False
            return  # the same harvest seen twice, or a few more bushes
        x.sure = x.sure and not x.rest
        x.rest, x.undo = [], None
        if age is not None and age < 0.9 * before:  # upgrades, or only a part of the bushes was ripe: the bars tell
            x.sure = False
            if age < 0.85 * STEPS[0]:  # nothing grows that fast
                x.guess = False
                self._booked(x, t)
                return
            x.undo = {i: (list(y.hi), y.lo, y.takes, y.real) for i, y in self.tables.items()}
        if x.pick and x.last and (x.guess or x.last < x.since):
            # Not seen planted, or that was before the upgrades changed: only the next round says how long it takes
            if x.last < x.since:
                x.hi, x.lo, x.takes = [], 0.0, 0.0
            x.read, x.guess, age = 0, False, None
        shown = age is not None and (x.lo > 0 or age < 0.97 * before)  # this harvest says something about its time
        if age is not None and MIN_AGE <= age <= LONGEST:
            if age < 0.9 * before and x.lo < age:
                # ready much sooner than it used to be: upgrades. The others most likely got them too.
                for y in self.tables.values():
                    if y is x or (y.read != 1 and not y.pick):
                        y.hi, y.lo, y.takes = [], 0.0, 0.0
            elif x.takes and age < x.takes - 20:
                x.takes = 0.0
            x.hi = (x.hi + [age])[-6:]
            if x.lo >= age:
                x.lo = 0.0
            if x.pick and len(x.hi) > 1 and max(x.hi[-2:]) < x.pick - 90:  # twice, so not one booked on the wrong table
                x.real = self._own(x)
        if table_id == self.probe and shown:
            self.probe = 0  # it has shown its time: done for this session
        elif self.probe is None and not x.pick:
            self.probe = table_id
        self._booked(x, t)

    @staticmethod
    def _booked(x, t):
        x.harvests = (x.harvests + [t])[-15:]
        x.retry, x.tries, x.blind, x.missing, x.seen = 0.0, 0, 0, 0.0, 0.0
        x.bar = None  # a reading from before this harvest says nothing about what grows now

    def planted_after_all(self, p, facing, signs, now=None):
        """A table that's empty on the Farm page with a ready sign over it (`signs`: where they are in the picture, px from
        the left): from now on it counts like the others. None if every sign may be another table's. (2026-12-24: the bushes
        were filled in at the wrong table, and the ripe one was left standing all night.) A table of the farm that's due any
        moment and hangs roughly there is the likelier one: close by, a small error in the position turns it by 15 degrees."""
        for x in signs:
            order = basemap.sign_over(p, facing, x)
            (off, i), (second, _) = order[:2]
            due = now is not None and any(o < 30 and k + 1 not in self.skip and self.due_time(k + 1) - now < 90 for o, k in order)
            if i + 1 in self.skip and off < 5 and second > off + 8 and not due:
                self.skip = self.skip - {i + 1}
                t = self.tables[i + 1]
                t.retry, t.tries, t.blind, t.missing = 0.0, 0, 0, 0.0
                return i + 1
        return None

    def saw_icon(self, p, facing, t):
        """A ready icon is in view while nothing is due: whose? If one of the tables ahead is due any moment it's that
        one's; otherwise the nearest of them gets a visit."""
        x, y = basemap.body(p, facing)
        ahead = []
        for i, (tx, ty) in enumerate(basemap.TABLES):
            off = abs((math.degrees(math.atan2(tx - x, ty - y)) - facing + 180) % 360 - 180)
            last = self.tables[i + 1].last
            if off < 50 and i + 1 not in self.skip and (self._again(i + 1, t) or not self.tables[i + 1].sure):
                soon = last is not None and self.due_time(i + 1) - t < 90
                ahead.append((math.hypot(tx - x, ty - y) + off / 25 - (100 if soon else 0), i + 1))
        if ahead:
            self.tables[min(ahead)[1]].seen = t
            return min(ahead)[1]
        return None

    # ------------------------------------------------------------ the bar on the table's own screen
    def unread(self, now):
        """Tables worth a look at their bar while there's time: not read in this session yet, and grown far enough for
        the bar to be exact."""
        out = []
        for i, x in self.tables.items():
            grown = max(9 * 60, 0.32 * x.pick)  # to check a pick it takes a bit more: a Fan is only 12%
            if not x.sure:  # its bushes may be of different ages: look soon
                grown = 60
            if x.last and (x.read in (0, -1) or (x.read > 0 and not x.sure)) and not x.missing \
                    and grown < now - x.last < LONGEST and self.due_time(i) - now > 25 and x.retry <= now:
                out.append(i)
        return out

    def not_read(self, table_id):
        x = self.tables[table_id]
        x.read = min(x.read, 0) - 1  # two tries

    def check_after(self, table_id, now):
        """Right after a harvest: are its bars worth a look? Yes if some of its bushes may be older than the others, or if
        there's time anyway: a few may get ripe seconds after the others."""
        x = self.tables.get(table_id)
        return bool(x and (x.rest or not x.sure or not self.due_tables(now)))

    def after_harvest(self, table_id, t, parts):
        """Its bars right after a harvest: those that aren't near the start weren't ripe yet, and go on growing."""
        x = self.tables[table_id]
        undo, x.undo = x.undo, None
        lots = self._lots(parts)
        if not x.last or lots[0] > (t - x.last) / STEPS[0] + 0.03:
            return False  # not what was harvested just now
        if len(lots) > 1 and undo:  # ready early because those were older, not because it grows faster
            for i, (hi, lo, takes, real) in undo.items():
                y = self.tables[i]
                y.hi, y.lo, y.takes, y.real = hi, lo, takes, real
        x.rest = self._planted(table_id, t, lots[1:])
        x.sure = True
        return True

    def grown(self, table_id, t, part, parts=None):
        """Its bars show how much of it has grown (part: the bush that's furthest behind; parts: all of them)."""
        self._grown(table_id, t, part)
        x, lots = self.tables[table_id], self._lots(parts or [part])
        x.rest, x.sure = [], True
        if len(lots) > 1 and x.last is None:  # we don't know yet how fast it grows
            x.retry = min(x.retry, t + max(20, (1 - lots[-1]) * BASE))
        elif len(lots) > 1:
            x.rest = self._planted(table_id, t, lots[1:])
            x.retry = min(x.retry, min(x.rest) + self.grow_time(table_id))
        if lots[-1] < 1:  # whatever we thought: it can't be ripe before the fastest one would be
            x.retry = max(x.retry, t + (1 - lots[-1]) * STEPS[0])

    def _grown(self, table_id, t, part):
        """That gives the time it takes, whatever upgrades it has."""
        x = self.tables[table_id]
        x.seen, x.retry, x.tries, x.blind, x.missing = 0.0, 0.0, 0, 0, 0.0
        if x.pick:
            self._grown_as_picked(x, t, part)
            return
        if x.last is None:  # never harvested by the bot: about when it's ready
            x.retry = t + max(20, (1 - part) * BASE)
            return
        age = t - x.last
        before, x.bar = x.bar, (t, part)
        if before and part - before[1] > 0.08 and t - before[0] > 120 and part < 1:
            takes = (t - before[0]) / (part - before[1])  # how fast it grows: whoever's harvest was booked on it
            if 20 * 60 < takes < LONGEST:
                x.takes, x.read, x.lo = takes, 1, 0.0
                planted = t - part * takes
                if abs(planted - x.last) > 60:
                    x.harvests = x.harvests[:-1] + [planted] if planted - x.last < MIN_AGE and x.last - planted < LONGEST else x.harvests + [planted]
                    x.harvests = sorted(x.harvests)[-15:]
                return
        if part >= 1:  # ripe: it has been ready for a while at most
            x.read, x.retry = 1, t
            x.takes = min(x.takes or age, age)
            return
        if part < 0.05 and MIN_AGE < age < LONGEST:  # it was harvested just now, only booked on another table
            known = sorted(v for v in (self._own(y) for y in self.tables.values()) if v)
            x.harvests = (x.harvests + [t - part * (known[len(known) // 2] if known else STEPS[0])])[-15:]
            x.read = 1
            return
        if part < 0.05 or age > LONGEST:
            x.read = -2
            x.retry = t + max(20, (1 - part) * BASE)
            return
        takes = max(age / min(part + 0.005, 1), age + 12)  # the bar is about 1% exact; not ready yet, so at least this
        # what the other tables' bars showed this session (not an older guess: that could be the very thing that's wrong)
        known = sorted(y.takes for k, y in self.tables.items() if k != table_id and y.read == 1 and y.takes)
        usual = known[len(known) // 2] if known else None
        if not STEPS[0] - 90 <= takes <= STEPS[-1] + 150 or (usual and abs(takes / usual - 1) > 0.12 and part > 0.1):
            # doesn't fit the last harvest we know of (someone harvested by hand, or it was booked on another table)
            if not usual:  # nothing to go by: read it again in a few minutes, the two readings tell
                x.read, x.retry = 0, t + 5 * 60
                return
            takes = usual
            x.harvests[-1] = t - part * takes
        x.takes = takes
        x.lo, x.read = 0.0, 1
        if table_id == self.probe:
            self.probe = 0

    @staticmethod
    def _grown_as_picked(x, t, part):
        """The bar of a table whose upgrades were picked in the app: one look tells when it's ready. If the bar doesn't fit,
        the pick is wrong or somebody harvested by hand. More looks a few minutes apart show how fast it really grows,
        and that tells which."""
        def near(a, b, part):  # the bar is about 1% exact
            return abs(a / b - 1) <= 0.01 + 0.01 / max(part, 0.02)

        def step(v):
            s = min(STEPS, key=lambda s: abs(s - v))
            return s if abs(v / s - 1) < 0.08 else v
        before, x.bar = x.bar, (t, part)
        if part >= 1:
            x.read = 1 if x.last and t - x.last > x.pick - 90 else 0
            if x.last is None:
                x.harvests, x.guess = [t - x.pick], True
            x.seen = t
            return
        if x.last is None or t - x.last > LONGEST:  # not seen growing before: the pick gives when it was planted
            x.harvests, x.guess = (x.harvests + [t - part * x.pick])[-15:], True
            x.retry = t + min(0.12, 1 - part) * x.pick  # then once more, to be sure of the pick
            return
        age = t - x.last
        one = age / min(part + 0.005, 1) if part > 0 else 1e9
        if near(one, x.pick, part) and not x.guess:
            if part < 0.25:  # too early to be sure
                x.bar = before or x.bar
                return
            x.takes, x.read, x.lo, x.real = x.pick, 1, 0.0, 0.0
            return
        if part < 0.05 and age > MIN_AGE:  # it was harvested just now, only booked on another table
            x.harvests, x.read = (x.harvests + [t - part * x.pick])[-15:], 1
            return
        more = part - before[1] if before else 0
        two = (t - before[0]) / more if more > 0.05 else 0  # how long it takes, going by how fast the bar moves
        if not two or (not x.guess and near(two, one, more) and near(two, x.pick, more) and more < 0.2 and part < 0.85):
            x.bar = before if more > 0 else x.bar  # can't tell yet
            x.read = 0
            x.retry = t + min(5 * 60, max(20, (1 - part) * min(one, x.pick)))
            return
        if near(two, one, more) and not x.guess:
            takes = step(one)
        else:  # harvested by hand, or never seen planted
            takes = x.pick if near(two, x.pick, more) else step(two)
            if not 20 * 60 < takes < LONGEST:
                takes = x.pick
            planted = t - part * takes
            x.harvests, x.guess = (x.harvests[:-1] if planted - x.last < MIN_AGE else x.harvests) + [planted], True
        x.takes, x.read, x.lo = takes, 1, 0.0
        x.real = takes if abs(takes / x.pick - 1) > 0.03 and x.last >= x.since else 0.0

    def neighbours_bar(self, table_id, t, part):
        """The table whose bar this most likely is, when it doesn't fit `table_id`: one that was harvested just when
        this one would have been planted, while `table_id` itself was last harvested at another time. Else None.
        (2026-12-21: table 4, harvested 16 s before, was read as table 2, and ripe table 2 was left for an hour.)
        Two harvested in the same round don't count: then it only means this one grows as fast as the other."""
        if self._in_doubt(table_id, t, part):
            return self.doubt[0]
        def off(i):
            last = self.tables[i].last
            return abs(last - (t - part * self.grow_time(i))) if last else 1e9
        near = min((i for i in self.tables if i != table_id), key=off)
        last = self.tables[table_id].last
        return near if last and off(near) < 60 and off(table_id) > 180 and abs(self.tables[near].last - last) > 240 else None

    def mark_not_ready(self, table_id, t):
        x = self.tables[table_id]
        x.seen = 0.0
        x.blind, x.missing = 0, 0.0
        x.tries += 1
        if x.last is None:
            x.retry = t + UNKNOWN_EVERY
            return
        if x.rest:  # that lot isn't ripe yet: again a bit later, and after three times forget about it
            x.sure = False
            x.retry = t + 60 * x.tries
            if x.tries >= 3:
                x.rest, x.retry, x.tries = x.rest[1:], 0.0, 0
            return
        age = t - x.last
        if age <= LONGEST:
            x.lo = max(x.lo, age)
            if x.takes and x.takes < age + 30:
                x.takes = age + 30
            if x.real and x.real < age - 90:
                x.real = 0.0  # it was that fast only once
            x.hi = [h for h in x.hi if h > age - 90]  # it takes longer now (a new wipe, without the upgrades)
            x.retry = 0.0  # grow_time() knows when to look next
        else:
            x.retry = t + 4 * 60

    def postpone(self, table_id, t, arrived=False):
        """Couldn't see the table. Three times from the right spots: there is none (yet)."""
        x = self.tables[table_id]
        x.seen = 0.0
        x.blind += 1 if arrived else 0
        x.tries += 1
        if x.blind >= 3 and (x.last is None or t - x.last > 1.5 * self.grow_time(table_id)):
            x.missing = t + MISSING_FOR
        x.retry = t + min(240, 45 * 1.5 ** min(x.tries, 5))

    # ------------------------------------------------------------ saved between sessions
    def save(self, path):
        d = {"version": 2, "tables": {str(i): {k: getattr(t, k) for k in T.KEYS} for i, t in self.tables.items()}}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        for i in range(20):  # Windows: fails while the app is reading the file
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.05 * (i + 1))

    @classmethod
    def load(cls, path, to_building=None):
        """to_building(map position, heading) -> (building position, facing): needed to take over the spots an older
        version saved. Anything unreadable gives an empty timetable: every table is checked once."""
        s = cls()
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if d.get("version") == 2:
                for i, v in d["tables"].items():
                    for k in T.KEYS:
                        setattr(s.tables[int(i)], k, v.get(k, getattr(s.tables[int(i)], k)))
            elif to_building:
                for v in d.get("tables", []):
                    if not v.get("positions") or not v.get("headings"):
                        continue
                    p, h = to_building(v["positions"][-1], v["headings"][-1])
                    miss, i = basemap.looked_at(p, h)[0]
                    if miss < 1.5:
                        s.tables[i + 1].harvests += v.get("harvests", [])
                for t in s.tables.values():
                    t.harvests = sorted(set(t.harvests))[-15:]
                    t.hi = [b - a for a, b in zip(t.harvests, t.harvests[1:]) if 25 * 60 <= b - a <= LONGEST][-3:]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            return cls()
        for t in s.tables.values():
            t.hi = [h for h in t.hi if h >= 0.85 * STEPS[0]]  # (older versions took one bush after another for fast growth)
        for t in s.tables.values():  # a new session: look again at once
            t.retry, t.tries, t.blind, t.missing = 0.0, 0, 0, 0.0
            t.lo = 0.0  # upgrades may have been bought since: it may be ready sooner than it ever was
        growing = [(t.last, i) for i, t in s.tables.items() if t.last and time.time() < s.due_time(i)]
        if len(growing) == len(s.tables):  # started while everything grows: the one harvested first is checked early
            s.probe = min(growing)[1]
        return s


def saved_by_room(path):
    """The saved timetable if it's one of these, else None."""
    try:
        with open(path, encoding="utf-8") as f:
            if json.load(f).get("version") != 2:
                return None
    except (OSError, ValueError, AttributeError):
        return None
    return RoomTimes.load(path)
