"""A whole night in a pretend grow room: six tables that ripen at their own time, tables and walls in the way, a
Harvest prompt that only shows close by (and not every time), a nightstand you have to look down at. The real farm
loop (farm.main) runs in it, on a clock that only moves when the bot does something."""
import argparse
import asyncio
import contextlib
import copy
import io
import math
import os
import sys
import tempfile
import time as real_time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import basemap  # noqa: E402
import farm  # noqa: E402
import hotkey  # noqa: E402
import learned  # noqa: E402
import farmsetup  # noqa: E402
import roomtimes  # noqa: E402
from tests.test_house_trip import WALLS, World  # noqa: E402

MIN = 60.0
ARGS = dict(goto=None, pick="nearest", max_harvests=500, harvest_wait=12, idle_wait=600, bag_every=10, min_free=3,
            deposit_only=False, bank_now=False, check_bag=False, door_test=False, storage_now=False, check_house=False, skip_safes=0,
            fast_harvest=True, tour_every=600, no_idle_bank=False, no_patrol=False, patrol=False, no_direct_capture=True,
            grow_room_only=True, key_interact="e", key_inventory="tab", key_forward="w", key_back="s", key_left="a",
            key_right="d", key_transfer="ctrl", key_run="shift")


SAFE_AT = tuple(s["name"] for s in basemap.HOUSE if "safe" in s)


class Night(World):
    """World plus tables, a storage and a clock."""

    def __init__(self, facing, at, grow=60.3 * MIN, tables=(1, 2, 3, 4, 5, 6), storage="large_nightstand", hours=8.0, seed=1,
                 ready_in=None, reliable=0.75, day=0, house=(), room_for=10_000, mixed=0.0, props=False, sparks=0.0):
        super().__init__(facing, at, safes=house, seed=seed, noise=0.2, low=house)
        self.safes = {k: 40 for k in house}
        self.t = self.t0 = 1_800_000_000.0 + day * 86400
        self.until = self.t + hours * 3600
        self.grow = grow if callable(grow) else lambda i, t: grow
        self.tables, self.storage, self.reliable = tables, storage, reliable
        soon = min(50 * MIN, self.grow(1, self.t))
        first = {i: self.t + (self.rng.uniform(0, soon) if ready_in is None else ready_in) for i in tables}
        # mixed: the chance that a bush was planted at another time than the table's others
        self.pots = {i: [self.t + self.rng.uniform(0, soon) if mixed and self.rng.random() < mixed else first[i] for _ in range(6)] for i in tables}
        self.bushes = []  # (when, how many, how long they had been ripe)
        self.harvests, self.bagged, self.stored, self.tilted, self.walked = [], 0, 0, 0, 0.0
        self.free_storage = room_for
        self.emptied_at = None  # hours after which the player empties the storage
        self.shut = 0           # how many times the storage doesn't open
        self.trips = []
        self.waits = []
        self.spot, self.luck = None, False
        self.stirred, self.stood = self.t, 0.0  # the last step, and the longest time without one
        self.bars = True  # the bar on a table's own screen can be read
        self.sparks = sparks  # how often a green spark over a clock makes one picture look like there's a ready sign
        # a switch box or a fan sticks out into the walkway at the table ends, and there's no sliding along it
        self.props = [b for x0, y0, x1, y1 in basemap.ROWS for b in ((x0 - 0.1, y0 - 0.3, x0 + 0.4, y0), (x1 - 0.3, y0 - 0.3, x1 + 0.4, y1),
                                                                     (17.55, y0 - 0.85, 18.2, y0))] if props else []

    def stir(self):
        self.stood, self.stirred = max(self.stood, self.t - self.stirred), self.t

    def move(self, dist, way):
        a = math.radians(self.h - self.d + way)
        for _ in range(int(dist / 0.05)):
            ahead = self.pos[0] + 0.35 * math.sin(a), self.pos[1] + 0.35 * math.cos(a)
            x, y = self.pos
            if not any(basemap._through(self.pos, ahead, b) for b in self.props if not (b[0] < x < b[2] and b[1] < y < b[3])):
                super().move(0.0501, way)

    @property
    def ready_at(self):
        return {i: min(v) for i, v in self.pots.items()}

    def moved_by(self, secs):
        """px for a key held this long. In the grow room as measured on 2026-12-21 (190 taps, 300 steps): next to nothing
        under 0.15 s, 1.2 px for 0.25 s, 2.0 px for 0.45 s. Elsewhere as on the trips of 2026-12-18 and 19."""
        if not basemap.in_room(self.pos):
            return 0.5 + 2.45 * secs
        return 0.05 if secs < 0.15 else 0.05 + 11.2 * (secs - 0.15) if secs < 0.25 else 1.17 + 4.0 * (secs - 0.25)

    def reach(self):
        """(table under the crosshair, is it ready), if one is close enough for its prompt."""
        for d, i in basemap.nearest(self.pos):  # the game takes the closest one, whichever way the player looks
            if d < 1.2 and i + 1 in self.tables:
                x, y = basemap.TABLES[i]
                off = abs((math.degrees(math.atan2(x - self.pos[0], y - self.pos[1])) - (self.h - self.d) + 180) % 360 - 180)
                if d > basemap.CLOSE + 0.05 and (d, off) != self.spot:  # from further away it only shows now and then
                    self.spot, self.luck = (d, off), self.rng.random() < 0.25
                return (i + 1, self.t >= self.ready_at[i + 1]) if d <= basemap.CLOSE + 0.05 or self.luck else None
        return None

    def icons(self):
        """Where the ready signs hang in the picture (px from the left)."""
        out = [700] * int(self.sparks > 0 and self.rng.random() < self.sparks)
        a = math.radians(self.h - self.d)
        back, right = basemap.BEHIND + basemap.CAMERA[0], basemap.CAMERA[1]
        cam = self.pos[0] - back * math.sin(a) + right * math.cos(a), self.pos[1] - back * math.cos(a) - right * math.sin(a)
        for i in self.tables:
            x, y = basemap.TABLES[i - 1]
            way = (math.degrees(math.atan2(x - cam[0], y - cam[1])) - (self.h - self.d) + 180) % 360 - 180
            if self.t >= self.ready_at[i] and abs(way) < 40 and math.dist(self.pos, (x, y)) < 4 and self.rng.random() < 0.35:
                out.append(int(715 + 715 * math.tan(math.radians(way)) / basemap.HALF_VIEW))
        return out

    def prompt(self):
        if self.screen or not self.storage:
            return None, None
        x, y = basemap.STORAGE
        d = math.dist(self.pos, (x, y))
        off = abs((math.degrees(math.atan2(x - self.pos[0], y - self.pos[1])) - (self.h - self.d) + 180) % 360 - 180)
        lo, hi = {"large_nightstand": (100, 500), "medium_nightstand": (300, 650), "small_nightstand": (480, 750)}.get(self.storage, (-150, 150))
        if d < 1.4 and off < 25 and lo <= self.tilted <= hi:  # (how low the smaller ones are is a guess: never seen yet)
            return self.storage, "open"
        return super().prompt()  # the house's doors and nightstands

    def press(self):
        was = len(self.log)
        super().press()
        for x in self.log[was:]:
            self.trips.append((self.t, x, self.bagged, self.free_storage))


class NightBot(farm.Bot):
    w = None
    PROMPT_SETTLE = 0

    async def see(self, tag=""):
        w = self.w
        w.t += 0.12
        if w.t >= w.until:
            raise SystemExit("morning")
        self.n += 1
        _, _, self.last_heading, self.last_pos = self.reading()
        self.pos_frame = self.n
        r = w.reach() if w.screen is None and w.rng.random() < w.reliable else None
        box = [(0.95, 700, 400, 20, 20)]
        return "img", {"ready": [(0.95, x - 10, 400, 20, 20) for x in w.icons()], "growing": [], "harvest_menu": box if r and r[1] else [],
                       "table_menu": box if r and not r[1] else []}

    def reading(self):
        w, a = self.w, math.radians(self.w.h - self.w.d)
        p = (w.pos[0] - basemap.BEHIND * math.sin(a) + w.rng.uniform(-.25, .25), w.pos[1] - basemap.BEHIND * math.cos(a) + w.rng.uniform(-.25, .25))
        return "img", {}, w.h + w.rng.uniform(-2, 2), learned.to_map(p, w.d)

    async def read_position(self, tag="_nav"):
        self.w.t += 0.12
        return self.reading()

    async def turn(self, counts):
        self.w.h = (self.w.h + counts / farm.COUNTS_PER_DEG * self.w.rng.uniform(.97, 1.03) + 180) % 360 - 180
        self.w.t += 0.06

    look = turn

    async def face_heading(self, deg, tries=8):
        self.w.h = deg
        return True

    async def tilt(self, dy, duration=0.0):
        self.w.tilted += dy

    async def level_camera(self):
        self.w.tilted = 0

    async def calibrate_sensitivity(self):
        pass

    async def check_base(self):
        return "ok"

    async def call(self, name, **a):
        w = self.w
        if name == "select_window":
            return None, "Selected hwnd 12: 'ROB RUN' (ROB RUN.exe)"
        if name == "hold_key":
            w.stir()
            self.stepped = w.t
            was = w.pos
            w.move(w.moved_by(a["seconds"]) * w.rng.uniform(.85, 1.1), {"w": 0, "s": 180, "a": -90, "d": 90}[a["keys"]])
            w.walked += math.dist(was, w.pos)
            w.t += a["seconds"] + 0.1
        elif name == "press_key" and a["keys"] == "interact":
            w.press()
        return None, ""

    async def walk(self, secs=farm.WALK_STEP, stuck_check=False):
        await self.call("hold_key", keys="w", seconds=secs)

    async def _goto_safe(self, max_steps):
        self.w.t += 60
        return False  # searching by sight: not simulated either

    async def press_e(self):
        w = self.w
        if w.prompt()[0]:
            w.screen = "storage"
            return
        r = w.reach()
        self.ok = bool(r and r[1])
        if self.ok:
            i = r[0]
            w.harvests.append((w.t, i))
            w.waits.append(w.t - w.ready_at[i])
            ripe = [k for k, v in enumerate(w.pots[i]) if v <= w.t]
            w.bushes += [(w.t, w.t - w.pots[i][k]) for k in ripe]
            for k in ripe:
                w.pots[i][k] = w.t + w.grow(i, w.t)
            w.bagged += (len(ripe) + 2) // 3

    async def read_growth(self, i):
        w = self.w
        for _ in range(2):
            await self.see("_grow")
            if self.menu_table() != i:
                return None
        r = w.reach()
        w.t += 1.5
        if r is None or r[1] or not w.bars:
            return None
        assert r[0] == i, f"read table {r[0]} as table {i}"
        self.read = getattr(self, "read", 0) + 1
        return [min(1.0, max(0.0, int((1 - (v - w.t) / w.grow(r[0], w.t)) * 180) / 180)) for v in w.pots[r[0]]]

    async def harvest_started(self, t0, window=3.0):
        return self.ok

    async def wait_harvest(self, cap, min_wait=5.0, early_exit=False, t0=None):
        self.w.t += 7
        return 7

    async def check_bag(self):
        self.w.t += 1
        return {"free": 42 - self.w.bagged, "usable": 42, "weed": [(1, 1)] * self.w.bagged}

    async def goto_safe(self, *a, **kw):
        if self.w.shut:
            self.w.shut -= 1
            if not self.no_rush:
                raise SystemExit("Couldn't open your nightstand")
            return False
        return await super().goto_safe(*a, **kw)

    async def deposit(self):
        w = self.w
        if w.emptied_at is not None and w.t > w.t0 + 3600 * w.emptied_at:
            w.free_storage, w.emptied_at = 10_000, None
        k, w.screen, w.t = w.screen, None, w.t + 5
        if k in w.safes:
            n = min(w.bagged, w.safes[k])
            w.safes[k] -= n
        else:
            n = min(w.bagged, w.free_storage)
            w.free_storage -= n
        w.bagged, w.stored = w.bagged - n, w.stored + n
        self.bag_after = {"weed": [(1, 1)] * w.bagged, "free": 42 - w.bagged}
        self.safe_full = bool(w.bagged)
        return n

    async def goto(self, kind, max_steps=40, pick="nearest"):
        self.w.t += 4
        return False  # walking up to an icon by sight: not simulated, so nothing here depends on it


class Null:
    def __init__(self, v=None):
        self.v = v

    async def __aenter__(self):
        return self.v

    async def __aexit__(self, *a):
        return False


class TestNight(unittest.TestCase):
    def night(self, w, saved=None, keep=None, picks=None, later=None, **args):
        """picks: the upgrades picked in the app for every table; later: (hours, picks) changed there on the way."""
        NightBot.w = w
        tmp = tempfile.mkdtemp()
        patch = mock.patch.object(farmsetup, "PATH", os.path.join(tmp, "farm_setup.json"))
        patch.start()
        self.addCleanup(patch.stop)

        def pick(ups):
            farmsetup.save({"tables": {str(i): {"pots": ["uncommon"] * 6, **{u: True for u in ups}} for i in range(1, 7)}})
        if picks is not None:
            pick(picks)
        later = [later] if later else []
        path = os.path.join(tmp, "schedule.json")
        if saved:
            with open(path, "w") as f:
                f.write(saved)
        back = copy.deepcopy(learned._D)
        learned._D.clear()
        learned._D.update({"base_dir": w.d % 360, "reader": 2, "angle_samples": [w.d % 180] * 20,
                           "walk_samples": [[t / 10, 0.59 + 0.245 * t] for t in range(1, 15)] * 2, **(keep or {})})
        clock = mock.Mock(time=lambda: w.t, perf_counter=lambda: w.t, strftime=real_time.strftime, localtime=real_time.localtime)
        patch = mock.patch.object(roomtimes, "time", clock)  # what "now" is when the saved times are read
        patch.start()
        self.addCleanup(patch.stop)
        real_sleep = asyncio.sleep

        async def sleep(s=0):
            w.t += s
            if later and w.t - w.t0 > later[0][0] * 3600:
                pick(later.pop()[1])
            await real_sleep(0)
        out = io.StringIO()

        class Session:
            async def initialize(self):
                pass
        try:
            with mock.patch.multiple(farm, Bot=NightBot, HERE=tmp, SCHED_PATH=path, clean_runs=mock.Mock(), time=clock,
                                     keep_game_focused=mock.Mock(), ClientSession=lambda a, b: Null(Session()),
                                     streamable_http_client=lambda *a, **k: Null((None, None))), \
                    mock.patch.object(farm.httpx2, "AsyncClient", lambda **k: Null()), mock.patch.object(farm.hotkey, "start"), \
                    mock.patch.object(farm.asyncio, "sleep", sleep), mock.patch.object(learned, "_save", lambda: None), \
                    mock.patch.object(farm.inventory, "safe_open", lambda img: w.screen is not None), \
                    mock.patch.object(farm.inventory, "safe_prompt", lambda img: w.prompt()[0] is not None), \
                    mock.patch.object(farm.prompt, "read", lambda img: w.prompt()), \
                    mock.patch.object(farm.inventory, "safe_kind", lambda img: w.storage or "large_nightstand"), \
                    mock.patch.object(farm.prompt, "cabinet_right_of_aim", lambda img: False), contextlib.redirect_stdout(out):
                try:
                    asyncio.run(farm.main(argparse.Namespace(**{**ARGS, **args})))
                    self.why = "finished"
                except BaseException as e:  # SystemExit comes out of the fake session
                    self.why = str(e)
            self.left = copy.deepcopy(learned._D)
            with open(path if os.path.exists(path) else os.devnull) as f:
                self.saved = f.read()
        finally:
            learned._D.clear()
            learned._D.update(back)
            self.said = out.getvalue()
        self.assertLess(w.stood, 29 * 60, "the game puts a player who stands still for 30 minutes out of the server")
        return w

    def rate(self, w, grow, tables=6, skip=1.2):
        """Harvests after the first round, as a share of what the tables could give."""
        t = [h for h, _ in w.harvests if h - w.t0 > skip * 3600]
        return len(t) / ((w.until - w.t0 - skip * 3600) / grow * tables)

    def test_a_new_player_without_upgrades(self):
        for seed, d in enumerate((0, 100, 250)):
            w = self.night(Night(d, (17.6, 15.4), seed=seed))
            self.assertEqual(self.why, "morning", self.said[-3000:])
            self.assertEqual({i for _, i in w.harvests}, set(range(1, 7)))
            self.assertGreater(self.rate(w, 60.3 * MIN), 0.9, (seed, len(w.harvests)))
            self.assertGreaterEqual(w.stored + w.bagged, 2 * len(w.harvests))
            self.assertGreater(w.stored, 0)  # found the nightstand by itself
            self.assertIsNotNone(self.left.get("nightstand_pose"))

    def mixed(self, seed, mixed, grow, picks):
        w = self.night(Night(90 * seed, (17.6, 15.4), grow=grow * MIN, seed=seed, mixed=mixed, hours=6), picks=picks)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        late = [d for t, d in w.bushes if t - w.t0 > 1.2 * 3600]
        could = (w.until - w.t0 - 1.2 * 3600) / (grow * MIN) * 36
        self.assertGreater(len(late) / could, 0.92, self.said[-3000:])
        self.assertLess(sum(late) / len(late), 20)  # s a ripe bush had to wait
        self.assertNotIn("really takes", self.said)

    def test_one_bush_older_than_the_others(self):
        """2026-12-22: one bush at 37% and five at 97% on one table. Only the slowest was looked at."""
        self.mixed(0, 0.3, 53, ("fan",))  # (two lots on table 1 here, 8 s apart)

    def test_every_bush_planted_at_another_time(self):
        self.mixed(4, 1, 53, ("fan",))

    def test_older_bushes_without_picks(self):
        self.mixed(7, 0.3, 60.3, None)

    def test_older_bushes_with_all_upgrades(self):
        self.mixed(9, 0.2, 30.2, farmsetup.UPGRADES)

    def test_sparks_are_no_ready_sign(self):
        """2026-12-22 08:43: a green spark over a clock, and the bot walked to table 4 for nothing."""
        w = self.night(Night(56, (14, 18.4), grow=53 * MIN, seed=4, sparks=0.03, hours=5), picks=("fan",))
        self.assertGreater(self.rate(w, 53 * MIN, skip=1), 0.9, self.said[-3000:])
        self.assertLess(self.said.count("looks ready early") + self.said.count("shows its ready sign"), 6)

    def test_all_upgrades(self):
        w = self.night(Night(56, (14, 18.4), grow=30.2 * MIN, storage="large_safe", seed=4))
        self.assertGreater(self.rate(w, 30.2 * MIN), 0.9, self.said[-3000:])
        self.assertGreater(w.stored, 0)

    def test_upgrades_picked_in_the_app(self):
        w = self.night(Night(56, (14, 18.4), grow=30.2 * MIN, seed=4), picks=farmsetup.UPGRADES)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertGreater(self.rate(w, 30.2 * MIN, skip=0.55), 0.92, self.said[-3000:])
        self.assertNotIn("really takes", self.said)

    def test_a_forgotten_upgrade_is_told(self):
        w = self.night(Night(100, (17.6, 15.4), grow=44.7 * MIN, seed=11), picks=())
        self.assertGreater(self.rate(w, 44.7 * MIN), 0.9, self.said[-3000:])
        for i in range(1, 7):
            self.assertRegex(self.said, rf"table {i} really takes 4[456] min, not the 60 you picked")

    def test_upgrades_changed_in_the_app_while_it_farms(self):
        w = self.night(Night(250, (17.6, 15.4), grow=lambda i, t: (60.3 if t < 1_800_000_000 + 3 * 3600 else 30.2) * MIN, seed=12),
                       picks=(), later=(3, farmsetup.UPGRADES))
        self.assertIn("the tables were changed in the app", self.said)
        self.assertGreater(self.rate(w, 30.2 * MIN, skip=4.2), 0.9, self.said[-3000:])
        self.assertNotIn("really takes", self.said)

    def test_tables_with_different_upgrades(self):
        grow = {1: 60.3, 2: 44.6, 3: 30.2, 4: 53.1, 5: 60.3, 6: 37.4}
        w = self.night(Night(200, (19, 12.4), grow=lambda i, t: grow[i] * MIN, seed=5, hours=10))
        could = sum((10 - 1.2) * 60 / g for g in grow.values())
        got = len([1 for h, _ in w.harvests if h - w.t0 > 1.2 * 3600])
        self.assertGreater(got / could, 0.85, (got, could))

    def test_upgrades_bought_between_two_nights(self):
        self.night(Night(10, (17.6, 15.4), seed=6, hours=5))
        w = self.night(Night(10, (17.6, 15.4), grow=30.2 * MIN, seed=7, hours=5, ready_in=0, day=1), saved=self.saved)
        self.assertGreater(self.rate(w, 30.2 * MIN, skip=1.1), 0.9, self.said[-2500:])

    def test_starts_between_two_ripe_tables(self):
        """The first harvest is made from where the player stands: of table 3, but it may read like table 4. The bar shows it."""
        fixed = 0
        for seed in (7, 17, 23, 36):
            w = self.night(Night(10, (17.6, 15.4), grow=30.2 * MIN, seed=seed, hours=1.2, ready_in=0))
            fixed += self.said.count("was the one harvested just before, not table")
            self.assertEqual(sorted(i for t, i in w.harvests if t < w.t0 + 5 * MIN), [1, 2, 3, 4, 5, 6], self.said[-2500:])
            self.assertLess(max(w.waits), 4 * MIN, self.said[-2500:])
        self.assertGreater(fixed, 2)

    def test_stands_still_between_rounds(self):
        w = self.night(Night(56, (17.6, 15.4), seed=8, ready_in=0))
        rounds = len(w.harvests) / 6
        self.assertLess(w.walked / rounds, 110)  # px per round, the storage and back included
        self.assertNotIn("visiting every table", self.said)
        looks = self.said.count("going there") / len(w.harvests)
        self.assertLess(looks, 2.2, "looks at a table per harvest")

    def test_only_two_tables(self):
        w = self.night(Night(300, (17.6, 15.4), tables=(3, 4), seed=9))
        self.assertEqual({i for _, i in w.harvests}, {3, 4})
        self.assertGreater(self.rate(w, 60.3 * MIN, tables=2), 0.85)
        self.assertIn("no table there", self.said)

    def to_the_house(self, seed):
        """The player's rule (2026-12-20, said twice). 42 slots in the bag, 2 stacks a harvest."""
        w = self.night(Night(70 * seed, (17.6, 15.4), grow=30.2 * MIN, seed=seed, hours=14, house=SAFE_AT, room_for=60), grow_room_only=False)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        left = [x for x in w.trips if x[1] == "open grow room door"][::2]  # out and back
        self.assertGreaterEqual(len(left), 4)
        for t, _, bag, free in left:
            self.assertEqual(free, 0, "the grow room's nightstand still had room")
            self.assertGreaterEqual(bag, 40, "the bag wasn't full")
        self.assertEqual(w.left_open, [], "walked away from an open door")
        self.assertFalse(any(w.open.values()))
        self.assertGreater(self.rate(w, 30.2 * MIN), 0.88, self.said[-2000:])
        self.assertGreater(sum(40 - v for v in w.safes.values()), 150)

    def test_to_the_house_only_when_both_are_full_0(self):
        self.to_the_house(0)

    def test_to_the_house_only_when_both_are_full_1(self):
        self.to_the_house(1)

    def test_to_the_house_only_when_both_are_full_2(self):
        self.to_the_house(2)

    def test_to_the_house_only_when_both_are_full_3(self):
        self.to_the_house(3)

    def test_storage_full_farms_on_until_the_bag_is_full_too(self):
        w = self.night(Night(20, (17.6, 15.4), grow=30.2 * MIN, seed=4, hours=14, room_for=30))
        self.assertIn("storage and your bag are full", self.why)
        self.assertEqual((w.stored, w.free_storage), (30, 0))
        self.assertGreaterEqual(w.bagged, 40)
        self.assertEqual(w.trips, [])

    def test_storage_emptied_while_the_bot_farms_on(self):
        w = Night(20, (17.6, 15.4), grow=30.2 * MIN, seed=5, hours=8, room_for=30)
        w.emptied_at = 2.5
        self.night(w)
        self.assertEqual(self.why, "morning", self.said[-2000:])
        self.assertGreater(w.stored, 60)

    def test_nightstand_does_not_open_twice(self):
        """A full bag and no luck at the nightstand: it tries again instead of ending the night."""
        w = Night(20, (17.6, 15.4), grow=30.2 * MIN, seed=6, hours=6)
        w.shut = 2
        self.night(w, no_idle_bank=True)
        self.assertEqual((self.why, w.shut), ("morning", 0), self.said[-2000:])
        self.assertIn("trying again in a moment", self.said)
        self.assertGreater(w.stored, 40)

    def test_house_full_too(self):
        w = self.night(Night(20, (17.6, 15.4), grow=30.2 * MIN, seed=3, hours=14, house=("living room 1", "garage 1"), room_for=30), grow_room_only=False)
        self.assertIn("safe", self.why)  # stops and says why
        self.assertNotEqual(self.why, "morning")
        self.assertEqual(sum(w.safes.values()), 0)
        self.assertFalse(any(w.open.values()))

    def test_any_storage_in_the_grow_room(self):
        for seed, kind in enumerate(("small_safe", "medium_safe", "small_nightstand", "medium_nightstand")):
            w = self.night(Night(90 * seed + 10, (17.6, 15.4), storage=kind, seed=seed, hours=4))
            self.assertEqual(self.why, "morning", (kind, self.said[-2000:]))
            self.assertGreater(w.stored, 0, kind)
            self.assertIn("found the " + kind.replace("_", " "), self.said)
            self.assertEqual(self.left.get("nightstand_pose") is not None, kind.endswith("nightstand"))
            self.assertGreater(self.rate(w, 60.3 * MIN), 0.8, kind)

    def test_no_storage_yet_farms_on_until_the_bag_is_full(self):
        w = self.night(Night(56, (17.6, 15.4), storage=None, seed=10, hours=3))
        self.assertGreaterEqual(len(w.harvests), 10)
        self.assertEqual(w.stored, 0)


if __name__ == "__main__":
    unittest.main()
