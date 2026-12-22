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


class TestReadingAcrossAHarvest(unittest.TestCase):
    def test_two_readings_with_a_harvest_in_between(self):
        """17:38: 53% before the harvest and 87% after it read as a table that takes 117 minutes instead of 30."""
        now = time.time()
        s = roomtimes.RoomTimes()
        for t in s.tables.values():
            t.harvests, t.takes = [now - 56 * 60], 30.2 * 60
        s.grown(4, now - 40 * 60, 0.53)
        s.harvested(4, now - 26 * 60)
        s.grown(4, now, 0.87)
        self.assertAlmostEqual(s.grow_time(4) / 60, 30, delta=1)
        self.assertAlmostEqual((s.due_time(4) - now) / 60, 4, delta=1)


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
        """The morning's bag of 12 stacks. The game as measured: ctrl+click fills the first empty slot in view; with none in
        view it swaps, and the stack turns up in the bag's next free slot. `room`: free slots at the end of the safe."""
        start = cv2.imread(SHUFFLE["03808"])  # 12 stacks, the first slot empty
        hole = start[313:370, 1001:1058].copy()
        stack = start[142:199, 944:1001].copy()

        class Bot(farm.Bot):
            def __init__(s):
                s.state, s.clicks, s.scrolls, s.down, s.room, s.fx = start.copy(), 0, 0, False, room, 1.0
                s.safe_full, s.bag_after = False, None

            async def see(s, tag=""):
                return s.state.copy(), {}

            def put(s, x, y, what):
                s.state[y - 28:y + 29, x - 28:x + 29] = what

            def draw(s):
                for c in range(6):
                    s.put(*inventory.safe_cell(8, c), hole if s.down and c < s.room else stack)

            async def click_at(s, x, y, **kw):
                s.clicks += 1
                free = [t for t in inventory.bag_slots(s.state) if t[4] == "empty"]
                s.put(x, y, hole)
                if s.down and s.room:
                    s.room -= 1
                    s.draw()
                else:
                    s.put(free[0][2], free[0][3], stack)

            async def call(s, name, **args):
                if name == "scroll":
                    s.scrolls, s.down = s.scrolls + 1, True
                    s.draw()
                return None, ""

        bot = Bot()
        return bot, asyncio.run(bot.deposit())

    def test_room_further_down(self):
        bot, moved = self.run_deposit(room=50)
        self.assertFalse(bot.safe_full)
        self.assertEqual(bot.bag_after["weed"], [])
        self.assertEqual((moved, bot.clicks), (12, 12))

    def test_room_for_some(self):
        bot, moved = self.run_deposit(room=5)
        self.assertTrue(bot.safe_full)
        self.assertEqual((moved, len(bot.bag_after["weed"])), (5, 7))

    def test_really_full(self):
        bot, moved = self.run_deposit(room=0)
        self.assertTrue(bot.safe_full)
        self.assertEqual((moved, bot.clicks, len(bot.bag_after["weed"])), (0, 1, 12))


if __name__ == "__main__":
    unittest.main()
