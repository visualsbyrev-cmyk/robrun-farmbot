"""Three things that went wrong on 2026-12-21, on that day's screenshots (local fixtures):
the game's error screen went unnoticed for hours, a nightstand with room was called full, and a neighbour's bar was read."""
import asyncio
import glob
import os
import sys
import time
import unittest

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import farm  # noqa: E402
import inventory  # noqa: E402
import roomtimes  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures")
SHUFFLE = {os.path.basename(f)[:5]: f for f in glob.glob(os.path.join(FIX, "fullshuffle", "*.jpg"))}
ERROR = os.path.join(FIX, "errorscreen", "10545_check.jpg")
BANNER = ("03842", "03843", "03844", "03845")


class TestNeighboursBar(unittest.TestCase):
    def times(self, own_age, neighbour_age):
        now = time.time()
        s = roomtimes.RoomTimes()
        for i, t in s.tables.items():
            t.harvests, t.takes = [now - 16000 - 20 * i], 1806.0
        s.tables[2].harvests, s.tables[4].harvests = [now - own_age], [now - neighbour_age]
        return s, now

    def test_empty_bar_right_after_the_neighbours_harvest(self):
        s, now = self.times(16200, 16)
        self.assertEqual(s.neighbours_bar(2, now, 0.0), 4)

    def test_half_grown_neighbour(self):
        s, now = self.times(16200, 903)
        self.assertEqual(s.neighbours_bar(2, now, 0.5), 4)

    def test_its_own_bar_is_believed(self):
        s, now = self.times(903, 915)  # harvested in the same round
        self.assertIsNone(s.neighbours_bar(2, now, 0.5))

    def test_harvested_by_hand(self):
        s, now = self.times(16200, 1500)  # fits no table: the player did it
        self.assertIsNone(s.neighbours_bar(2, now, 0.3))


@unittest.skipUnless(os.path.exists(ERROR), "local fixtures not present")
class TestErrorScreen(unittest.TestCase):
    def test_seen_on_the_error_and_nowhere_else(self):
        self.assertTrue(inventory.error_screen(cv2.imread(ERROR)))
        for f in glob.glob(os.path.join(FIX, "*", "*.jpg")) + glob.glob(os.path.join(FIX, "*", "*.png")):
            img = cv2.imread(f)
            if f != ERROR and img is not None and img.shape[:2] == (804, 1430):
                self.assertFalse(inventory.error_screen(img), f)

    def test_the_bot_stops(self):
        import tempfile

        class Cap:
            def grab_detection_frame(s, size):
                return cv2.imread(ERROR), 1.79

            def client_size(s):
                return 2560, 1440

        with tempfile.TemporaryDirectory() as d:
            bot = farm.Bot(None, d)
            bot.cap = Cap()
            with self.assertRaisesRegex(SystemExit, "lost its connection"):
                asyncio.run(bot.see("_check"))


@unittest.skipUnless(SHUFFLE, "local fixtures not present")
class TestNightstandWithRoom(unittest.TestCase):
    def test_banner(self):
        for k, f in SHUFFLE.items():
            img = cv2.imread(f)
            self.assertEqual(inventory.banner(img), k in BANNER, k)
            if k in BANNER:
                self.assertEqual(inventory.other_items(img), {}, k)
                # an undo click put the free slot of the top row under the banner from 03844 on
                self.assertEqual(inventory.bag_summary(img)["free"], 43 if k < "03844" else 42, k)

    def run_deposit(self, room):
        """The morning's clicks: 12 stacks, every click only swaps. Below there's room for `room` stacks."""
        frames = [cv2.imread(SHUFFLE[f"{n:05d}"]) for n in range(3807, 3819)]
        start = frames[1]
        hole = start[313:370, 1001:1058].copy()  # an empty slot

        class Bot(farm.Bot):
            def __init__(s):
                s.state, s.clicks, s.drags, s.scrolls, s.fx = start, 0, 0, 0, 1.0
                s.safe_full, s.bag_after = False, None

            async def see(s, tag=""):
                return s.state, {}

            def below(s):
                s.state = s.state.copy()
                s.state[598:655, 453:510] = hole if s.drags < room else start[313:370, 453:510]

            async def click_at(s, x, y, **kw):
                s.clicks += 1
                s.state = frames[1 + s.clicks]

            async def drag_to(s, x0, y0, x1, y1, **kw):
                s.drags += 1
                s.state = s.state.copy()
                s.state[y0 - 28:y0 + 29, x0 - 28:x0 + 29] = hole
                s.below()

            async def call(s, name, **args):
                if name == "scroll":
                    s.scrolls += 1
                    s.below()
                return None, ""

        bot = Bot()
        return bot, asyncio.run(bot.deposit())

    def test_room_further_down(self):
        bot, moved = self.run_deposit(room=50)
        self.assertFalse(bot.safe_full)
        self.assertEqual(bot.bag_after["weed"], [])
        self.assertEqual(moved, bot.drags)
        self.assertLessEqual(bot.clicks, 4)

    def test_really_full(self):
        bot, moved = self.run_deposit(room=0)
        self.assertTrue(bot.safe_full)
        self.assertEqual((moved, bot.drags), (0, 0))
        self.assertLessEqual(bot.clicks, 4)
        self.assertGreater(bot.scrolls, 0)


if __name__ == "__main__":
    unittest.main()
