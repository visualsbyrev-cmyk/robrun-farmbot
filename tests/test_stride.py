"""Walking in one go: W stays down while the bot looks and steers. Here the pretend player really moves while time goes by
(speeding up, coasting on after W is let go), pictures are old by the time they're read, and WindowPilot does one thing at a
time. The house trip and whole nights run in it too (Moving, used by both)."""
import asyncio
import contextlib
import io
import math
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import basemap  # noqa: E402
import farm  # noqa: E402
import hands  # noqa: E402
import learned  # noqa: E402
from tests import test_farm_night, test_house_trip  # noqa: E402
from tests.test_farm_night import MIN, Night, NightBot  # noqa: E402

YIELD = asyncio.sleep
OLD = 0.08                  # s a picture lags behind: a turn sent just before it isn't in it yet (2026-12-22)
LOOK, PLANTS = 0.13, 0.19   # s a look takes, and finding plants in it on top (measured on 2026-12-21)


class Moving:
    """For a World: the player moves while the clock runs. Mixed into Night, or into World with a clock of its own."""
    SPEED, SLOW = 3.7, 0.11   # px/s, and how quickly the speed follows the key (s)
    FASTER = 1.5              # with the run key as well (measured 2026-12-23)
    down, speed, looks, w_time, ways, handed = False, 0.0, 0, 0.0, 0, 0
    running, ran = False, 0.0  # the run key is down; px run so far

    def was(self, ago):
        """(heading, position) that long ago."""
        self.past = [x for x in getattr(self, "past", []) if x[0] > self.t - 1]
        return next(((h, p) for t, h, p in reversed(self.past) if t <= self.t - ago + 1e-9), (self.h, self.pos))

    def go(self, secs):
        while secs > 1e-9:
            self.past = getattr(self, "past", [])
            self.past.append((self.t, self.h, self.pos))
            dt = min(0.02, secs)
            secs -= dt
            self.t += dt
            self.w_time += dt * self.down
            self.speed += (self.SPEED * (self.FASTER if self.running else 1) * self.down - self.speed) * (1 - math.exp(-dt / self.SLOW))
            self.rest = getattr(self, "rest", 0.0) + self.speed * dt
            if self.rest >= 0.05:
                n = int(self.rest / 0.05)
                self.rest -= n * 0.05
                was = self.pos
                self.move(n * 0.05 + 1e-6, 0)
                self.walked = getattr(self, "walked", 0.0) + math.dist(was, self.pos)
                self.ran += math.dist(was, self.pos) * self.running


class FakeHands:
    def __init__(self, w):
        self.w = w

    def turn(self, dx):
        self.w.handed += 1
        self.w.h = (self.w.h + dx / farm.COUNTS_PER_DEG + 180) % 360 - 180
        return True

    def let_go(self, name):
        if name == farm.KEYMAP["run"]:
            self.w.running = False
        else:
            self.w.down = False
        return True


class Walks:
    """For a pretend Bot (its world is self.w, a Moving one): keys, looks and holds that take their time."""
    cap, one = True, None
    sens = 1.0
    last_heading = last_pos = None

    @property
    def hands(self):
        return FakeHands(self.w)

    @hands.setter
    def hands(self, _):
        pass

    async def keys(self, a):
        """WindowPilot's hold_key."""
        w = self.w
        if hasattr(w, "stir"):
            w.stir()
        self.stepped = w.t
        if self.one is None:
            self.one = asyncio.Lock()
        async with self.one:
            w.go(0.02)
            if a["keys"] not in ("w", "run+w"):
                w.move(getattr(w, "moved_by", lambda s: 0.5 + 2.45 * s)(a["seconds"]) * w.rng.uniform(.85, 1.1), {"s": 180, "a": -90, "d": 90}[a["keys"]])
                w.go(a["seconds"] + 0.08)
                return
            w.down, w.running, until = True, a["keys"] == "run+w", w.t + a["seconds"]
            w.ways += 1
            while w.t < until - 1e-9:
                t = w.t
                for _ in range(4):
                    await YIELD(0)
                if w.t == t:  # nobody's looking meanwhile
                    w.go(min(0.02, until - w.t))
            w.down = w.running = False
            w.go(0.06)

    async def glance(self):
        w = self.w
        now = w.h, w.pos
        w.h, w.pos = w.was(OLD)
        _, _, h, p = await self.reading_now()
        w.h, w.pos = now
        self.n += 1
        w.looks += 1
        w.go(LOOK)
        await YIELD(0)
        if self.trip_ref is not None:
            self.trip_ref = p
        return "img", h, learned.body(p, h)

    async def reading_now(self):
        w, a = self.w, math.radians(self.w.h - self.w.d)
        n = w.noise
        p = (w.pos[0] - basemap.BEHIND * math.sin(a) + w.rng.uniform(-n, n), w.pos[1] - basemap.BEHIND * math.cos(a) + w.rng.uniform(-n, n))
        return "img", {}, w.h + w.rng.uniform(-2, 2), learned.to_map(p, w.d)

    async def read_position(self, tag="_nav"):
        self.w.looks += 1
        self.w.go(LOOK)
        return await self.reading_now()

    async def walk(self, secs=farm.WALK_STEP, stuck_check=False):
        await self.call("hold_key", keys="w", seconds=secs)


class House(Moving, test_house_trip.World):
    t = 0.0


class HouseBot(Walks, test_house_trip.Bot):
    async def call(self, name, **a):
        if name == "hold_key":
            self.steps += 1
            return await self.keys(a), ""
        return await super().call(name, **a)


class MovingNight(Moving, Night):
    pass


class MovingNightBot(Walks, NightBot):
    def __init__(self, *a):
        super().__init__(*a)
        self.cap = mock.Mock(grab_detection_frame=lambda size: None)  # (its pictures come from see() below)

    async def see(self, tag="", **kw):
        self.w.go(LOOK + PLANTS - 0.12)
        return await super().see(tag)

    async def call(self, name, **a):
        if name == "hold_key":
            return await self.keys(a), ""
        return await super().call(name, **a)


class TestOneGo(test_house_trip.TestHouseTrip):
    """The trip to the house, walked in one go: the same rules about doors, and all the tests of the careful way too."""

    def setUp(self):
        super().setUp()
        clock = mock.Mock(time=lambda: self.w.t, perf_counter=lambda: self.w.t, strftime=lambda *a: "")
        for p in (mock.patch.object(test_house_trip, "World", House), mock.patch.object(test_house_trip, "Bot", HouseBot),
                  mock.patch.object(farm, "time", clock)):
            p.start()
            self.addCleanup(p.stop)

    def between(self, a, b, d=70, seed=1, go=True, noise=0.2):
        """Walk from a to b in the grow room (building coordinates)."""
        self.w = w = House(d, a, seed=seed, noise=noise)
        learned._D.clear()
        learned._D.update({"base_dir": d % 360, "angle_samples": [d % 180] * 20})
        bot, out = HouseBot(w), io.StringIO()
        bot.exactly = True
        with contextlib.redirect_stdout(out), mock.patch.object(farm, "STRIDE", go):
            ok = asyncio.run(bot.walk_in_room(learned.to_map(b, d), tol=0.8, max_steps=20))
        self.said = out.getvalue()
        return ok, w, bot

    def test_a_straight_walk_is_one_hold(self):
        for seed in range(12):
            ok, w, _ = self.between((12.4, 18.3), (20.8, 18.3), d=30 * seed, seed=seed)
            self.assertTrue(ok)
            self.assertLessEqual(w.ways, 2, "W went down more than twice")
            self.assertLess(math.dist(w.pos, (20.8, 18.3)), 0.9)

    def test_round_the_tables_without_stopping(self):
        for seed in range(12):
            ok, w, _ = self.between((16.3, 20.4), (16.3, 14.4), d=30 * seed, seed=seed)
            self.assertTrue(ok, self.said)
            self.assertLessEqual(w.ways, 4, self.said)
            self.assertGreater(w.handed, 1)  # steered on the way
            self.assertLess(math.dist(w.pos, (16.3, 14.4)), 0.95)

    def test_much_quicker_than_step_by_step(self):
        took = {}
        for go in (False, True):
            took[go] = 0.0
            with mock.patch(__name__ + ".LOOK", LOOK if go else LOOK + PLANTS):  # it used to look for plants every time
                for seed in range(10):
                    spots = [q for i in range(6) for q in basemap.stands(i)]
                    a, b = spots[seed], spots[(seed * 5 + 4) % len(spots)]
                    ok, w, _ = self.between(a, b, seed=seed, go=go)
                    self.assertTrue(ok)
                    took[go] += w.t
        self.assertLess(took[True], 0.65 * took[False], took)

    def test_runs_straight_stretches(self):
        """Quicker, and it still ends up in the right place, walking."""
        took = {}
        for run in (False, True):
            took[run] = 0.0
            for seed in range(12):
                with mock.patch.object(farm, "RUN", run):
                    ok, w, bot = self.between((12.4, 18.3), (20.8, 18.3), d=30 * seed, seed=seed)
                self.assertTrue(ok, self.said)
                self.assertLess(math.dist(w.pos, (20.8, 18.3)), 0.9)
                self.assertNotIn("blocked", self.said)
                self.assertGreater(w.ran, 4) if run else self.assertEqual(w.ran, 0)
                self.assertFalse(w.running)
                took[run] += w.t
        self.assertLess(took[True], 0.88 * took[False], took)

    def test_no_waiting_once_its_there(self):
        """2026-12-23: with a walking speed learned too low, W's time wasn't up yet for half a second after every walk."""
        with mock.patch.object(learned, "walk_model", return_value=(3.0, 0.25)), mock.patch.object(farm, "RUN", False):
            ok, w, bot = self.between((12.4, 18.3), (20.8, 18.3))
            self.assertTrue(ok)
            self.assertAlmostEqual(bot.pace, w.SPEED, delta=0.35)
            slow = w.t
            with mock.patch.object(farm.Bot, "pace", bot.pace):
                ok, w, _ = self.between((12.4, 18.3), (20.8, 18.3))
            self.assertTrue(ok)
            self.assertLess(w.t, slow - 0.3)

    def test_walks_round_corners_and_short_ways(self):
        for seed in range(12):
            ok, w, _ = self.between((16.3, 20.4), (16.3, 14.4), d=30 * seed, seed=seed)
            self.assertTrue(ok, self.said)
            corner = w.ran
            ok, w, _ = self.between((16.3, 18.3), (18.9, 18.3), d=30 * seed, seed=seed)
            self.assertTrue(ok, self.said)
            self.assertEqual((corner, w.ran), (0, 0))

    def test_a_run_doesnt_change_the_walking_speed_it_learns(self):
        with mock.patch.object(learned, "add_walk_sample") as add:
            self.between((12.4, 18.3), (20.8, 18.3))
            self.assertTrue(all(c.args[1] < 3 for c in add.call_args_list), add.call_args_list)

    def test_faster_or_slower_player_and_wild_readings(self):
        for speed in (2.4, 5.5):
            with mock.patch.object(House, "SPEED", speed):
                for seed in range(8):
                    ok, w, _ = self.between((12.4, 18.3), (16.3, 14.4), seed=seed, noise=0.35)
                    self.assertTrue(ok, (speed, seed, self.said))
                    self.assertLess(math.dist(w.pos, (16.3, 14.4)), 1.3, (speed, seed))

    def test_lets_go_when_something_is_in_the_way(self):
        box = [((17.6, 17.2), (17.6, 19.2)), ((18.0, 17.2), (18.0, 19.2))]
        with mock.patch.object(test_house_trip, "WALLS", test_house_trip.WALLS + box):
            ok, w, bot = self.between((15.0, 18.3), (20.8, 18.3))
        self.assertIn("blocked", self.said)
        self.assertFalse(w.down)

    def test_pause_lets_go(self):
        self.addCleanup(farm.hotkey.paused.clear)

        class PauseHere(HouseBot):
            async def glance(self):
                r = await super().glance()
                farm.hotkey.paused.set()
                return r
        self.w = w = House(0, (12.4, 18.3))
        learned._D.clear()
        learned._D.update({"base_dir": 0})
        how, _ = asyncio.run(PauseHere(w).stride([(20.8, 18.3)], (12.4, 18.3), w.h))
        self.assertEqual(how, "look")
        self.assertFalse(w.down)
        self.assertLess(w.w_time, 0.5)

    def test_w_is_let_go_when_the_bot_stops_on_the_way(self):
        class Lost(HouseBot):
            async def glance(self):
                raise SystemExit("The game lost its connection")
        self.w = w = House(0, (12.4, 18.3))
        with self.assertRaises(SystemExit):
            asyncio.run(Lost(w).stride([(20.8, 18.3)], (12.4, 18.3), w.h))
        self.assertFalse(w.down)
        self.assertLess(w.w_time, 0.5)

    def test_wrong_readings_on_the_way(self):
        """The map read upside down now and then (it happens when N isn't on the compass): no swerving."""
        class Upside(HouseBot):
            async def glance(self):
                img, h, p = await super().glance()
                return (img, h + 180, (-p[0], -p[1])) if self.w.rng.random() < 0.3 else (img, h, p)
        for seed in range(12):
            with mock.patch(__name__ + ".HouseBot", Upside):
                ok, w, _ = self.between((12.4, 18.3), (16.3, 14.4), d=30 * seed, seed=seed)
            self.assertTrue(ok, self.said)
            self.assertLess(math.dist(w.pos, (16.3, 14.4)), 1.0)
            self.assertLess(w.t, 6)

    def test_never_walks_on_blind(self):
        class Blind(HouseBot):
            async def glance(self):
                await super().glance()
        self.w = w = House(0, (12.4, 18.3))
        how, _ = asyncio.run(Blind(w).stride([(20.8, 18.3)], (12.4, 18.3), w.h))
        self.assertEqual(how, "look")
        self.assertLess(w.w_time, 1.2)

    def test_doorways_stay_step_by_step(self):
        bot = HouseBot(House(0, (12.4, 18.3)))
        bot.stride = mock.Mock(side_effect=AssertionError("no stride through a door"))
        self.w = bot.w
        learned._D.clear()
        learned._D.update({"base_dir": 0})
        asyncio.run(bot.walk_to((14.0, 18.3), line=((12.4, 18.3), (14.0, 18.3))))
        asyncio.run(bot.walk_to((13.0, 18.3), fine=True))


class TestNightInOneGo(test_farm_night.TestNight):
    """Whole nights, walked in one go."""

    def setUp(self):
        for p in (mock.patch.object(test_farm_night, "Night", MovingNight), mock.patch.object(test_farm_night, "NightBot", MovingNightBot)):
            p.start()
            self.addCleanup(p.stop)

    def test_things_that_stick_out_at_the_table_ends(self):
        """2026-12-22 07:51: stuck three times on the way from the storage to table 4 (12 times in this night before)."""
        w = self.night(MovingNight(294, (17.6, 15.4), grow=44.6 * MIN, seed=3, hours=5, mixed=0.3, props=True), picks=("fan", "pump"))
        self.assertEqual(self.why, "morning", self.said[-3000:])
        self.assertLess(self.said.count("nav: blocked"), 4)
        self.assertGreater(len(w.harvests), 70)


class TestWalkSamples(unittest.TestCase):
    def test_short_steps_dont_push_out_the_long_ones(self):
        with mock.patch.dict(learned._D, {"walk_samples": []}), mock.patch.object(learned, "_save"):
            for k in range(40):
                learned.add_walk_sample(1.0 + k % 5 / 5, 0.3 + 3.8 * (1.0 + k % 5 / 5))
            for _ in range(500):
                learned.add_walk_sample(0.25, 1.2)
            self.assertAlmostEqual(learned.walk_model()[0], 3.8, delta=0.1)
            self.assertLessEqual(len(learned._D["walk_samples"]), 300)


class TestHands(unittest.TestCase):
    def test_nothing_is_sent_unless_the_game_is_in_front(self):
        h = hands.Hands(12)
        with mock.patch.object(h, "_send") as send, mock.patch.object(h, "ready", return_value=False):
            self.assertFalse(h.turn(50))
            self.assertFalse(h.let_go("w"))
            send.assert_not_called()

    def test_on_top_before_a_click(self):
        """2026-12-23: the app's window lay over the game, and the mouse wheel went to the app."""
        TOPMOST = 0x8
        for windows, raised in (([], False), ([(5, True, TOPMOST), (6, False, 0)], False), ([(5, True, TOPMOST), (7, True, 0)], True)):
            h = hands.Hands(12)
            chain = [12] + [w for w, _, _ in windows]
            seen, style = {w: v for w, v, _ in windows}, {w: s for w, _, s in windows}
            h.user32 = mock.Mock(GetWindow=lambda w, _: chain[chain.index(w) + 1] if chain.index(w) + 1 < len(chain) else None,
                                 IsWindowVisible=seen.get, GetWindowLongW=lambda w, _: style[w])
            with mock.patch.object(h, "ready", return_value=True):
                self.assertEqual(h.on_top(), raised, windows)
            self.assertEqual(h.user32.SetWindowPos.call_count, int(raised))
            h.user32.SetWindowPos.reset_mock()
            with mock.patch.object(h, "ready", return_value=False):  # not the window being played: leave it alone
                self.assertFalse(h.on_top())
            h.user32.SetWindowPos.assert_not_called()

    def test_keys(self):
        self.assertEqual(hands.key_code("w"), 0x57)
        self.assertEqual(hands.key_code("up"), 0x26)
        self.assertIsNone(hands.key_code("no such key"))


if __name__ == "__main__":
    unittest.main()
