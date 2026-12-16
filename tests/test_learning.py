"""The bot learns its walking speed from its own steps (learned.walk_model) and holds W for the right time."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import farm  # noqa: E402
import learned  # noqa: E402


class TestWalkSpeed(unittest.TestCase):
    def setUp(self):
        self._d, self._save = dict(learned._D), learned._save
        learned._save = lambda: None   # never touch the real learned.json
        learned._D.pop("walk_samples", None)

    def tearDown(self):
        learned._D.clear()
        learned._D.update(self._d)
        learned._save = self._save

    def steps(self, ts, v=2.0, slide=0.8):
        for t in ts:
            learned.add_walk_sample(t, slide + v * t)

    def test_needs_enough_varied_steps(self):
        self.steps([0.45] * 20)            # all the same length: can't tell speed from slide
        self.assertIsNone(learned.walk_model())
        self.steps([0.7, 1.0, 1.4])
        v, slide = learned.walk_model()
        self.assertAlmostEqual(v, 2.0, delta=0.01)
        self.assertAlmostEqual(slide, 0.8, delta=0.01)

    def test_walls_and_misreads_dont_skew_it(self):
        self.steps([0.2, 0.3, 0.45, 0.6, 0.8, 1.0, 1.2, 1.5] * 3)
        for t in (0.8, 1.0, 1.1):
            learned.add_walk_sample(t, 0.0)     # walked into a wall
        learned.add_walk_sample(0.45, 40.0)     # mirrored position
        v, slide = learned.walk_model()
        self.assertAlmostEqual(v, 2.0, delta=0.05)
        self.assertAlmostEqual(slide, 0.8, delta=0.05)

    def test_hold_time(self):
        bot = farm.Bot.__new__(farm.Bot)
        self.assertEqual(bot.walk_secs(10), farm.WALK_STEP)  # not learned yet: the old fixed step
        self.assertEqual(bot.walk_secs(2), 0.25)
        self.steps([0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.4] * 2)   # 2 px/s plus 0.8 px of slide
        self.assertAlmostEqual(bot.walk_secs(3.0, tol=1.0), (3.0 - 0.5 - 0.8) / 2.0)
        self.assertEqual(bot.walk_secs(30), farm.MAX_HOLD)      # looks again at least every MAX_HOLD s
        self.assertEqual(bot.walk_secs(0.5), 0.12)              # closer than the slide: a tap


class TestPromptSpot(unittest.TestCase):
    def setUp(self):
        self._d, self._save = dict(learned._D), learned._save
        learned._save = lambda: None
        learned._D.pop("prompt_spots", None)

    def tearDown(self):
        learned._D.clear()
        learned._D.update(self._d)
        learned._save = self._save

    def test_median_spot_and_heading_across_180(self):
        self.assertIsNone(learned.prompt_spot("door3a"))
        for p, h in (((1.0, 2.0), 178.0), ((1.2, 2.1), -178.0), ((1.1, 1.9), 179.0)):
            learned.add_prompt_spot("door3a", p, h)
        x, y, h = learned.prompt_spot("door3a")
        self.assertAlmostEqual(x, 1.1)
        self.assertAlmostEqual(y, 2.0)
        self.assertAlmostEqual(abs(h), 179.7, delta=0.5)  # not 0: headings averaged on the circle


if __name__ == "__main__":
    unittest.main()


class TestFollowPath(unittest.TestCase):
    """follow_path walks a polyline without stopping at each point (fake minimap: the bot moves along
    its aim by speed * hold)."""

    def test_walks_the_yard_in_a_few_long_holds(self):
        import asyncio
        import math
        d, save = dict(learned._D), learned._save
        learned._save = lambda: None
        learned._D["walk_samples"] = [[t, 0.8 + 2.0 * t] for t in (0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.4) * 2]

        class B(farm.Bot):
            def __init__(s):
                s.p, s.h, s.holds = [0.0, 0.0], 0.0, []

            async def locate(s, tag="_nav"):
                return None, {}, s.h, tuple(s.p)

            async def turn(s, dx):
                s.h += dx / farm.COUNTS_PER_DEG

            async def walk(s, secs=0.45, stuck_check=False):
                s.holds.append(secs)
                dist = 0.8 + 2.0 * secs
                s.p[0] += dist * math.sin(math.radians(s.h))
                s.p[1] += dist * math.cos(math.radians(s.h))

            def in_room(s, p):
                return False

        try:
            b = B()
            path = [(0, 2 * k) for k in range(1, 16)]  # 30 px north, a point every 2 px
            self.assertTrue(asyncio.run(b.follow_path(path)))
            self.assertLessEqual(len(b.holds), 14)  # stop-and-go at every point would be 15+ steps
            self.assertLess(math.hypot(b.p[0] - 0, b.p[1] - 30), 1.2)
        finally:
            learned._D.clear()
            learned._D.update(d)
            learned._save = save
