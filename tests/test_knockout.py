"""Another player shoots the character down (2026-12-24 14:30, in the yard between two farms). The bot pressed the farm's door
eight times while lying there; it has to stop at once, and not open a door to whoever it was."""
import asyncio
import glob
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2  # noqa: E402
import farm  # noqa: E402
import hotkey  # noqa: E402
import inventory  # noqa: E402

REAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "knockout")
RED = (72, 73, 254)


def world(seed=1):
    return cv2.resize(np.random.default_rng(seed).integers(40, 200, (20, 36, 3), np.uint8), (1430, 804))


def knocked():
    img = world()
    cv2.rectangle(img, (598, 704), (831, 774), (40, 40, 40), -1)
    cv2.rectangle(img, (604, 739), (826, 769), RED, -1)
    cv2.putText(img, "SURRENDER", (686, 760), 0, 0.5, (0, 0, 0), 2)
    return img


def eliminated(bedroom=RED):
    img = world()
    cv2.rectangle(img, (549, 0), (880, 804), (0, 0, 0), -1)
    cv2.rectangle(img, (582, 469), (848, 500), bedroom, -1)
    cv2.rectangle(img, (582, 506), (848, 537), RED, -1)
    cv2.putText(img, "MOTEL", (680, 527), 0, 0.5, (0, 0, 0), 2)
    return img


class TestTheScreens(unittest.TestCase):
    def test_shot_down(self):
        self.assertTrue(inventory.knocked_out(knocked()))

    def test_over(self):
        self.assertTrue(inventory.knocked_out(eliminated()))
        self.assertTrue(inventory.knocked_out(eliminated(bedroom=(55, 60, 59))))  # the bedroom counts down first

    def test_nothing_of_the_kind(self):
        self.assertFalse(inventory.knocked_out(world()))
        self.assertFalse(inventory.knocked_out(np.zeros((804, 1430, 3), np.uint8)))  # loading
        red = world()
        red[:] = RED  # a red light everywhere isn't it either: no black column, and that's what tells the buttons apart
        red[700:780] = 90
        self.assertFalse(inventory.knocked_out(red))

    def test_real_pictures(self):
        fs = glob.glob(os.path.join(REAL, "*.jpg"))
        if not fs:
            self.skipTest("the pictures stay on the PC they were taken on")
        for f in fs:
            self.assertTrue(inventory.knocked_out(cv2.imread(f)), f)


class TestTheBotStops(unittest.TestCase):
    def look(self, img):
        bot = farm.Bot.__new__(farm.Bot)
        bot.cap = mock.Mock(client_size=lambda: (1430, 804), grab_detection_frame=lambda size: (img, 1.0))
        bot.log_dir, bot.n, bot.walked, bot._thumb, bot.outside = tempfile.mkdtemp(), 0, False, None, True
        bot.frames, bot._t, bot.trail, bot.pos_frame = mock.Mock(), lambda *a: None, [], 0
        bot.position_quick = lambda img: None
        asyncio.run(bot.see("_door"))

    def test_at_once(self):
        for img in (knocked(), eliminated()):
            with self.assertRaises(SystemExit) as e:
                self.look(img)
            self.assertIn("knocked your character out", str(e.exception))
            self.assertIn("Every door it used is shut", str(e.exception))
        self.look(world())

    def test_at_an_open_door(self):
        hotkey.door_open.set()
        self.addCleanup(hotkey.door_open.clear)
        with self.assertRaises(SystemExit) as e:
            self.look(knocked())
        self.assertIn("check that it's shut", str(e.exception))


if __name__ == "__main__":
    unittest.main()
