"""The game's notices ("new server available", "... is collecting tax") slide over the top row of the bag, where the weed is.
2026-12-24: 3 stacks were read as "no weed, 8 other items", because the room behind the see-through band was bright."""
import asyncio
import os
import sys
import unittest

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import farm  # noqa: E402
import inventory  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "notice")


def room(bright, notice, seed=0):
    """A room with lamps behind it, and the notice's band (nine tenths covering) with its writing."""
    rng = np.random.default_rng(seed)
    img = np.full((804, 1430, 3), (60, 30, 45), np.uint8)
    for x in range(20, 1430, 170):
        cv2.rectangle(img, (x, 120 + int(rng.integers(0, 50))), (x + 90, 260), [int(c * bright) for c in (150, 140, 170)], -1)
    if notice:
        band = img[157:204].astype(np.float32)
        img[157:204] = (band * 0.1 + np.array((33, 34, 34))).astype(np.uint8)
        cv2.putText(img, "NEW SERVER AVAILABLE: SOMEWHERE", (500, 190), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (240, 240, 240), 4)
    return img


class TestNotice(unittest.TestCase):
    def test_seen_in_front_of_anything(self):
        for bright in (0, 0.4, 0.8, 1.2):
            for seed in range(4):
                self.assertTrue(inventory.banner(room(bright, True, seed)), (bright, seed))
                self.assertFalse(inventory.banner(room(bright, False, seed)), (bright, seed))

    @unittest.skipUnless(os.path.exists(os.path.join(FIX, "over_the_bag.jpg")), "local fixtures not present")
    def test_the_real_one(self):
        img = cv2.imread(os.path.join(FIX, "over_the_bag.jpg"))
        self.assertTrue(inventory.banner(img))
        self.assertFalse([k for k in inventory.other_items(img) if k[0] == 0])  # (an info box covers some lower ones)
        self.assertFalse(inventory.banner(cv2.imread(os.path.join(FIX, "no_notice.jpg"))))

    def look_in_the_bag(self, notice_for):
        """check_bag() with a notice over the bag in the first so many pictures."""
        shots, keys = [], []

        class Bot(farm.Bot):
            def __init__(self):
                self.bag_fails = 0

            async def call(self, tool, **kw):
                keys.append(kw.get("keys"))

            async def see(self, tag):
                shots.append(tag)
                return room(1.2, len(shots) <= notice_for), {}

        async def no_wait(_s):
            pass
        keep = inventory.bag_open, inventory.bag_summary, farm.asyncio.sleep
        inventory.bag_open = lambda img: True
        inventory.bag_summary = lambda img: {"weed": [] if inventory.banner(img) else [1, 2, 3]}
        farm.asyncio.sleep = no_wait
        try:
            return asyncio.run(Bot().check_bag())["weed"], len(shots), keys
        finally:
            inventory.bag_open, inventory.bag_summary, farm.asyncio.sleep = keep

    def test_the_bag_is_read_once_it_is_gone(self):
        weed, looks, keys = self.look_in_the_bag(4)
        self.assertEqual((weed, looks), ([1, 2, 3], 5))
        self.assertEqual(keys[-1], "esc")  # and closed again

    def test_no_notice_no_waiting(self):
        self.assertEqual(self.look_in_the_bag(0)[1], 1)

    def test_never_stuck(self):
        weed, looks, keys = self.look_in_the_bag(10_000)
        self.assertLess(looks, 15)
        self.assertEqual(keys[-1], "esc")


if __name__ == "__main__":
    unittest.main()
