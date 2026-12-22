"""Deposits move ONLY weed. Real screenshots from 2026-12-16 (local fixtures): a safe in the house was full,
so the game's ctrl+click swapped one of the safe's items (a 2x2 safe box) into the bag to make room for
the weed. The bot must notice, undo it (weed back out, their item back in) and call the safe full."""
import asyncio
import os
import sys
import unittest

import cv2

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import farm  # noqa: E402
import inventory  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "swap")
HAVE = os.path.exists(os.path.join(FIX, "before.jpg"))


@unittest.skipUnless(HAVE, "local fixtures (tests/fixtures/swap) not present")
class TestWeedOnly(unittest.TestCase):
    def setUp(self):
        self.before = cv2.imread(os.path.join(FIX, "before.jpg"))  # weed x2 in bag, safe full
        self.after = cv2.imread(os.path.join(FIX, "after.jpg"))    # weed in safe, safe box in the bag

    def test_reading_the_two_screens(self):
        self.assertIsNone(inventory.safe_empty_slot(self.before))   # big coloured tiles aren't empty slots
        self.assertEqual(inventory.other_items(self.before), {})
        self.assertEqual(sorted(inventory.other_items(self.after)), [(0, 2), (0, 3), (1, 2), (1, 3)])
        self.assertIsNotNone(inventory.safe_empty_slot(self.after))  # the 2 cells the box left free
        ours = [p for p in inventory.safe_changed_cells(self.before, self.after) if inventory.weed_at(self.after, *p)]
        self.assertEqual(ours, [(709, 341), (766, 341)])

    def test_swap_is_undone_and_safe_counts_as_full(self):
        before, after = self.before, self.after
        # weed back in the bag, box still in the bag: after's picture with before's bag weed cells and an
        # empty-looking safe cell where our weed was
        mid = after.copy()
        mid[142:199, 830:943] = before[142:199, 830:943]
        mid[313:370, 681:738] = after[370:427, 681:738]

        class Bot(farm.Bot):
            fx = 1.0

            def __init__(s):
                s.state, s.clicks, s.safe_full, s.bag_after = before, [], False, None

            async def see(s, tag=""):
                return s.state, {}

            async def click_at(s, x, y, **kw):
                if not kw.get("modifiers"):
                    return  # only puts the mouse on an empty slot
                s.clicks.append((x, y))
                s.state = {1: after, 2: mid, 3: before}.get(len(s.clicks), s.state)

            async def call(s, name, **args):
                return None, ""

        bot = Bot()
        moved = asyncio.run(bot.deposit())
        self.assertEqual(moved, 0)
        self.assertTrue(bot.safe_full)
        # 1: our weed stack; 2: our weed back out of the safe; 3: their box (top-left cell) back in
        self.assertEqual(bot.clicks, [(858, 170), (709, 341), (972, 170)])

    def test_safe_with_room_takes_both_stacks(self):
        before = self.before
        empty = before[313:370, 1001:1058]  # an empty bag cell (row 3, column 3)
        one = before.copy()
        one[142:199, 830:887] = empty       # first stack gone from the bag
        two = one.copy()
        two[142:199, 887:944] = empty       # second one too

        class Bot(farm.Bot):
            fx = 1.0

            def __init__(s):
                s.state, s.clicks, s.safe_full, s.bag_after = before, [], False, None

            async def see(s, tag=""):
                return s.state, {}

            async def click_at(s, x, y, **kw):
                if not kw.get("modifiers"):
                    return  # only puts the mouse on an empty slot
                s.clicks.append((x, y))
                s.state = {1: one, 2: two}.get(len(s.clicks), s.state)

            async def call(s, name, **args):
                return None, ""

        bot = Bot()
        self.assertEqual(asyncio.run(bot.deposit()), 2)
        self.assertFalse(bot.safe_full)
        self.assertEqual(bot.clicks, [(858, 170), (915, 170)])


if __name__ == "__main__":
    unittest.main()


SETTLE = os.path.join(ROOT, "tests", "fixtures", "settle")


@unittest.skipUnless(os.path.exists(os.path.join(SETTLE, "08041_safe.jpg")), "local fixtures (tests/fixtures/settle) not present")
class TestSettledRead(unittest.TestCase):
    """2026-12-16 03:10: the bag was read while the safe screen faded in (4 of 5 weed stacks seen, 6 phantom
    items), the 5th stack was left over and the main safe was wrongly called full."""

    def frames(self):
        return [cv2.imread(os.path.join(SETTLE, f"0804{i}_safe.jpg")) for i in range(1, 6)]

    def test_waits_for_the_screen_to_settle(self):
        f = self.frames()
        self.assertEqual(len(inventory.bag_summary(f[0])["weed"]), 4)   # mid-fade: one stack missed
        seq = [f[0], f[1], f[1]]

        class Bot(farm.Bot):
            fx = 1.0

            def __init__(s):
                pass

            async def see(s, tag=""):
                return (seq.pop(0) if seq else f[1]), {}

        img = asyncio.run(Bot().settled_safe())
        self.assertEqual(len(inventory.bag_summary(img)["weed"]), 4)
        self.assertEqual(inventory.bag_summary(img)["other_items"], 0)

    def test_every_stack_goes_in_and_the_safe_is_not_full(self):
        f = self.frames()
        empty = f[4][313:370, 1001:1058]
        last = f[4].copy()
        last[142:199, 1058:1115] = empty  # the last stack gone too
        states = [f[1], f[1], f[2], f[3], f[4], last]  # the reads before the first click, then one frame per click

        class Bot(farm.Bot):
            fx = 1.0

            def __init__(s):
                s.i, s.clicks, s.safe_full, s.bag_after = 0, [], False, None

            async def see(s, tag=""):
                img = states[min(s.i, len(states) - 1)]
                if s.i < 1:
                    s.i += 1
                return img, {}

            async def click_at(s, x, y, **kw):
                if not kw.get("modifiers"):
                    return  # only puts the mouse on an empty slot
                s.clicks.append((x, y))
                s.i += 1

            async def call(s, name, **args):
                return None, ""

        bot = Bot()
        self.assertEqual(asyncio.run(bot.deposit()), 4)
        self.assertFalse(bot.safe_full)


FULL = os.path.join(ROOT, "tests", "fixtures", "fullsafe")


@unittest.skipUnless(os.path.exists(os.path.join(FULL, "22561_safe.jpg")), "local fixtures (tests/fixtures/fullsafe) not present")
class TestFullMainSafe(unittest.TestCase):
    """2026-12-16 08:55, main safe full: 8 of the last 10 merged into a part stack, "Cannot perform action"
    for the rest, and the item tooltip under the mouse read as a 6-slot item 'swapped out'."""

    def img(self, n):
        return cv2.imread(os.path.join(FULL, f"{n}.jpg"))

    def test_tooltip_and_message(self):
        self.assertIsNotNone(inventory.tooltip_box(self.img("22561_safe")))
        self.assertIsNotNone(inventory.tooltip_box(self.img("22555_safe")))
        self.assertIsNone(inventory.tooltip_box(self.img("22557_safe")))
        self.assertTrue(inventory.cannot_perform(self.img("22561_safe")))
        self.assertFalse(inventory.cannot_perform(self.img("22560_safe")))
        # the tooltip isn't an item
        self.assertEqual(inventory.other_items(self.img("22561_safe")), {})
        self.assertEqual(inventory.other_items(self.img("22555_safe")), {})

    def test_full_safe_no_undo_clicks(self):
        before, after, done = self.img("22560_safe"), self.img("22561_safe"), self.img("22562_safe")
        states = [before, before, after, done]

        class Bot(farm.Bot):
            fx = 1.0

            def __init__(s):
                s.i, s.clicks, s.safe_full, s.bag_after = 0, [], False, None

            async def see(s, tag=""):
                img = states[min(s.i, len(states) - 1)]
                if s.i < 2 or s.clicks:
                    s.i += 1
                return img, {}

            async def click_at(s, x, y, **kw):
                if not kw.get("modifiers"):
                    return  # only puts the mouse on an empty slot
                s.clicks.append((x, y))

            async def call(s, name, **args):
                return None, ""

        bot = Bot()
        asyncio.run(bot.deposit())
        self.assertEqual(len(bot.clicks), 1)  # just the stack: no "undo" clicks pulling weed out of the safe
        self.assertTrue(bot.safe_full)
