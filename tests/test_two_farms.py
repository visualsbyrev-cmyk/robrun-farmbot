"""Nights with two grow farms: the second is the same room turned half round, across the yard. The real farm loop runs in
the pretend base of test_farm_night; walking over the middle of the yard turns the pretend world round as well."""
import asyncio
import copy
import math
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402
import basemap  # noqa: E402
import farm  # noqa: E402
import farmsetup  # noqa: E402
import hotkey  # noqa: E402
import learned  # noqa: E402
from tests import test_farm_night as fn  # noqa: E402
from tests.test_house_trip import DOORS, SAFE_AT, mid  # noqa: E402

MIN = 60.0
DOOR = "grow room door"
PER_FARM = ("pots", "tables", "storage", "free_storage", "open", "stored")


class TwoFarms(fn.Night):
    """`pos` and `d` are always those of the farm we're nearer to, so everything about the room holds in both."""

    def __init__(self, facing, at, tables2=(2, 4, 6), room2=10_000, start=1, **kw):
        self.no, self.other, self.crossed, self.jammed = 1, None, [], set()
        super().__init__(facing, at, **kw)
        first = {k: getattr(self, k) for k in PER_FARM}
        soon = 0 if kw.get("ready_in") == 0 else self.grow(1, self.t)
        self.other = {**first, "tables": tables2, "free_storage": room2, "open": {DOOR: False}, "stored": 0,
                      "pots": {i: [self.t + self.rng.uniform(0, soon)] * 6 for i in tables2}}
        self.base = facing
        if start == 2:
            self.swap()

    def swap(self):
        if any(self.open.values()):
            self.left_open.append(self.no)
        now = {k: getattr(self, k) for k in PER_FARM}
        for k, v in self.other.items():
            setattr(self, k, v)
        self.other, self.no, self.d = now, 3 - self.no, (self.d + 180) % 360

    def move(self, dist, way):
        for _ in range(max(1, int(dist / 0.5))):
            super().move(dist / max(1, int(dist / 0.5)), way)
            if self.other and self.pos[1] < learned.TURN[1] / 2 and 15 < self.pos[0] < 32:
                self.pos = learned.TURN[0] - self.pos[0], learned.TURN[1] - self.pos[1]
                self.swap()
                self.crossed.append(self.t)

    def press(self):
        if self.no in self.jammed and self.target() == DOOR:
            return
        super().press()

    def on_map(self, p):
        """A building position (of the farm we're nearer to) on the map."""
        return learned._turned(p if self.no == 1 else (p[0] - learned.TURN[0], p[1] - learned.TURN[1]), -self.d)


class TwoBot(fn.NightBot):
    def reading(self):
        w, a = self.w, math.radians(self.w.h - self.w.d)
        p = (w.pos[0] - fn.basemap.BEHIND * math.sin(a) + w.rng.uniform(-.25, .25), w.pos[1] - fn.basemap.BEHIND * math.cos(a) + w.rng.uniform(-.25, .25))
        return "img", {}, w.h + w.rng.uniform(-2, 2), w.on_map(p)


class TestSecondFarmsMap(unittest.TestCase):
    """Places on the recorded walk of 2026-12-23 (building coordinates of the base, where the player really stood),
    read again with the minimap's stretch taken out."""

    def setUp(self):
        back = dict(learned._D)
        self.addCleanup(lambda: (learned.use_farm(1), learned._D.clear(), learned._D.update(back)))
        learned._D.clear()
        learned._D["base_dir"] = 94.74

    def test_the_same_places_turned_round(self):
        for (x, y), want in {(34.44, -15.91): (12.5, 17.05), (23.05, -5.64): (23.9, 6.8), (23.3, -12.8): (23.65, 13.95)}.items():
            at = learned._turned((x, y), -94.74)
            self.assertEqual(learned.farm_at(at), 2)
            learned.use_farm(2)
            q = learned.to_building(at, learned.base_dir())
            self.assertLess(math.dist(q, want), 0.15)
            self.assertLess(math.dist(learned.to_map(q, learned.base_dir()), at), 1e-6)
            self.assertAlmostEqual(learned.in_building(at, 94.74 + 180)[1], 0, places=3)
            learned.use_farm(1)
        self.assertEqual(learned.farm_at(learned.to_map((17, 15.4), 94.74)), 1)

    def test_round_the_fan_of_table_2(self):
        """2026-12-23: on the way in from the stairs it stopped the bot at (20.18, 20.46), in both farms."""
        for start in ((22.76, 19.78), (23.2, 16.6), (18.9, 18.3)):
            way = [start] + basemap.room_path(start, basemap.stands(1)[0])
            (x0, y0), (x1, y1) = way[-2:]  # round the fan, along the walkway above the table
            self.assertGreater(y0 + (y1 - y0) * (20.18 - x0) / (x1 - x0), 20.75, way)

    def test_which_way_the_base_faces_read_in_either_farm(self):
        for d in (10.0, 95.0, 200.0, 300.0):
            for q in ((17.0, 15.4), (learned.TURN[0] - 17.0, learned.TURN[1] - 15.4)):
                p = learned._turned(q, -d)
                got = learned.read_base([((d - h) % 180, *learned.OUTLINE, h, p) for h in (0, 20, 40)])
                self.assertAlmostEqual(got[1] % 360, d, places=1, msg=f"{d} {q}")

    def test_each_farm_keeps_what_it_learned(self):
        learned.here()["tables"] = [[1, 1]]
        learned.use_farm(2)
        self.assertIsNone(learned.safe())
        learned.here()["safe_samples"] = [[1.0, 2.0, 3.0]]
        self.assertIsNotNone(learned.safe())
        self.assertEqual(learned.storage_route(), [])
        learned.use_farm(1)
        self.assertIsNone(learned.safe())

    def test_empty_tables_are_left_out(self):
        setup = farmsetup.clean({"tables": {"2": {"pots": ["epic"]}, "4": {"pots": ["uncommon"] * 6}}})
        self.assertEqual(farmsetup.unplanted(setup), {1, 3, 5, 6})
        self.assertEqual(farmsetup.unplanted(farmsetup.clean({})), set())  # nothing filled in: look at all of them


ONE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "one_plant.jpg")


@unittest.skipUnless(os.path.exists(ONE), "local fixtures not present")
class TestOnePlant(unittest.TestCase):
    def test_its_bar_is_read(self):
        import cv2
        import inventory
        self.assertEqual(len(inventory.plants(cv2.imread(ONE))), 1)
        self.assertIsNone(inventory.plants(cv2.imread(ONE.replace("one_plant", "one_plant_closed"))))


class TestTwoFarms(unittest.TestCase):
    night_ = fn.TestNight.night

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(learned.use_farm, 1)
        hotkey.door_open.clear()
        for p in (mock.patch.object(farm, "SCHED_PATH2", os.path.join(self.tmp, "schedule2.json")),
                  mock.patch.object(farmsetup, "PATH2", os.path.join(self.tmp, "farm_setup2.json")),
                  mock.patch.object(fn, "NightBot", TwoBot)):
            p.start()
            self.addCleanup(p.stop)

    def night(self, w, planted=(2, 4, 6), **kw):
        farmsetup.save({"tables": {str(i): {"pots": ["uncommon"] * 6, "fan": True, "pump": True} for i in planted}}, farmsetup.PATH2)
        if os.path.exists(farm.SCHED_PATH2):
            os.remove(farm.SCHED_PATH2)  # the night before
        real = w.harvests
        w = self.night_(w, picks=("fan", "pump"), farms=2, keep={"base_dir": w.base}, **kw)
        self.assertIs(w.harvests, real)
        self.assertEqual(w.left_open, [], self.said[-3000:])
        self.assertFalse(any(w.open.values()) or any(w.other["open"].values()), self.said[-3000:])
        self.assertFalse(hotkey.door_open.is_set())
        return w

    def farm_rows(self, n):
        """What the log says was harvested in farm n."""
        return self.said.count(f"(farm {n}, table")

    def test_a_night_in_both(self):
        for seed, (d, ready) in enumerate(((95, 0), (200, None))):  # everything ripe at the start; at any time
            w = self.night(TwoFarms(d, (17.6, 15.4), grow=44.5 * MIN, seed=seed, hours=5, ready_in=ready))
            self.assertEqual(self.why, "morning", self.said[-3000:])
            rounds = 5 * 60 / 44.5
            self.assertGreater(self.farm_rows(1), 0.85 * 6 * (rounds - 1), self.said[-3000:])
            self.assertGreater(self.farm_rows(2), 0.85 * 3 * (rounds - 1), self.said[-3000:])
            self.assertLess(len(w.crossed), (2.3 if ready == 0 else 5) * rounds)
            self.assertGreater(min(w.stored, w.other["stored"]), 0)  # each farm's weed into its own storage
            print("night", seed, self.farm_rows(1), self.farm_rows(2), "crossed", len(w.crossed), "stored", w.no, w.stored, w.other["stored"],
                  "late %.0f s" % (sum(w.waits[9:]) / len(w.waits[9:])), file=sys.stderr)

    def test_starting_in_the_second(self):
        w = self.night(TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=5, hours=2, start=2))
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertIn("farm 2: starting there", self.said)
        self.assertGreater(self.farm_rows(1), 6)
        self.assertGreater(self.farm_rows(2), 3)

    def test_ripe_plants_on_a_table_left_empty_on_the_farm_page(self):
        w = self.night(TwoFarms(95, (17.6, 15.4), tables2=(1, 2, 4, 6), grow=30 * MIN, seed=7, hours=3, ready_in=0))
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertIn("table 1 has ripe plants, although it's empty on the Farm page", self.said)
        self.assertGreater(self.said.count("(farm 2, table 1;"), 2, self.said[-3000:])
        for i in (3, 5):  # really empty
            self.assertNotIn(f"table {i} has ripe plants", self.said)
        self.assertEqual(self.said.count("has ripe plants, although"), 1)  # from then on it's one of the farm's tables

    def test_starting_in_the_yard(self):
        w = self.night(TwoFarms(95, (23.4, 4.5), grow=44.5 * MIN, seed=6, hours=2))
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertIn("out in the yard", self.said)
        self.assertGreater(self.farm_rows(1), 6)
        self.assertGreater(self.farm_rows(2), 3)

    def test_starting_in_the_bedroom(self):
        """Where the player wakes up after joining, with house safes off."""
        w = self.night(TwoFarms(95, (-21.95, 5.48), grow=44.5 * MIN, seed=8, hours=2))  # as it comes: left to the player
        self.assertIn("Your character is in the bedroom", self.why)
        self.assertEqual((w.trips, w.harvests), ([], []))
        w = self.night(TwoFarms(95, (-21.95, 5.48), grow=44.5 * MIN, seed=8, hours=2), bedroom_walk=True)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertEqual([x[1] for x in w.trips][:6], [f"{a} {d}" for d in ("bedroom door", "front door", DOOR) for a in ("open", "shut")])
        self.assertGreater(self.farm_rows(1), 6)
        self.assertGreater(self.farm_rows(2), 3)

    def test_only_walk_to_the_grow_room(self):
        for seed, (at, n) in enumerate((((-23.42, 5.48), 1), ((-13, -2.7), 1), ((10, 1.5), 1), ((11.8, 21.6), 2), ((-17, 5), 1), ((23.4, 4.5), 1), ((17.6, 15.4), 1), ((17.6, 15.4), 2))):
            w = self.night(TwoFarms(95, at, grow=44.5 * MIN, seed=40 + seed, hours=2, ready_in=0, start=n), walk_home=True, bedroom_walk=True)
            self.assertEqual(self.why, "finished", self.said[-3000:])
            self.assertIn(f"in the grow room of farm {n}, every door is shut", self.said)
            self.assertEqual((w.no, w.harvests, 10 < w.pos[0] < 22 and 10.8 < w.pos[1] < 24), (n, [], True), w.pos)

    def test_the_other_door_does_not_open(self):
        """Then back into the farm we came from, and on with that one."""
        w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=7, hours=3)
        w.jammed = {2}
        self.night(w)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertEqual(self.farm_rows(2), 0)
        self.assertGreater(self.farm_rows(1), 12, self.said[-3000:])
        self.assertIn("trying again in", self.said)

    def test_the_own_door_does_not_open(self):
        w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=8, hours=3)
        w.jammed = {1}
        self.night(w)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertGreater(self.farm_rows(1), 12, self.said[-3000:])
        self.assertEqual(w.crossed, [])

    def test_one_storage_full(self):
        """The bag goes to the other farm's storage; when that's full as well, the bot stops."""
        w = self.night(TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=9, hours=9, room_for=10, room2=60))
        self.assertIn("storage and your bag are full", self.why)
        self.assertEqual(sorted((w.free_storage, w.other["free_storage"])), [0, 0], self.said[-3000:])

    def test_both_full_then_the_house(self):
        """Own storage, the other farm's, then the house, and there only with a full bag."""
        for seed, start in ((11, 1), (12, 2)):
            house = tuple(k for k in SAFE_AT if k.startswith("garage"))
            w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=seed, hours=9, room_for=20, room2=10, start=start, house=house, ready_in=0)
            self.night(w, grow_room_only=False)
            self.assertEqual(self.why, "morning", self.said[-3000:])
            to_house = [x for x in w.trips if x[1] == "open front door"]
            self.assertGreater(len(to_house), 0)
            self.assertLess(min(v for v in w.safes.values()), 40)
            for t, _, bagged, _ in to_house[::2]:  # (on the way out, not back)
                self.assertGreater(bagged, 39)
            self.assertEqual((w.free_storage, w.other["free_storage"]), (0, 0))
            print("house trips", len(to_house) / 2, "in the house", {k: v for k, v in w.safes.items() if v < 40}, file=sys.stderr)

    def walks_off(self, seed, ends, waiting):
        """2026-12-24, a player's report: he ran back to farm 1 while the bot waited in farm 2, and the bot ran into a wall."""
        w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=seed, hours=4)
        moved, stir, see = [], w.stir, TwoBot.see

        def off():
            if len(moved) < 3 and w.t > w.t0 + (60 + 50 * len(moved)) * MIN and w.screen is None and basemap.in_room(w.pos) \
                    and not any(w.open.values()):
                w.swap()
                w.pos = ends
                moved.append(w.t)

        async def watching(bot, tag=""):
            if tag == "_watch":
                off()
            return await see(bot, tag)
        if waiting:
            with mock.patch.object(TwoBot, "see", watching):
                self.night(w)
        else:
            w.stir = lambda: (stir(), off())
            self.night(w)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertEqual(len(moved), 3)
        self.assertEqual(self.said.count("the character was moved there"), 3, self.said[-3000:])
        rounds = 4 * 60 / 44.5
        self.assertGreater(self.farm_rows(1), 0.75 * 6 * (rounds - 1), self.said[-3000:])
        self.assertGreater(self.farm_rows(2), 0.75 * 3 * (rounds - 1), self.said[-3000:])

    def test_the_player_walks_to_the_other_farm(self):
        self.walks_off(31, (17.6, 18.1), False)  # even while the bot is walking somewhere

    def test_the_player_walks_out_into_the_yard(self):
        self.walks_off(32, (23.4, 4.5), True)

    def test_try_it_from_either_farm(self):
        """2026-12-23, a player: "when I hit Try it, it looks around, then stopped". The way to the house starts in farm 1."""
        house = tuple(k for k in SAFE_AT if k.startswith("garage"))
        for seed, start in ((21, 1), (22, 2)):
            w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=seed, hours=2, start=start, house=house)
            w.bagged = 7
            self.night(w, grow_room_only=False, storage_now=True)
            self.assertEqual(self.why, "finished", self.said[-3000:])
            self.assertEqual((w.bagged, w.stored + w.other["stored"]), (0, 7), self.said[-3000:])
            self.assertIn("open front door", [x[1] for x in w.trips])
            self.assertEqual(w.no, 1)
            self.assertTrue(10 < w.pos[0] < 24.9 and 10.8 < w.pos[1] < 24, w.pos)

    def test_try_it_says_why_it_did_not_work(self):
        w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=23, hours=2, start=2, house=("garage 1",))
        w.jammed = {2}  # can't get out of the second farm
        self.night(w, grow_room_only=False, storage_now=True)
        self.assertIn("farm 1", self.why)
        self.assertEqual(w.crossed, [])
        w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=24, hours=2)  # no safe anywhere in the house
        self.night(w, grow_room_only=False, storage_now=True)
        self.assertIn("no safe", self.why)
        w = TwoFarms(95, (17.6, 15.4), grow=44.5 * MIN, seed=25, hours=2, house=("garage 1",))
        w.base = None  # couldn't read which way the base faces
        self.night(w, grow_room_only=False, storage_now=True)
        self.assertIn("which way your base faces", self.why)


del mid, DOORS
class OneFarmBot(TwoBot):
    async def check_base(self):
        self.start_pos = self.reading()[3]
        return "ok"


class TestOnlyTheSecondFarm(TestTwoFarms):
    """A player's report, 2026-12-24 (1.9.7): their one farm is the second room. With "Two grow farms" off the bot took all of
    it for outside the grow room and walked into its wall, table after table."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(fn, "NightBot", OneFarmBot)
        p.start()
        self.addCleanup(p.stop)

    def night(self, w, **kw):
        real = w.harvests
        w = self.night_(w, **{"picks": ("fan", "pump"), "keep": {"base_dir": w.base}, **kw})
        self.assertIs(w.harvests, real)
        self.assertEqual(w.left_open, [], self.said[-3000:])
        self.assertFalse(any(w.open.values()) or any(w.other["open"].values()), self.said[-3000:])
        return w

    def only_second(self, d=280, at=(17.6, 15.4), **kw):
        w = TwoFarms(d, at, **{"grow": 44.5 * MIN, "hours": 3, "tables2": (1, 2, 3, 4, 5, 6), "start": 2, **kw})
        w.jammed = {1}  # (the other one isn't theirs: its door stays shut)
        return w

    def test_a_night(self):
        for seed, (d, at) in enumerate(((280, (17.6, 15.4)), (95, (15.5, 12.3)), (20, (20.9, 12.2)))):
            w = self.night(self.only_second(d, at, seed=seed))
            self.assertEqual(self.why, "morning", self.said[-3000:])
            self.assertIn("in the second grow room of the compound", self.said)
            self.assertNotIn("outside the grow room", self.said)
            self.assertGreater(len(w.harvests), 0.8 * 6 * (3 * 60 / 44.5 - 1), self.said[-3000:])
            self.assertEqual((w.no, w.crossed), (2, []))
            self.assertGreater(w.stored, 0)
            self.assertEqual(self.left["timers_of"], 2)

    def test_read_at_the_start(self):
        """The real reading at Start, with the numbers of that report: their base faces 280 degrees, they stood at (15, 26).
        One reading in five is mirrored (a misread heading). In the first farm nothing more is looked at."""
        for at, want in (((15.0, 26.0), 2), (learned._turned(learned.ROOM, -279.95), 1)):
            back = copy.deepcopy(learned._D)
            bot, looks, n = farm.Bot.__new__(farm.Bot), [], [0]
            bot.grow_room_only = True

            async def see(tag):
                n[0] += 1
                return "img", {}

            async def turn(c):
                pass

            async def locate():
                looks.append(1)
                return "img", {}, 0.0, at
            bot.see, bot.turn, bot.locate = see, turn, locate

            def position(img, h, o, exact):
                return (-at[0], -at[1]) if n[0] == 3 else (at[0] + n[0] / 10, at[1] - n[0] / 10)
            try:
                learned._D.clear()
                with mock.patch.multiple(farm, compass_heading=lambda img: 10.0, SCHED_PATH=os.path.join(self.tmp, "none")), \
                        mock.patch.multiple(farm.minimap, outline=lambda img, any_size: (0, 0, 89.95, *learned.OUTLINE), position=position), \
                        mock.patch.object(learned, "_save", lambda: None):
                    self.assertEqual(asyncio.run(bot.check_base()), "ok")
                    self.assertAlmostEqual(learned.base_dir(), 279.95, 1)
                    asyncio.run(bot.only_farm())
                self.assertEqual((learned.farm(), len(looks)), (want, 2 if want == 2 else 0))
                self.assertTrue(learned.in_grow_room(at))
            finally:
                learned.use_farm(1)
                learned._D.clear()
                learned._D.update(back)

    def test_house_safes_on(self):
        """The way to the house starts in the other farm: this one's storage and the bag, then it stops and says so."""
        w = self.night(self.only_second(room2=3, seed=4, hours=8), grow_room_only=False)
        self.assertIn("the weed stays in this room's storage", self.said)
        self.assertIn("Your safe is full and so is your bag", self.why)
        self.assertEqual((w.no, w.crossed, w.trips), (2, [], []))

    def test_the_first_farm_as_before(self):
        w = self.night(TwoFarms(280, (17.6, 15.4), grow=44.5 * MIN, hours=2, seed=3))
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertNotIn("second grow room", self.said)
        self.assertEqual((w.no, w.crossed), (1, []))
        self.assertGreater(len(w.harvests), 6)

    def test_walk_to_the_grow_room(self):
        w = self.night(self.only_second(seed=2), walk_home=True)
        self.assertIn("in the grow room, every door is shut", self.said)
        self.assertEqual((w.no, w.crossed, w.trips, w.harvests), (2, [], [], []))

    def test_the_other_farms_times_are_put_aside(self):
        saved = '{"version": 2, "tables": {"3": {"harvests": [%f]}}}'
        w = self.only_second(seed=1, hours=1)
        self.night(w, saved=saved % (w.t - 60))
        self.assertIn("harvested at 0 of them before", self.said)
        w = self.only_second(seed=1, hours=1)
        self.night(w, saved=saved % (w.t - 60), keep={"base_dir": w.base, "timers_of": 2})
        self.assertIn("harvested at 1 of them before", self.said)


for _t in [t for t in dir(TestTwoFarms) if t.startswith("test_") and t not in vars(TestOnlyTheSecondFarm)]:
    setattr(TestOnlyTheSecondFarm, _t, None)  # (those are about both farms)


class RaidBot(TwoBot):
    """The game says "your base is under attack" at the times in w.raids (s after the start)."""
    async def see(self, tag="", **kw):
        r = await super().see(tag, **kw)
        for t in [t for t in self.w.raids if self.w.t >= self.w.began + t]:
            self.w.raids.remove(t)
            self.attacked = self.w.t
            self.w.attacks.append((self.w.t, len(self.w.crossed), self.w.no))
        return r


class TestRaid(TestTwoFarms):
    """While a raid is on, no door is opened to go outside."""
    def setUp(self):
        super().setUp()
        p = mock.patch.object(fn, "NightBot", RaidBot)
        p.start()
        self.addCleanup(p.stop)

    def raided(self, w, *raids, **kw):
        w.began, w.raids, w.attacks = w.t, list(raids), []
        self.night(w, **kw)
        self.assertEqual(len(w.attacks), len(raids))
        for t, _, _ in w.attacks:  # it may be in the yard just then: that one walk is finished
            during = [c for c in w.crossed if t < c < t + farm.RAID_STAY]
            self.assertTrue(not during or len(during) == 1 and during[0] - t < 40, (t, during))
            self.assertFalse([x for x in w.trips if x[1].startswith("open") and t + 40 < x[0] < t + farm.RAID_STAY])
        return w

    def test_a_raid_between_two_rounds(self):
        w = self.raided(TwoFarms(95, (17.6, 15.4), grow=30 * MIN, seed=3, hours=4, ready_in=0), 80 * 60, 90 * 60)
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertEqual(self.said.count("raid: staying inside"), 1)
        self.assertEqual(self.said.count("raid: no new attack for 20 min"), 1)
        t = w.attacks[-1][0] + farm.RAID_STAY
        self.assertTrue([c for c in w.crossed if t < c < t + 5 * 60], "it never went on")
        self.assertGreater(self.farm_rows(1), 24)
        self.assertGreater(self.farm_rows(2), 12)

    def test_a_raid_at_any_moment(self):
        for seed in range(8):  # among them: on the way to the door, and out in the yard
            self.raided(TwoFarms(95, (17.6, 15.4), grow=30 * MIN, seed=20 + seed, hours=2.5, ready_in=0), 28 * 60 + seed * 21)
            self.assertEqual(self.why, "morning", self.said[-3000:])

    def test_everything_full_in_a_raid(self):
        """Bag and storage full: it waits inside, then goes to the other farm and to the house."""
        house = tuple(k for k in SAFE_AT if k.startswith("garage"))
        for seed in range(3):
            w = TwoFarms(95, (17.6, 15.4), grow=30 * MIN, seed=40 + seed, hours=7, room_for=20, room2=10, house=house, ready_in=0)
            self.raided(w, *range(50 * 60 + seed * 400, 6 * 3600, 47 * 60), grow_room_only=False)
            self.assertEqual(self.why, "morning", self.said[-3000:])
            self.assertTrue([x for x in w.trips if x[1] == "open front door"])


for name in [n for n in dir(TestTwoFarms) if n.startswith("test_")]:  # (only its helpers are used here)
    setattr(TestRaid, name, None)


class TestMoneyInEveryStorage(unittest.TestCase):
    """The app showed only the storage opened last: $460k in the second farm, $1.3M in the first one left out."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.read = {}
        for p in (mock.patch.dict(learned._D, {}, clear=True), mock.patch.object(learned, "_save", lambda: None),
                  mock.patch.object(app, "RUNS", self.tmp), mock.patch.object(app, "STORED", os.path.join(self.tmp, "_stored.json")),
                  mock.patch.object(app, "_value_on", lambda f: self.read.get(os.path.basename(f))), mock.patch.object(app, "_safe_last", [None])):
            p.start()
            self.addCleanup(p.stop)

    def test_asked_several_times_at_once(self):
        """The window and a tool ask at the same moment: farm 1 went missing from the total (2026-12-24 09:29)."""
        old = self.picture(1, "one.jpg", 4068000)
        app.storages()
        os.remove(old)
        short, done = [], threading.Event()

        def ask():
            while not done.is_set():
                got = {x["name"]: x["value"] for x in app.storages()}
                if got.get("Farm 1") != 4068000:
                    short.append(got)
        ts = [threading.Thread(target=ask) for _ in range(4)]
        for t in ts:
            t.start()
        for k in range(150):
            learned._D["stored"]["2"] = ["run/two.jpg", k]
            self.read["two.jpg"] = 1000 * k
            open(os.path.join(self.tmp, "run", "two.jpg"), "w").close()
            time.sleep(0.003)
        done.set()
        for t in ts:
            t.join()
        self.assertEqual(short[:3], [])

    def picture(self, place, name, value):
        os.makedirs(os.path.join(self.tmp, "run"), exist_ok=True)
        path = os.path.join(self.tmp, "run", name)
        open(path, "w").close()
        self.read[name] = value
        bot = farm.Bot.__new__(farm.Bot)
        bot.safe_shot = path
        bot.note_storage(place)
        self.assertIsNone(bot.safe_shot)
        return path

    def value(self):
        return app.safe_value(app.storages())

    def test_both_farms_and_the_house_together(self):
        self.assertIsNone(self.value())
        old = self.picture(1, "1_safe_done.jpg", 1300000)
        self.assertEqual(self.value(), 1300000)
        self.picture(2, "2_safe_done.jpg", 460000)
        self.picture("garage", "3_safe_done.jpg", 40000)
        self.assertEqual(self.value(), 1800000)
        self.assertEqual([p["name"] for p in app.storages()], ["Farm 1", "Farm 2", "House"])
        os.remove(old)  # old runs get deleted: the value stays
        self.assertEqual(self.value(), 1800000)

    def test_a_picture_that_cannot_be_read(self):
        self.picture(1, "1_safe_done.jpg", 1300000)
        self.value()
        with mock.patch("time.time", lambda t=time.time(): t + 60):
            self.picture(1, "2_safe_done.jpg", None)
        self.assertEqual(self.value(), 1300000)  # what it was before
        self.read["2_safe_done.jpg"] = 1700000
        self.assertEqual(self.value(), 1700000)

    def test_another_base_starts_at_nothing(self):
        self.picture(1, "1_safe_done.jpg", 1300000)
        self.value()
        learned._D.clear()
        self.assertEqual(app.storages(), [])


if __name__ == "__main__":
    unittest.main()
