"""The way to the house's safes, walked in a pretend base: walls, door frames, doors that really open and shut,
prompts that only show close by, readings that are a little off. The bot's own walking and door code runs in it."""
import asyncio
import copy
import contextlib
import io
import math
import os
import random
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import basemap  # noqa: E402
import farm  # noqa: E402
import hotkey  # noqa: E402
import learned  # noqa: E402

# wall pieces in building coordinates; the gaps are the doorways
WALLS = basemap.WALLS + [
    ((24.9, 6.9), (24.9, 24.0)), ((22.2, 6.9), (22.7, 6.9)), ((24.6, 6.9), (24.9, 6.9)),       # stairs, front of the container
    ((10.0, 24.0), (24.9, 24.0)), ((10.0, 10.8), (10.0, 24.0)), ((10.0, 10.8), (22.2, 10.8)),  # the grow room
    ((-12.1, 0.1), (-12.1, 4.1)), ((-12.1, 5.8), (-12.1, 10.0)),                              # the house's front
    ((-22.0, 0.1), (-18.7, 0.1)), ((-16.5, 0.1), (-7.0, 0.1)), ((-7.0, -8.0), (-7.0, 0.1)),    # living room / garage
    ((-22.0, -8.0), (-22.0, 10.0)), ((-22.0, 10.0), (-12.1, 10.0))]
DOORS = {"grow room door": ((22.7, 6.9), (24.6, 6.9)), "front door": ((-12.1, 4.1), (-12.1, 5.8)),
         "garage door": ((-18.7, 0.1), (-16.5, 0.1))}
# a safe stands about 2 px in front of where the player stood to open it
SAFE_AT = {s["name"]: (s["safe"][0] + 2 * math.sin(math.radians(s["safe"][2])), s["safe"][1] + 2 * math.cos(math.radians(s["safe"][2])))
           for s in basemap.HOUSE if "safe" in s}


def mid(s):
    return (s[0][0] + s[1][0]) / 2, (s[0][1] + s[1][1]) / 2


class World:
    def __init__(self, facing, at, safes=tuple(SAFE_AT), doors=tuple(DOORS), seed=1, noise=0.25):
        self.d, self.pos, self.rng, self.noise = facing, tuple(at), random.Random(seed), noise
        self.h = self.rng.uniform(-180, 180)  # compass
        self.open = {k: False for k in doors}
        self.safes = {k: 3 for k in safes}    # free stacks
        self.bag = 2
        self.screen = None
        self.log, self.left_open = [], []

    def blocked(self, a, b):
        shut = [s for k, s in DOORS.items() if not self.open.get(k)]  # no door there at all (trailer): a wall
        return any(basemap._cross(a, b, c, d) for c, d in WALLS + shut)

    def move(self, dist, way):
        a = math.radians(self.h - self.d + way)
        for _ in range(int(dist / 0.05)):
            for slide in (0, 50, -50):  # along a wall rather than stopping dead
                q = (self.pos[0] + 0.05 * math.sin(a + math.radians(slide)), self.pos[1] + 0.05 * math.cos(a + math.radians(slide)))
                ahead = (self.pos[0] + 0.35 * math.sin(a + math.radians(slide)), self.pos[1] + 0.35 * math.cos(a + math.radians(slide)))
                if not self.blocked(self.pos, ahead):
                    self.pos = q
                    break
        for k, o in self.open.items():  # the player's rule: never far from an open door
            if o and math.dist(self.pos, mid(DOORS[k])) > 6.5:
                self.left_open.append(k)

    def target(self):
        """What the prompt would be for: the thing closest to the crosshair within reach."""
        best = None
        for k, s in [*((k, mid(DOORS[k])) for k in self.open), *((k, SAFE_AT[k]) for k in self.safes)]:
            d = math.dist(self.pos, s)
            off = abs((math.degrees(math.atan2(s[0] - self.pos[0], s[1] - self.pos[1])) - (self.h - self.d) + 180) % 360 - 180)
            if d < 4.2 and off < (34 if k in DOORS else 26) and (best is None or off < best[0]):  # what's under the crosshair
                if k in DOORS or not self.blocked(self.pos, s):
                    best = (off, k)
        return best and best[1]

    def prompt(self):
        t = None if self.screen else self.target()
        if t is None:
            return None, None
        return ("door", "close" if self.open[t] else "open") if t in DOORS else ("medium_safe", "open")

    def press(self):
        t = self.target()
        if t in DOORS:
            self.open[t] = not self.open[t]
            self.log.append(("open " if self.open[t] else "shut ") + t)
        elif t:
            self.screen = t
            self.log.append("safe " + t)


class Bot(farm.Bot):
    PROMPT_SETTLE = 0
    DOOR_WAIT = 5

    def __init__(self, w):
        self.w = w
        self.trip_ref, self.storage_full = None, set()
        self.safe_full, self.bag_after, self.main_full_since = False, None, None
        self.n = self.yaw = self.steps = 0

    async def see(self, tag=""):
        return "img", {"ready": [], "harvest_menu": None}

    async def level_camera(self):
        pass

    async def face_heading(self, deg, tries=8):
        self.w.h = deg
        return True

    async def turn(self, counts):
        self.w.h = (self.w.h + counts / farm.COUNTS_PER_DEG * self.w.rng.uniform(.97, 1.03) + 180) % 360 - 180

    async def locate(self, tag="_nav"):
        n = self.w.noise
        p = (self.w.pos[0] + self.w.rng.uniform(-n, n), self.w.pos[1] + self.w.rng.uniform(-n, n))
        return "img", {}, self.w.h + self.w.rng.uniform(-2, 2), learned.to_map(p, self.w.d)

    async def call(self, name, **a):
        if name == "hold_key":
            self.steps += 1
            self.w.move((0.5 + 2.45 * a["seconds"]) * self.w.rng.uniform(.85, 1.1), {"w": 0, "s": 180, "a": -90, "d": 90}[a["keys"]])
        elif name == "press_key" and a["keys"] == "interact":
            self.w.press()
        return None, ""

    async def walk(self, secs=farm.WALK_STEP, stuck_check=False):
        await self.call("hold_key", keys="w", seconds=secs)

    async def deposit(self):
        k, self.w.screen = self.w.screen, None
        n = min(self.w.bag, self.w.safes[k])
        self.w.bag -= n
        self.w.safes[k] -= n
        self.bag_after = {"weed": [1] * self.w.bag, "free": 40}
        self.safe_full = bool(self.w.bag)
        return n


IN_ROOM = [(11.3, 19.2), (14, 21.8), (19, 21.8), (17, 18.5), (20.3, 15.5), (14.5, 12.5), (19, 12.4), (17.6, 15.4)]


class TestHouseTrip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        keep = copy.deepcopy(learned._D)
        self.addCleanup(lambda: (learned._D.clear(), learned._D.update(keep)))
        learned._D.clear()
        real = asyncio.sleep
        for p in (mock.patch.object(learned, "PATH", os.path.join(tmp.name, "learned.json")),
                  mock.patch.object(learned, "_save", lambda: None),
                  mock.patch.object(farm.asyncio, "sleep", lambda s=0: real(0)),
                  mock.patch.object(farm.inventory, "safe_open", lambda img: self.w.screen is not None),
                  mock.patch.object(farm.inventory, "safe_kind", lambda img: "medium_safe"),
                  mock.patch.object(farm.prompt, "read", lambda img: self.w.prompt())):
            p.start()
            self.addCleanup(p.stop)
        hotkey.door_open.clear()

    def trip(self, w, data=None):
        self.w = w
        learned._D.clear()
        learned._D.update({"base_dir": w.d % 360, "angle_samples": [w.d % 180] * 20,
                           "walk_samples": [[t / 10, 0.59 + 0.245 * t] for t in range(1, 15)] * 2, **(data or {})})
        bot, out = Bot(w), io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                ok = asyncio.run(bot.storage_trip())
            except SystemExit as e:
                ok = str(e)
        self.said = out.getvalue()
        return ok, bot

    def safe_and_home(self, w, msg):
        self.assertFalse(any(w.open.values()), f"{msg}: a door stayed open {w.log}\n{self.said}")
        self.assertEqual(w.left_open, [], f"{msg}: walked away from an open door\n{self.said}")
        self.assertTrue(learned.in_grow_room(learned.to_map(w.pos, w.d)), f"{msg}: ended at {w.pos}\n{self.said}")
        self.assertFalse(hotkey.door_open.is_set(), msg)

    def test_any_direction_from_anywhere_in_the_grow_room(self):
        for k, d in enumerate(range(0, 360, 24)):
            at = IN_ROOM[k % len(IN_ROOM)]
            w = World(d, at, seed=k)
            ok, bot = self.trip(w)
            msg = f"base facing {d}, from {at}"
            self.assertIs(ok, True, f"{msg}\n{self.said}")
            self.assertEqual(w.bag, 0, msg)
            self.safe_and_home(w, msg)
            self.assertEqual([x for x in w.log if x.startswith("safe")], ["safe living room"], msg)

    def test_every_safe_in_turn_and_home_through_both_doors(self):
        for seed in range(6):
            w = World(177 + 31 * seed, IN_ROOM[seed], seed=seed)
            w.bag = 14  # fills the first four of 3 each, the rest goes into the fifth
            ok, _ = self.trip(w)
            self.assertIs(ok, True, self.said)
            self.assertEqual((w.bag, sum(w.safes.values())), (0, 4))
            self.safe_and_home(w, seed)

    def test_only_some_places_have_a_safe(self):
        for seed, have in enumerate((("garage 3",), ("garage 5",), ("garage 1", "garage 4"))):
            w = World(60 * seed + 10, IN_ROOM[seed + 2], safes=have, seed=seed)
            ok, _ = self.trip(w)
            self.assertIs(ok, True, f"{have}\n{self.said}")
            self.safe_and_home(w, have)
            self.assertTrue(learned.slot_empty("living room"))
            self.assertEqual(learned.house_safes(), 1)
            slots = copy.deepcopy(learned._D["house_slots"])
            w2 = World(60 * seed + 10, IN_ROOM[seed], safes=have, seed=seed + 50)
            ok, _ = self.trip(w2, {"house_slots": slots})  # the next trip goes straight to the safe it found
            self.assertIs(ok, True, self.said)
            self.assertNotIn("living room", self.said)
            self.safe_and_home(w2, have)

    def test_no_safe_at_all(self):
        w = World(200, IN_ROOM[0], safes=())
        ok, bot = self.trip(w)
        self.assertIs(ok, False)
        self.safe_and_home(w, "no safes")
        self.assertIn("no safe in your house", bot.trip_failed())
        ok, bot = self.trip(World(200, IN_ROOM[0], safes=()), {"house_slots": copy.deepcopy(learned._D["house_slots"])})
        self.assertIs(ok, False)
        self.assertNotIn("taking the bag", self.said)  # doesn't open a single door for nothing

    def test_a_trailer_has_no_front_door_there(self):
        for seed in range(4):
            w = World(90 * seed, IN_ROOM[seed], safes=(), doors=("grow room door",), seed=seed)
            ok, bot = self.trip(w)
            self.assertIs(ok, False, self.said)
            self.safe_and_home(w, "trailer")
            self.assertIn("trailer", bot.trip_failed())

    def test_finds_home_from_anywhere_on_the_way(self):
        """A trip that was stopped half way: Start finds out where it is and goes home, shutting every door."""
        for k, at in enumerate(((23.6, 10.5), (23.8, 5.2), (10, 1.5), (-3, 3.3), (-8.8, 4.8), (-15, 5), (-18.6, 6), (-17.6, 2),
                                (-17.8, -2.6), (-13, -3.4), (-19, -4.2))):
            self.w = w = World(40 * k, at, seed=k)
            learned._D.clear()
            learned._D.update({"base_dir": w.d % 360, "angle_samples": [w.d % 180] * 20})
            bot, out = Bot(w), io.StringIO()
            with contextlib.redirect_stdout(out):
                ok = asyncio.run(bot.go_home())
            self.said = out.getvalue()
            self.assertTrue(ok, f"{at}\n{self.said}")
            self.safe_and_home(w, at)

    def test_house_safes_off(self):
        self.w = World(0, IN_ROOM[0])
        bot = Bot(self.w)
        bot.grow_room_only = True
        self.assertEqual(bot.storage_route(), [])


class TestRoomPath(unittest.TestCase):
    def test_never_through_a_table(self):
        rng = random.Random(3)
        for _ in range(2000):
            a, b = [(rng.uniform(13.5, 21), rng.choice((21.8, 18.5, 15.5, 12.5)) + rng.uniform(-.4, .4)) for _ in "ab"]
            for p in (a, (23.4, rng.uniform(9, 16))):
                way = [p, *basemap.room_path(p, b)]
                self.assertEqual(way[-1], b)
                for q, r in zip(way, way[1:]):
                    self.assertTrue(basemap.clear(q, r), (p, b, way))
                self.assertLess(sum(math.dist(q, r) for q, r in zip(way, way[1:])), math.dist(p, b) + 14)

    def test_straight_when_nothing_is_in_between(self):
        self.assertEqual(basemap.room_path((14, 18.5), (19, 18.2)), [(19, 18.2)])

    def test_unknown_direction_walks_straight_as_before(self):
        with mock.patch.object(learned, "base_dir", lambda: None):
            self.assertEqual(learned.room_path((1, 2), (3, 4)), [(3, 4)])


if __name__ == "__main__":
    unittest.main()
