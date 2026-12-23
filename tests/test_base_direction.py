"""Every base is built the same and only faces another way: reading that at Start, and throwing out a map that
doesn't fit (2026-12-18: a clanmate's bot stood at the ready tables and ran up the stairs to an old map)."""
import asyncio
import copy
import json
import math
import os
import random
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import farm  # noqa: E402
import learned  # noqa: E402
import schedule  # noqa: E402


def reads(d, at=learned.ROOM, n=4, size=learned.OUTLINE, seed=1, flip=0):
    """Minimap + compass readings of a player standing at `at` (building coordinates) in a base facing `d`."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        h = rng.uniform(-80, 80)
        e, nn = learned.to_map(at, d)
        a = (d - h) % 180 + rng.uniform(-1, 1)
        if i < flip:
            a += 40  # a misread outline
        out.append((a % 180, size[0], size[1], h, (e + rng.uniform(-.3, .3), nn + rng.uniform(-.3, .3))))
    return out


def a_map(d, room=learned.ROOM):
    """What a bot has saved after a while at a base facing `d`."""
    pts = [(room[0] + dx, room[1] + dy) for dx in (-3, 0, 3) for dy in (-4, 0, 4)]
    wpt = lambda q: [round(v, 1) for v in learned.to_map(q, d)]  # noqa: E731
    s = 1 if room[0] > 0 else -1
    return {"angle_samples": [round(d % 180, 2)] * 20, "wh_samples": [[77.5, 49.3]] * 20,
            "tables": [wpt(p) for p in pts] * 3, "walk_samples": [[0.4, 1.2]] * 20,
            "safe_samples": [[*wpt((s * 11.2, s * 19.3)), 10.0]], "safe_routes": [[wpt((s * 13, s * 18))]],
            "storage_route": [{"walk": wpt((s * 20, s * 14))}, {"safe": {"kind": "small", "pos": wpt((-10, 2)), "facing": 3}}],
            "prompt_spots": {"door1a": [[1, 2, 3]]},
            "house_slots": {"living room 1": [True, 1797807313, True], "garage 2": [False, 1797770619, True]}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        keep = copy.deepcopy(learned._D)
        self.addCleanup(lambda: (learned._D.clear(), learned._D.update(keep)))
        p = mock.patch.object(learned, "PATH", os.path.join(self.dir, "learned.json"))
        p.start()
        self.addCleanup(p.stop)
        self.load({})

    def load(self, data):
        learned._D.clear()
        learned._D.update(copy.deepcopy(data))
        learned._save()

    def near(self, p, q, d, tol=2.0):
        self.assertLess(math.dist(learned.to_building(p, d), q), tol)


class TestDirection(Base):
    def test_any_direction_from_anywhere_in_the_grow_room(self):
        for d in range(0, 360, 15):
            for at in (learned.ROOM, learned.basemap.STORAGE_STANDS[0], (14, 12), (21, 22), (25.1, 13.6)):  # last: on the stairs
                self.load({})
                what, text = learned.check_base(reads(d, at))
                self.assertEqual(what, "ok", text)
                self.assertLess(learned._apart(learned.base_dir(), d), 2, (d, at))
                self.near(learned.home(), learned.ROOM, d)
                self.assertIsNotNone(learned.angle_sum())

    def test_not_in_the_grow_room_guesses_nothing(self):
        for at in ((0, 0), (-11.8, 6.9), (5, -10)):  # second: the living room, where a real run started
            self.load({})
            self.assertEqual(learned.check_base(reads(56, at))[0], "unknown")
            self.assertIsNone(learned.base_dir())

    def test_one_bad_reading_doesnt_matter_and_no_agreement_changes_nothing(self):
        self.assertEqual(learned.check_base(reads(200, flip=1))[0], "ok")
        self.assertLess(learned._apart(learned.base_dir(), 200), 2)
        self.load(a_map(56))
        before = json.dumps(learned._D)
        bad = [(a, 77, 49, 0.0, (1, 1)) for a in (10, 50, 90, 130)]
        for r in ([], reads(200, n=1), bad):
            self.assertEqual(learned.check_base(r)[0], "unknown")
            self.assertEqual(json.dumps(learned._D), before)

    def test_another_kind_of_building_is_learned_the_old_way(self):
        self.assertEqual(learned.check_base(reads(56, size=(60, 40)))[0], "unknown")
        self.assertIsNone(learned.base_dir())
        self.assertIsNone(learned.home())


class TestSavedMap(Base):
    def test_a_good_map_stays(self):
        for d in (56, 236):
            data = {**a_map(d), "reader": learned.READER}
            self.load(data)
            self.assertEqual(learned.check_base(reads(d))[0], "ok")
            for k in data:
                if k != "storage_route":  # recorded up to 1.7.5, built in since
                    self.assertEqual(learned._D[k], data[k], k)
            self.assertNotIn("storage_route", learned._D)
            self.assertEqual(learned._D["reader"], learned.READER)
            self.assertEqual(learned.harvested(), 27)
            self.assertFalse(os.path.exists(learned.PATH + ".bak"))

    def test_the_direction_is_read_again_after_the_compass_fix(self):
        """Up to 1.9.3 the compass was read up to 1.5 degrees off to the side: a full step at the doors, 25 px away."""
        data = {**a_map(56), "reader": 2, "angle_samples": [57.6] * 60}
        self.load(data)
        self.assertEqual(learned.check_base(reads(56))[0], "ok")
        self.assertLess(learned._apart(learned.angle_sum(), 56, 180), 1)
        self.assertEqual(learned._D["tables"], data["tables"])  # the rest of the map stays
        for _ in range(3):
            learned.add_angle_sample(20, 36, 77, 49)
        n = len(learned._D["angle_samples"])
        self.assertEqual(learned.check_base(reads(56))[0], "ok")
        self.assertEqual(len(learned._D["angle_samples"]), n)  # only once

    def test_a_map_of_a_base_facing_another_way_goes(self):
        for old, new in ((56, 177), (56, 250), (170, 5), (3, 177)):
            self.load(a_map(old))
            self.assertEqual(learned.check_base(reads(new))[0], "new", (old, new))
            self.assertIsNone(learned.safe())
            self.assertEqual(learned.harvested(), 0)
            self.assertNotIn("storage_route", learned._D)
            self.near(learned.home(), learned.ROOM, new)
            self.assertEqual(len(learned._D["walk_samples"]), 20)  # the walking speed isn't about the base
            self.assertEqual(learned._D["house_slots"], a_map(old)["house_slots"])  # nor the house's nightstands
            self.assertEqual(learned.slots(), {"living room 1": "nightstand", "garage 2": None})
            with open(learned.PATH + ".bak") as f:
                self.assertEqual(json.load(f), a_map(old))
            self.assertEqual(learned.check_base(reads(new, seed=5))[0], "ok")  # settled from then on

    def test_a_mirrored_map_goes(self):
        """Same base, but its tables were saved on the opposite side (a heading read backwards)."""
        data = a_map(177, room=(-learned.ROOM[0], -learned.ROOM[1]))
        self.load(data)
        self.assertIs(learned.in_grow_room(learned.home()), None)
        self.assertEqual(learned.check_base(reads(177))[0], "cleaned")
        self.near(learned.home(), learned.ROOM, 177)
        self.assertEqual((learned.harvested(), learned.safe()), (0, None))
        with open(learned.PATH + ".bak") as f:
            self.assertEqual(json.load(f), data)

    def test_a_map_measured_wrongly_by_the_old_reader_goes(self):
        """A clanmate's: right base, right side, but a neighbour's outline had moved most spots by 5-10 px."""
        data = a_map(355)
        good = data["tables"][:10]
        data["tables"] = good + [[x + 5, y - 8] for x, y in data["tables"][10:] * 2]
        self.load(data)
        self.assertEqual(learned.check_base(reads(355))[0], "cleaned")
        self.assertEqual((learned.harvested(), learned.safe()), (0, None))
        self.near(learned.home(), learned.ROOM, 355)
        self.assertEqual(len(learned._D["walk_samples"]), 20)
        # spots measured from now on are trusted as long as they're in the room
        learned._D["tables"] = data["tables"][:12]
        self.assertNotEqual(learned.check_base(reads(355))[0], "unknown")
        self.assertGreaterEqual(learned.harvested(), 10)

    def test_another_kind_of_building_never_costs_a_saved_map(self):
        data = a_map(56)
        self.load(data)
        self.assertEqual(learned.check_base(reads(200, size=(87, 53)))[0], "unknown")
        self.assertEqual(learned._D, data)

    def test_a_few_mirrored_spots_go_and_the_rest_stays(self):
        data = a_map(56)
        data["tables"] += [[-x, -y] for x, y in data["tables"][:5]]
        self.load(data)
        self.assertEqual(learned.check_base(reads(56))[0], "cleaned")
        self.assertEqual(learned.harvested(), 27)

    def test_started_away_from_the_grow_room_at_a_known_base(self):
        self.load(a_map(236))
        learned.check_base(reads(236))
        self.assertEqual(learned.check_base(reads(236, at=(-11.8, 6.9)))[0], "ok")
        self.assertLess(learned._apart(learned.base_dir(), 236), 2)
        self.assertEqual(learned.harvested(), 27)
        self.assertEqual(learned.check_base(reads(120, at=(-11.8, 6.9)))[0], "new")  # but not at another one

    def test_where_the_storage_stands_before_its_taught(self):
        self.assertEqual(learned.storage_spots(), [])
        learned.check_base(reads(300))
        for stand, at in learned.storage_spots():
            self.near(at, learned.basemap.STORAGE, 300, 1)
            self.assertLess(math.dist(stand, at), 2.3)
        self.assertIsNone(learned.safe())  # still "not found yet" for the app

    def test_old_harvest_times_go(self):
        s = schedule.Schedule(prior_grow_s=1800, flip_radius=0.0)
        learned.check_base(reads(177))
        here = s.register_harvest(learned.to_map(learned.ROOM, 177), 0.0, 1000.0)
        s.register_harvest(learned.to_map(learned.ROOM, 56), 0.0, 1100.0)
        self.assertEqual(s.drop_outside(learned.in_grow_room), 1)
        self.assertEqual(list(s.tables), [here])
        learned._D.clear()
        self.assertEqual(s.drop_outside(learned.in_grow_room), 0)  # direction unknown: nothing goes


class TestAtStart(Base):
    """farm.Bot.check_base with a pretend compass and minimap: the player faces anywhere."""
    def run_bot(self, d, facing, at=learned.ROOM):
        bot = farm.Bot.__new__(farm.Bot)
        bot.h = float(facing)

        async def see(tag=""):
            return "img", {}

        async def turn(dx):
            bot.h = (bot.h + dx / farm.COUNTS_PER_DEG + 180) % 360 - 180
        bot.see, bot.turn = see, turn
        sched = os.path.join(self.dir, "schedule.json")
        with mock.patch.object(farm, "compass_heading", lambda img: bot.h if abs(bot.h) < 95 else None), \
                mock.patch.object(farm.minimap, "outline", lambda img, any_size=False: (78, 67, (d - bot.h) % 180, *learned.OUTLINE)), \
                mock.patch.object(farm.minimap, "position", lambda img, h, o=None, exact=True: learned.to_map(at, d)), \
                mock.patch.object(farm, "SCHED_PATH", sched):
            return asyncio.run(bot.check_base()), sched

    def test_whichever_way_the_player_faces(self):
        for facing in range(-180, 180, 45):
            self.load({})
            self.assertEqual(self.run_bot(177, facing)[0], "ok")
            self.assertLess(learned._apart(learned.base_dir(), 177), 2)

    def test_a_map_of_another_base_at_start(self):
        """Saved map of another base, standing at the tables: the bot must know it's in the grow room."""
        self.load(a_map(56))
        here = learned.to_map(learned.ROOM, 177)
        bot = farm.Bot.__new__(farm.Bot)
        self.assertFalse(bot.in_room(here))  # what went wrong
        with open(os.path.join(self.dir, "schedule.json"), "w") as f:
            f.write("{}")
        what, sched = self.run_bot(177, 160)
        self.assertEqual(what, "new")
        self.assertTrue(bot.in_room(here))
        self.assertEqual((os.path.exists(sched), os.path.exists(sched + ".bak")), (False, True))
        for p in learned.table_spots():
            self.assertTrue(learned.in_grow_room(p))


if __name__ == "__main__":
    unittest.main()
