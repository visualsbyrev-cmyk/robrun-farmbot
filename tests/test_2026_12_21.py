"""Three things that went wrong on 2026-12-21, on that day's screenshots (local fixtures):
the game's error screen went unnoticed for hours, a nightstand with room was called full, and a neighbour's bar was read."""
import asyncio
import glob
import os
import sys
import time
import unittest
from unittest import mock

import cv2
import numpy as np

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


MENU = os.path.join(FIX, "startmenu", "01177_watch.jpg")


class Screen:
    """A bot that sees one picture all the time."""

    def __init__(self, img):
        self.img = img

    def grab_detection_frame(self, size):
        return self.img, 1.79

    def client_size(self):
        return 2560, 1440


class TestStartMenu(unittest.TestCase):
    """2026-12-23, 10:08: the game went back to its start menu; the bot walked, turned and pressed E there for two minutes."""

    def bot(self, img):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        bot = farm.Bot(None, d.name)
        bot.cap = Screen(img)
        return bot

    @unittest.skipUnless(os.path.exists(MENU), "local fixtures not present")
    def test_the_bot_stops(self):
        self.assertTrue(inventory.start_menu(cv2.imread(MENU)))
        with self.assertRaises(SystemExit) as e:
            asyncio.run(self.bot(cv2.imread(MENU)).see("_nav"))
        self.assertIn("start menu", str(e.exception))
        for f in glob.glob(os.path.join(FIX, "*", "*.jpg")):
            img = cv2.imread(f)
            if f != MENU and img is not None and img.shape[:2] == (804, 1430):
                self.assertFalse(inventory.start_menu(img), f)

    def test_a_long_time_without_a_minimap(self):
        bot = self.bot(np.full((804, 1430, 3), 90, np.uint8))
        for _ in range(160):  # never had a position: a base the bot can't read, not the menu
            asyncio.run(bot.see("_nav"))
        bot.trail = [(17.0, 15.0)] * 25
        bot.no_map = (0, farm.time.time())
        for _ in range(160):  # many pictures, but not a long time
            asyncio.run(bot.see("_nav"))
        bot.no_map = (bot.no_map[0], farm.time.time() - 200)
        with self.assertRaises(SystemExit):
            asyncio.run(bot.see("_nav"))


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

    def run_deposit(self, stacks, slots=27 * 6, drags=True, stubborn=False, click_helps=True):
        """The morning's bag of 12 stacks and a storage of `slots` slots holding `stacks` stacks (a number, or the slots that
        are taken). The game as measured: ctrl+click fills the first empty slot in view; with none in view, or when the last
        slot of the storage the mouse was on holds something (the middle of the screen when it opens), it swaps, and the stack
        turns up in the bag's next free slot. After a click in the bag the wheel does nothing for the storage any more, until
        a click there (click_helps) or until it's opened again. stubborn: it always swaps."""
        start = cv2.imread(SHUFFLE["03808"])  # 12 stacks, the first slot empty
        hole = start[313:370, 1001:1058].copy()
        stack = start[142:199, 944:1001].copy()
        taken = set(range(stacks)) if isinstance(stacks, int) else set(stacks)

        class Bot(farm.Bot):
            def __init__(s):
                s.state, s.clicks, s.swaps, s.dragged, s.top, s.fx = start.copy(), 0, 0, 0, 0, 1.0
                s.safe_full, s.bag_after, s.wheel, s.open, s.opened = False, None, True, True, 0
                s.mouse = s.slot(*inventory.safe_cell(4, 4))
                s.draw()

            async def see(s, tag=""):
                return s.state.copy() if s.open else s.state * 0, {}

            async def open_safe_here(s):
                assert not s.open, "interact with the safe open: that takes everything out"
                s.open, s.wheel, s.top, s.opened = True, True, 0, s.opened + 1
                s.mouse = s.slot(*inventory.safe_cell(4, 4))
                s.draw()
                return True

            def slot(s, x, y):
                return (s.top + round((y - inventory.BAG_Y0) / inventory.PITCH)) * 6 + round((x - inventory.SAFE_X0) / inventory.PITCH)

            def put(s, x, y, what):
                s.state[y - 28:y + 29, x - 28:x + 29] = what

            def draw(s):
                for r in range(inventory.ROWS):
                    for c in range(6):
                        x, y = inventory.safe_cell(r, c)
                        s.put(x, y, stack if s.slot(x, y) in taken or s.slot(x, y) >= slots else hole)
                s.state[142:655, 792:802] = 45
                if slots > inventory.ROWS * 6:
                    s.state[142 + 513 * s.top * 6 // slots:142 + 513 * (s.top + inventory.ROWS) * 6 // slots, 794:799] = 160

            async def click_at(s, x, y, **kw):
                assert s.open, "a click with the safe closed fires the gun"
                if not kw.get("modifiers"):
                    s.mouse, s.wheel = s.slot(x, y), s.wheel or click_helps
                    return
                s.clicks += 1
                s.wheel = False
                free = [t for t in inventory.bag_slots(s.state) if t[4] == "empty"]
                view = [i for i in range(s.top * 6, min(slots, (s.top + inventory.ROWS) * 6)) if i not in taken]
                s.put(x, y, hole)
                if view and s.mouse not in taken and not stubborn:
                    taken.add(view[0])
                    s.mouse = None  # filling that very slot doesn't matter any more (09:26)
                    s.draw()
                else:
                    s.swaps += 1
                    s.put(free[0][2], free[0][3], stack)

            async def drag_to(s, x0, y0, x1, y1, **kw):
                if drags:
                    assert s.slot(x1, y1) not in taken
                    s.dragged += 1
                    taken.add(s.slot(x1, y1))
                    s.put(x0, y0, hole)
                    s.draw()

            async def call(s, name, **args):
                if name == "press_key" and args["keys"] == "esc":
                    s.open = False
                if name == "scroll" and s.wheel:
                    s.top = max(0, min(slots // 6 - inventory.ROWS, s.top + round(args["down"] * 0.4)))
                    s.mouse = s.slot(args["x"], args["y"])
                    s.draw()
                return None, ""

        bot = Bot()
        with mock.patch("asyncio.sleep", mock.AsyncMock()):
            return bot, asyncio.run(bot.deposit()), taken

    def test_empty_storage(self):
        bot, moved, taken = self.run_deposit(0)
        self.assertEqual((moved, bot.clicks, bot.swaps, bot.dragged, bot.top), (12, 12, 0, 0, 0))

    def test_middle_slot_taken(self):
        """2026-12-22 09:37: 34 stacks in a nightstand with room for 162, and the bot stopped with "storage is full"."""
        for n in (29, 34, 45, 48, 53, 60, 75, 88, 100, 104, 131, 150):
            bot, moved, taken = self.run_deposit(n)
            self.assertFalse(bot.safe_full, n)
            self.assertEqual((moved, bot.clicks, bot.swaps, bot.bag_after["weed"]), (12, 12, 0, []), n)
            self.assertEqual(taken, set(range(n + 12)), n)  # no gaps
            self.assertEqual(bot.opened, 0, n)

    def test_room_in_the_middle(self):
        """Older versions filled the end first: the gap above it is room as well."""
        bot, moved, taken = self.run_deposit([i for i in range(162) if not 70 <= i < 90])
        self.assertEqual((moved, bot.swaps, bot.safe_full), (12, 0, False))
        bot, moved, taken = self.run_deposit([i for i in range(162) if not 70 <= i < 90], stubborn=True)
        self.assertEqual((moved, bot.swaps, bot.safe_full), (12, 2, False))

    def test_the_wheel_stops_working_after_a_click_in_the_bag(self):
        """2026-12-22 14:56: swapped, and then eight scrolls did nothing."""
        for helps in (True, False):
            bot, moved, taken = self.run_deposit([i for i in range(162) if i not in (50, 51, 52) and not 97 <= i < 130], click_helps=helps)
            self.assertEqual((moved, bot.safe_full, bot.bag_after["weed"], bot.opened), (12, False, [], 0 if helps else 1))

    def test_an_info_box_is_no_empty_slot(self):
        img = cv2.imread(os.path.join(FIX, "scrolled", "05445.jpg"))
        if img is None:
            self.skipTest("local fixture")
        self.assertTrue(inventory.safe_cell_empty(img, *inventory.safe_cell(5, 5)))  # flat grey, but it's the box
        self.assertNotIn(inventory.safe_cell(5, 5), inventory.safe_empty_slots(img))
        self.assertEqual(inventory.safe_empty_slot(img), inventory.safe_cell(7, 2))
        self.assertAlmostEqual(inventory.scroll_bar(img)[0], 0.353, places=2)

    def test_small_storage(self):
        bot, moved, taken = self.run_deposit(40, slots=60)
        self.assertEqual((moved, bot.swaps, bot.safe_full), (12, 0, False))

    def test_room_for_some(self):
        bot, moved, taken = self.run_deposit(157)
        self.assertTrue(bot.safe_full)
        self.assertEqual((moved, len(bot.bag_after["weed"])), (5, 7))

    def test_really_full(self):
        bot, moved, taken = self.run_deposit(162)
        self.assertTrue(bot.safe_full)
        self.assertEqual((moved, bot.clicks, len(bot.bag_after["weed"])), (0, 1, 12))

    def test_ctrl_click_never_works(self):
        """It goes on with the mouse: every stack dragged into an empty slot."""
        bot, moved, taken = self.run_deposit(34, stubborn=True)
        self.assertEqual((moved, bot.dragged, bot.swaps, bot.safe_full, bot.bag_after["weed"]), (12, 12, 2, False, []))

    def test_nothing_works(self):
        """With empty slots in view it's never called full: the bot would stop for the night."""
        bot, moved, taken = self.run_deposit(34, stubborn=True, drags=False)
        self.assertEqual((moved, bot.safe_full, len(bot.bag_after["weed"])), (0, False, 12))


if __name__ == "__main__":
    unittest.main()
