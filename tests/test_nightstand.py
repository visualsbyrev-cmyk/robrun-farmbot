import asyncio
import unittest
from unittest.mock import AsyncMock

import cv2
import numpy as np

import farm
import inventory
import prompt


class TestNightstand(unittest.TestCase):
    def test_open_requires_correct_action(self):
        frame = np.zeros((804, 1430, 3), np.uint8)
        def put(t, x, y):
            h, w = t.shape
            frame[y:y+h, x:x+w] = cv2.cvtColor(t, cv2.COLOR_GRAY2BGR)
        put(prompt.NIGHTSTAND, 775, 454)
        self.assertFalse(inventory.safe_prompt(frame))
        put(prompt.BUTTONS["open"], 794, 489)
        self.assertTrue(inventory.safe_prompt(frame))
        self.assertEqual(prompt.read(frame), ("large_nightstand", "open"))
        self.assertFalse(inventory.safe_open(frame))

    def test_no_take_all(self):
        frame = np.zeros((804, 1430, 3), np.uint8)
        title = inventory.SAFE_HEADERS["large_nightstand"]
        h, w = title.shape
        frame[110:110+h, 450:450+w] = cv2.cvtColor(title, cv2.COLOR_GRAY2BGR)
        self.assertEqual(inventory.safe_kind(frame), "large_nightstand")
        bot = object.__new__(farm.Bot)
        bot.see = AsyncMock(return_value=(frame, None))
        bot.call = AsyncMock()
        with self.assertRaisesRegex(RuntimeError, "Take All"):
            asyncio.run(bot.press_e())
        bot.call.assert_not_called()
