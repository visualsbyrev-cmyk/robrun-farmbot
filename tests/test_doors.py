"""Storage trips through doors (farm.Bot.cross_door / storage_trip) against a fake game.

The player's rule: every door the bot opens must be closed right after it passes (raiders can steal from
any room left open), and the bot may only move on once it has SEEN the door shut. The fake game here has
a door that flips when the interact key is pressed, a prompt that can lag a few frames behind, presses
that sometimes don't register, and doors someone else left open. Prompt frames are built from the real
text templates, so prompt.read() is exercised as in the game.
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import farm  # noqa: E402
import hotkey  # noqa: E402
import prompt  # noqa: E402


def frame(head=None, btn=None):
    img = np.full((804, 1430, 3), 45, np.uint8)
    for word, words, (x, y) in ((head, prompt.HEADERS, prompt.HEAD_AT), (btn, prompt.BUTTONS, prompt.BTN_AT)):
        if word:
            t = words[word]
            img[y:y + t.shape[0], x:x + t.shape[1]] = t[:, :, None]
    return img


SHUT, OPEN, NOTHING = frame("door", "open"), frame("door", "close"), frame()


class Game:
    """One door. `lag`: frames the prompt keeps showing the old state after a flip. `deaf`: presses
    that do nothing. `visible`: callable(bot) -> is the prompt in view now."""

    def __init__(self, shut=True, lag=0, deaf=0, visible=None):
        self.shut, self.lag, self.deaf = shut, lag, deaf
        self.visible = visible or (lambda: True)
        self.shown = shut
        self.pending = 0
        self.presses = 0
        self.log = []

    def press(self):
        self.presses += 1
        if self.deaf:
            self.deaf -= 1
            self.log.append("press (missed)")
            return
        self.shut = not self.shut
        self.pending = self.lag
        self.log.append("press -> " + ("shut" if self.shut else "open"))

    def look(self):
        if self.pending:
            self.pending -= 1
        else:
            self.shown = self.shut
        if not self.visible():
            return NOTHING
        return SHUT if self.shown else OPEN


class FakeBot(farm.Bot):
    DOOR_WAIT = 0.5
    PROMPT_SETTLE = 0.0

    def __init__(self, game, walk_ok=True):
        self.game, self.walk_ok = game, walk_ok
        self.trip_ref, self.storage_full = None, set()
        self.safe_full, self.bag_after = False, None
        self.walked_to, self.events = [], []
        self.pos = (0.0, 0.0)

    async def see(self, tag=""):
        return self.game.look(), {}

    async def call(self, name, **args):
        if name == "press_key" and args.get("keys") == "interact":
            self.game.press()
            self.events.append("E")
        return None, ""

    async def face(self, bearing):
        self.events.append(f"face {bearing:.0f}")
        return None, None, 0.0, (0.0, 0.0)

    async def walk(self, secs=0.45, stuck_check=False):
        pass

    async def walk_to(self, target, tol=1.2, max_steps=30, to_safe=False, fine=False, line=None):
        self.walked_to.append(tuple(target))
        self.events.append(f"walk {target[0]:.0f},{target[1]:.0f}")
        ok = self.walk_ok(target) if callable(self.walk_ok) else self.walk_ok
        if ok:
            self.pos = tuple(target)
        return ok

    async def locate(self, tag="_nav"):
        return None, {}, 0.0, self.pos

    async def follow_path(self, pts, tol=1.2, max_steps=60):
        for q in pts:
            await self.walk_to(q)
        return True

    async def level_camera(self):
        pass

    async def face_heading(self, target_deg, tries=8):
        return True

    async def tilt(self, dy, duration=0.0):
        pass

    async def return_home(self):
        return True


DOOR = {"a": [-1.9, 11.3, -34.5], "b": [-4.8, 13.9, 103.1]}


def run(coro):
    return asyncio.run(coro)


class NoLearning(unittest.TestCase):
    """Keep the tests away from the real learned.json: prompt spots go to self.spots, none are known."""

    def setUp(self):
        hotkey.door_open.clear()
        hotkey.stopping.clear()
        self.spots, self.known = {}, {}
        self._orig = (farm.learned.add_prompt_spot, farm.learned.prompt_spot)
        farm.learned.add_prompt_spot = lambda k, p, h: self.spots.setdefault(k, []).append((p, h))
        farm.learned.prompt_spot = lambda k: self.known.get(k)

    def tearDown(self):
        farm.learned.add_prompt_spot, farm.learned.prompt_spot = self._orig
        hotkey.door_open.clear()
        hotkey.stopping.clear()


class TestCrossDoor(NoLearning):
    def test_normal_crossing_opens_passes_closes(self):
        g = Game()
        bot = FakeBot(g)
        run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 2)
        self.assertFalse(hotkey.door_open.is_set())
        # opened from side a, walked to side b, closed facing b's way
        self.assertEqual(bot.walked_to, [tuple(DOOR["a"][:2]), tuple(DOOR["b"][:2])])
        self.assertLess(bot.events.index("E"), bot.events.index("walk -5,14"))

    def test_backwards_crossing_uses_the_other_side(self):
        g = Game()
        bot = FakeBot(g)
        run(bot.cross_door(DOOR, forward=False))
        self.assertTrue(g.shut)
        self.assertEqual(bot.walked_to, [tuple(DOOR["b"][:2]), tuple(DOOR["a"][:2])])

    def test_lagging_prompt_never_double_presses(self):
        g = Game(lag=3)  # the prompt shows the old state for 3 more frames after each flip
        bot = FakeBot(g)
        bot.DOOR_WAIT = farm.Bot.DOOR_WAIT  # as in the real bot: on a busy PC half a second is only a look or two
        run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 2, g.log)

    def test_a_frozen_server(self):
        """2026-12-24: it answers one press late. Longer than DOOR_WAIT, and the bot has pressed again by then: both are
        answered in a row, and in between the door looked shut for a moment while it ended up open."""
        class Slow(Game):
            def __init__(self, late, which):
                super().__init__()
                self.t, self.late, self.which, self.queue = 0.0, late, which, []

            def press(self):
                self.presses += 1
                at = self.t + (self.late if self.presses == self.which else 0.15)
                self.queue.append(max([at] + [q + 0.02 for q in self.queue]))

            def look(self):
                self.t += 0.12
                while self.queue and self.queue[0] <= self.t:
                    self.queue.pop(0)
                    self.shut = not self.shut
                return SHUT if self.shut else OPEN

        for which in (1, 2):  # while opening, while closing
            for late in [0.5, 2.9, 10.0] + [3 + k / 20 for k in range(25)]:
                g = Slow(late, which)
                bot = FakeBot(g)
                bot.DOOR_WAIT = farm.Bot.DOOR_WAIT

                async def sleep(s=0):
                    g.t += s
                with mock.patch.object(farm.asyncio, "sleep", sleep), \
                        mock.patch.object(farm, "time", mock.Mock(time=lambda: g.t, perf_counter=lambda: g.t)):
                    run(bot.cross_door(DOOR))
                for _ in range(100):
                    g.look()  # whatever the server still had to answer
                self.assertTrue(g.shut, (which, late, g.presses))
                self.assertFalse(hotkey.door_open.is_set())

    def test_missed_press_is_repeated_only_after_reading_it_still_shut(self):
        g = Game(deaf=1)
        bot = FakeBot(g)
        run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 3, g.log)  # missed, open, close

    def test_door_left_open_by_someone_gets_closed_behind_us(self):
        g = Game(shut=False)
        bot = FakeBot(g)
        run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 1)  # no press to open it, one to close it

    def test_prompt_out_of_view_for_a_while_on_the_far_side(self):
        g = Game()
        bot = FakeBot(g)
        looks = {"n": 0}

        def visible():
            looks["n"] += 1
            # visible while opening; then hidden for the first 6 looks on the far side
            return g.presses == 0 or looks["n"] > 12

        g.visible = visible
        run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertFalse(hotkey.door_open.is_set())

    def test_never_walks_away_without_seeing_it_shut(self):
        g = Game()
        bot = FakeBot(g)

        def visible():
            return g.presses <= 1  # seen while opening; gone once it pressed to close on the far side

        g.visible = visible
        with self.assertRaises(SystemExit) as cm:
            run(self._cross_short(bot))
        self.assertIn("might still be OPEN", str(cm.exception))
        self.assertEqual(bot.walked_to[-1], tuple(DOOR["b"][:2]))  # it stayed at the door

    async def _cross_short(self, bot):
        orig = bot.ensure_shut

        async def quick(facings, minutes=3.0, key=None, spot=None):
            return await orig(facings, minutes=0.01, key=key, spot=spot)

        bot.ensure_shut = quick
        await bot.cross_door(DOOR)

    def test_blocked_doorway_closes_it_again_from_this_side(self):
        g = Game()
        bot = FakeBot(g, walk_ok=lambda t: tuple(t) != tuple(DOOR["b"][:2]))
        with self.assertRaises(farm.DoorError):
            run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertFalse(hotkey.door_open.is_set())

    def test_door_that_wont_open_is_left_shut(self):
        g = Game(deaf=99)
        bot = FakeBot(g)
        with self.assertRaises(farm.DoorError):
            run(bot.cross_door(DOOR))
        self.assertTrue(g.shut)
        self.assertNotIn(tuple(DOOR["b"][:2]), bot.walked_to)  # never went through

    def test_prompt_spots_are_learned_and_used(self):
        g = Game()
        bot = FakeBot(g)
        run(bot.cross_door(DOOR, key="door3"))
        self.assertEqual(sorted(self.spots), ["door3a", "door3b"])  # where each prompt showed, both sides
        # next time: straight to the learned spots (a: open side, b: far side), facing the learned way
        self.known = {"door3a": (-1.0, 10.0, -30.0), "door3b": (-5.5, 14.5, 110.0)}
        bot2 = FakeBot(Game())
        run(bot2.cross_door(DOOR, key="door3"))
        # learned open spot, then through on the player's own line (a -> b), then the learned close spot
        self.assertEqual(bot2.walked_to, [(-1.0, 10.0), (-1.9, 11.3), (-4.8, 13.9), (-5.5, 14.5)])
        self.assertEqual(bot2.events[1], "face -30")
        # the other way round: open from b's spot, close at a's
        bot3 = FakeBot(Game())
        run(bot3.cross_door(DOOR, forward=False, key="door3"))
        self.assertEqual(bot3.walked_to, [(-5.5, 14.5), (-4.8, 13.9), (-1.9, 11.3), (-1.0, 10.0)])

    def test_no_new_door_while_stopping(self):
        g = Game()
        bot = FakeBot(g)
        hotkey.stopping.set()
        with self.assertRaises(SystemExit):
            run(bot.cross_door(DOOR))
        self.assertEqual(g.presses, 0)


class TestStorageTrip(NoLearning):
    def route(self):
        return [{"walk": [10, -5]}, {"door": DOOR}, {"walk": [-6, 16]},
                {"safe": {"kind": "small_safe", "pos": [-11, 10], "facing": 80}},
                {"safe": {"kind": "medium_safe", "pos": [-10, 8], "facing": 40}}]

    def trip(self, results, route=None):
        g = Game()
        bot = FakeBot(g)
        got = list(results)
        visited = []

        async def store_at(sf, key=None):
            visited.append(sf["kind"])
            return got.pop(0)

        bot.store_at = store_at
        old = farm.learned.storage_route
        farm.learned.storage_route = lambda: route or self.route()
        try:
            ok = run(bot.storage_trip())
        finally:
            farm.learned.storage_route = old
        return ok, bot, g, visited

    def test_first_safe_has_room(self):
        ok, bot, g, visited = self.trip(["empty"])
        self.assertTrue(ok)
        self.assertEqual(visited, ["small_safe"])
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 4)  # out: open + close, back: open + close
        # back from where it is: through the door b -> a, then the first walk point
        self.assertEqual(bot.walked_to[-3:], [tuple(DOOR["b"][:2]), tuple(DOOR["a"][:2]), (10, -5)])
        self.assertTrue(bot.safe_full)  # the main safe is still full: no downtime trips to it

    def test_stuck_inside_the_house_finds_its_way_home(self):
        """2026-12-16: the bot got through the front door but didn't count it, closed it and tried to walk
        back to the yard through the wall. go_home() works out which doors are between it and home."""
        g = Game()
        bot = FakeBot(g)
        bot.pos = (-5.0, 14.2)  # just inside, door shut behind it
        old = farm.learned.storage_route
        farm.learned.storage_route = self.route
        try:
            self.assertTrue(run(bot.go_home()))
        finally:
            farm.learned.storage_route = old
        self.assertEqual(bot.walked_to, [tuple(DOOR["b"][:2]), tuple(DOOR["a"][:2]), (10, -5)])
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 2)

    def go_home(self, bot):
        old = farm.learned.storage_route
        farm.learned.storage_route = self.route
        try:
            return run(bot.go_home())
        finally:
            farm.learned.storage_route = old

    def test_by_the_door_read_as_outside_but_really_inside(self):
        g = Game()
        bot = FakeBot(g)
        bot.pos = (-2.4, 11.9)  # nearer the outside spot, but it's inside (seen 2026-12-16)
        self.assertTrue(self.go_home(bot))
        # back out through the door (no other door on this route, so then straight home)
        self.assertEqual(bot.walked_to, [tuple(DOOR["b"][:2]), tuple(DOOR["a"][:2])])
        self.assertTrue(g.shut)
        self.assertEqual(g.presses, 2)

    def test_by_the_door_really_outside(self):
        g = Game(visible=lambda: False)  # from outside, facing the inside way: no door prompt in view
        bot = FakeBot(g, walk_ok=lambda t: tuple(t) != tuple(DOOR["b"][:2]))  # can't walk into the house
        bot.pos = (-1.5, 11.0)
        self.assertTrue(self.go_home(bot))
        self.assertEqual(g.presses, 0)          # nothing pressed
        self.assertEqual(bot.walked_to, [tuple(DOOR["b"][:2])])  # only the try, then straight home
        self.assertFalse(hotkey.door_open.is_set())

    def test_in_the_yard_no_door_to_cross(self):
        bot = FakeBot(Game())
        bot.pos = (9.0, -4.0)
        old = farm.learned.storage_route
        farm.learned.storage_route = self.route
        try:
            self.assertTrue(run(bot.go_home()))
        finally:
            farm.learned.storage_route = old
        self.assertEqual(bot.walked_to, [])  # straight back (return_home), no door

    def test_full_safe_moves_on_and_is_skipped_next_time(self):
        ok, bot, g, visited = self.trip(["full", "empty"])
        self.assertTrue(ok)
        self.assertEqual(visited, ["small_safe", "medium_safe"])
        self.assertEqual(bot.storage_full, {3})

    def test_all_full(self):
        ok, bot, g, visited = self.trip(["full", "full"])
        self.assertFalse(ok)
        self.assertTrue(g.shut)


if __name__ == "__main__":
    unittest.main()


class TestFullBagRule(NoLearning):
    """Player's rule: the house (storage safes) only with a FULL bag, never every few harvests."""

    def setUp(self):
        super().setUp()
        self._o2 = (farm.learned.add_safe, farm.learned.storage_route)
        farm.learned.add_safe = lambda *a: None
        farm.learned.storage_route = lambda: [{"safe": {"kind": "large_safe", "pos": [0, 0], "facing": 0}}]

    def tearDown(self):
        farm.learned.add_safe, farm.learned.storage_route = self._o2
        super().tearDown()

    def bot(self, free_after):
        class B(farm.Bot):
            def __init__(s):
                s.trail, s.h_ref, s.main_full_since, s.safe_full, s.bag_after, s.min_free = [], 0, None, False, None, 10
                s.trips, s.main_visits = 0, 0

            async def goto_safe(s):
                s.main_visits += 1
                return True

            async def deposit(s):  # the main safe is full: nothing goes in
                s.safe_full, s.bag_after = True, {"free": free_after, "weed": [(858, 170)]}
                return 0

            async def storage_trip(s, first_door_only=False):
                s.trips += 1
                return True
        return B()

    def test_grow_room_only_keeps_route_but_never_leaves(self):
        for free in (0, 8):
            b = self.bot(free_after=free)
            b.grow_room_only = True
            self.assertEqual(b.storage_route(), [])
            for _ in range(2):  # each time it looks whether the storage got emptied in the meantime
                if free:
                    self.assertTrue(run(b.bank()))  # the bag has room: farm on
                else:
                    with self.assertRaisesRegex(SystemExit, "grow room storage and your bag are full"):
                        run(b.bank())
            self.assertEqual((b.main_visits, b.trips), (2, 0))
            b.grow_room_only = False
            self.assertTrue(b.storage_route())

    def test_main_safe_full_but_bag_not_full_keeps_farming(self):
        b = self.bot(free_after=8)
        self.assertTrue(run(b.bank()))
        self.assertEqual(b.trips, 0)
        self.assertIsNotNone(b.main_full_since)

    def test_full_bag_goes_to_the_house_and_skips_the_full_main_safe(self):
        b = self.bot(free_after=1)
        self.assertTrue(run(b.bank()))
        self.assertEqual((b.main_visits, b.trips), (1, 1))
        self.assertTrue(run(b.bank()))  # next full bag: straight to the house
        self.assertEqual((b.main_visits, b.trips), (1, 2))
