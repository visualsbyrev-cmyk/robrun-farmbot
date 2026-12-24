"""Best spots and trouble spots: what the bot learns from its own runs, and what it must leave alone."""
import asyncio
import math
import unittest
from unittest import mock

import basemap
import farm
import learned
import spots

DAY = 86400.0
USUAL = basemap.stands(2)[0]                      # table 3, from the walkway above it
OWN = (basemap.stands(2)[1][0] + 0.2, basemap.stands(2)[1][1])
NOW = 1_800_000_000.0


class Case(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.dict(learned._D, {"base_dir": 0.0}, clear=True), mock.patch.object(learned, "_save", lambda: None),
                  mock.patch.object(spots, "ON", True)):
            p.start()
            self.addCleanup(p.stop)


class TestBestSpots(Case):
    def visits(self, own, secs, n, first=True, at=OWN):
        return [spots.result(3, own, secs, 0, at=at, first=first) for _ in range(n)]

    def on_trial(self):
        self.visits(False, 5, 5)
        self.assertEqual(learned._D["best_spots"]["3"]["at"], [round(v, 2) for v in OWN])

    def test_a_quicker_place_is_kept(self):
        self.on_trial()
        self.assertEqual(spots.choose(3, OWN, OWN), learned._D["best_spots"]["3"]["at"] and tuple(learned._D["best_spots"]["3"]["at"]))
        said = self.visits(True, 2, 4)
        self.assertIn("found a better spot at table 3, 3.0 s quicker", said)
        self.assertIsNotNone(spots.choose(3, OWN, OWN))

    def test_a_place_that_is_not_quicker_is_dropped(self):
        self.on_trial()
        self.assertIn("keeping that one", self.visits(True, 4.8, 4)[-1])
        self.assertIsNone(spots.choose(3, OWN, OWN))
        self.visits(False, 5, 10)
        self.assertIsNone(learned._D["best_spots"]["3"]["at"])  # not tried again right away

    def test_it_stops_when_the_place_goes_bad(self):
        self.on_trial()
        self.visits(True, 2, 6)
        self.visits(True, None, 6)  # something stands there now: the menu never shows
        self.assertIsNone(spots.choose(3, OWN, OWN))

    def test_no_trial_when_the_usual_place_works_at_once(self):
        self.visits(False, 0.8, 12)
        self.assertIsNone(learned._D["best_spots"]["3"]["at"])

    def test_no_walking_round_the_table_for_it(self):
        self.on_trial()
        self.assertIsNone(spots.choose(3, USUAL, USUAL))

    def test_a_place_at_another_table_never_counts(self):
        self.visits(False, 5, 10, at=basemap.stands(5)[1])
        self.assertIsNone(learned._D["best_spots"]["3"]["at"])

    def test_no_table_there_is_not_learned_from(self):
        self.assertIsNone(spots.result(4, False, None, 0))
        self.assertNotIn("best_spots", learned._D)

    def test_storage_tilt(self):
        for v in (220, 220):
            spots.tilt_worked(v)
        self.assertEqual(spots.tilt(), 0)
        spots.tilt_worked(220)
        self.assertEqual(spots.tilt(), 220)
        spots.tilt_worked(560)  # another nightstand
        self.assertEqual(spots.tilt(), 0)

    def test_off(self):
        self.on_trial()
        with mock.patch.object(spots, "ON", False):
            self.assertIsNone(spots.choose(3, OWN, OWN))


class TestRipeButNoMenu(Case):
    """2026-12-24: the table was ripe, but its menu didn't show from the place on trial. The bot then walks up to the icon,
    and the failed place wasn't counted: the trial never ended."""

    def visits(self, menu_from_own):
        """The bot goes to table 3 as often as a trial takes. Its menu shows from the usual place, from the learned one
        only if menu_from_own. How often did it stand at the learned one?"""
        went = []

        class Bot(farm.Bot):
            def __init__(self):
                self.moved, self.n, self.pos_frame, self.last_pos, self.last_heading = False, 0, -1, None, None

            async def locate(self):
                return None, None, 0.0, OWN

            async def stand_by(self, i, stand, here, exact=False):
                went.append(exact)

            async def face(self, *_a):
                pass

            async def turn(self, *_a):
                pass

            async def walk(self, *_a):
                pass

            async def see(self, _tag):
                return None, {"harvest_menu": [1] if menu_from_own or not went[-1] else [], "table_menu": [], "ready": [1]}

            def menu_table(self):
                return 3

            def learns(self):
                return True
        flat = dict(to_map=lambda q, d: q, to_building=lambda p, d: p, body=lambda p, h: p, base_dir=lambda: 0)
        with mock.patch.multiple(learned, **flat):
            for _ in range(14):
                asyncio.run(Bot().visit_room_table(3))
        return sum(went)

    def start_trial(self):
        for _ in range(6):  # the usual place wastes time, and the menu often showed at once from OWN
            spots.result(3, False, 6.0, 0, at=OWN, first=True)
        self.assertIsNotNone(spots.choose(3, OWN, OWN))

    def test_a_place_that_fails_is_given_up(self):
        self.start_trial()
        self.assertIn(self.visits(menu_from_own=False), range(1, spots.TRIAL + 1))

    def test_a_place_that_works_is_kept(self):
        self.start_trial()
        self.assertGreater(self.visits(menu_from_own=True), spots.TRIAL)


class TestTroubleSpots(Case):
    A, B = (14.65, 18.3), (20.5, 18.3)   # along the walkway

    def stuck(self, n, lost=8.0, now=NOW):
        for _ in range(n):
            t = spots.stuck((17.7, 18.3), 90, now)
            spots.walked([self.A, self.B], t, lost)
        return t

    def test_once_is_chance_twice_is_a_spot(self):
        self.stuck(1)
        self.assertEqual(spots.costly(NOW), [])
        self.stuck(1)
        self.assertEqual(len(spots.costly(NOW)), 1)
        self.assertEqual(len(learned._D["trouble"]), 1)

    def test_goes_round_it_when_that_is_cheaper(self):
        self.assertEqual(basemap.room_path(self.A, self.B), [self.B])
        self.stuck(3, lost=12)
        way = [self.A, *basemap.room_path(self.A, self.B, spots.costly(NOW))]
        at = learned._D["trouble"][0]["at"]
        self.assertFalse(any(basemap.beside(at, a, b) for a, b in zip(way, way[1:])), way)
        self.assertTrue(all(basemap.clear(a, b) for a, b in zip(way, way[1:])))
        self.assertEqual(way[-1], self.B)

    def test_no_detour_for_a_small_delay(self):
        self.stuck(3, lost=0.2)
        self.assertEqual(basemap.room_path(self.A, self.B, spots.costly(NOW)), [self.B])

    def test_mostly_getting_through_makes_it_cheap(self):
        self.stuck(2)
        before = spots.costly(NOW)[0][1]
        for _ in range(8):
            spots.walked([self.A, self.B], None, 0)
        self.assertLess(spots.costly(NOW)[0][1], before / 3)

    def test_forgotten_in_time(self):
        self.stuck(3)
        self.assertEqual(spots.costly(NOW + 10 * DAY), [])

    def test_going_to_the_spot_itself_still_works(self):
        self.stuck(3, lost=30)
        at = learned._D["trouble"][0]["at"]
        self.assertEqual(basemap.room_path(self.A, tuple(at), spots.costly(NOW))[-1], tuple(at))

    def test_the_side_that_worked(self):
        t = self.stuck(1)
        self.assertEqual(spots.side(t, 90, "a"), "a")
        spots.side_worked(t, 90, "a", False)
        spots.side_worked(t, 90, "d", True)
        self.assertEqual(spots.side(t, 90, "a"), "d")
        self.assertEqual(spots.side(t, -90, "a"), "a")  # coming from the other way it says nothing


class TestLeavesTheHouseAlone(Case):
    def test_only_in_the_grow_room(self):
        bot = object.__new__(farm.Bot)
        bot.trip_ref = None
        self.assertTrue(bot.learns())
        bot.trip_ref = (1, 2)       # on a trip to the house, the grow room's own door included
        self.assertFalse(bot.learns())
        bot.trip_ref, bot.outside = None, True
        self.assertFalse(bot.learns())

    def test_a_trip_walks_the_built_in_way(self):
        t = None
        for _ in range(4):
            t = spots.stuck((17.7, 18.3), 90, NOW)
            spots.walked([(14.65, 18.3), (20.5, 18.3)], t, 20)
        bot, went = object.__new__(farm.Bot), []

        async def locate(tag=""):
            return None, {}, 0.0, (14.65, 18.3)

        async def walk_to(q, **kw):
            went.append(tuple(round(v, 2) for v in q))
            return True
        bot.locate, bot.walk_to, bot.trip_ref, bot.exactly = locate, walk_to, (14.65, 18.3), True
        with mock.patch.object(farm.time, "time", lambda: NOW):
            asyncio.run(bot.walk_in_room((20.5, 18.3)))
            self.assertEqual(went, [(20.5, 18.3)])
            bot.trip_ref = None
            went.clear()
            asyncio.run(bot.walk_in_room((20.5, 18.3)))
        self.assertGreater(len(went), 1)
        self.assertLess(math.dist(went[-1], (20.5, 18.3)), 0.01)


if __name__ == "__main__":
    unittest.main()
