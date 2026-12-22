"""The grow room's storage can be any safe or nightstand: small, medium or large."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import cv2
import numpy as np

import farm
import inventory
import learned
import prompt


def frame_with(*parts, bg=45):
    img = np.full((804, 1430, 3), bg, np.uint8)
    for t, x, y in parts:
        h, w = t.shape
        img[y:y + h, x:x + w] = cv2.cvtColor(t, cv2.COLOR_GRAY2BGR)
    return img


def title(size, gap=0):
    """A nightstand prompt's title, put together from the game's own words."""
    s = prompt.SIZES[size]
    x, y = prompt.HEAD_AT
    return [(s, x, y), (prompt.NIGHTSTAND_NATIVE[:, 39:], x + s.shape[1] + 2 + gap, y)]


OPEN = (prompt.BUTTONS["open"], *prompt.BTN_AT)


class TestAnyStorage(unittest.TestCase):
    def test_every_nightstand_prompt(self):
        for size in ("small", "medium", "large"):
            for gap in (-1, 0, 1, 2):
                for soft in (0, 0.7):
                    img = frame_with(*title(size, gap), OPEN)
                    if soft:
                        img = cv2.GaussianBlur(img, (0, 0), soft)
                    with self.subTest(size=size, gap=gap, soft=soft):
                        self.assertEqual(prompt.read(img), (f"{size}_nightstand", "open"))
                        self.assertTrue(inventory.safe_prompt(img))

    def test_nightstand_needs_open_and_a_size(self):
        self.assertFalse(inventory.safe_prompt(frame_with(*title("small"))))
        self.assertFalse(inventory.safe_prompt(frame_with(title("small")[1], OPEN)))

    def test_every_safe_prompt(self):
        for kind in ("small_safe", "medium_safe", "large_safe"):
            img = frame_with((prompt.HEADERS[kind], *prompt.HEAD_AT), OPEN)
            with self.subTest(kind=kind):
                self.assertEqual(prompt.read(img), (kind, "open"))
                self.assertTrue(inventory.safe_prompt(img))

    def test_doors_are_not_storage(self):
        for word in ("door", "gate"):
            self.assertFalse(inventory.safe_prompt(frame_with((prompt.HEADERS[word], *prompt.HEAD_AT), OPEN)))

    def test_every_open_screen_blocks_take_all(self):
        for size in ("small", "medium", "large"):
            s = inventory.HEADER_SIZES[size]
            img = frame_with((s, 450, 110), (inventory.NIGHTSTAND_WORD, 450 + s.shape[1] + 2, 110), bg=100)
            with self.subTest(size=size):
                self.assertEqual(inventory.safe_kind(img), f"{size}_nightstand")
                bot = object.__new__(farm.Bot)
                bot.see = AsyncMock(return_value=(img, None))
                bot.call = AsyncMock()
                with self.assertRaisesRegex(RuntimeError, "Take All"):
                    asyncio.run(bot.press_e())
                bot.call.assert_not_called()

    def test_remembered_as_a_nightstand(self):
        for kind in prompt.SAFES:
            with patch.object(learned, "_D", {}), patch.object(learned, "_save", create=True):
                learned.teach_storage((13.0, 17.0), -90, kind)
                self.assertEqual(learned.nightstand(), kind.endswith("nightstand"), kind)


if __name__ == "__main__":
    unittest.main()
