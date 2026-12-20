"""Reading "DOOR / Close" at 1920x1080, where the words are drawn softer than at 2560x1440 (the templates' size).
2026-12-19: there the bot opened the grow room's door and then couldn't see that it was open."""
import os
import random
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import prompt  # noqa: E402


def screen(head, btn, soft=0.0, shift=(0, 0), tail=False):
    img = np.full((804, 1430), 45, np.uint8)
    for t, (x, y) in ((prompt.HEADERS.get(head), prompt.HEAD_AT), (prompt.BUTTONS.get(btn), prompt.BTN_AT)):
        if t is not None:
            img[y:y + t.shape[0], x:x + t.shape[1]] = t
            if tail:
                cv2.putText(img, "TABLE", (x + t.shape[1] + 4, y + 13), cv2.FONT_HERSHEY_SIMPLEX, .5, 235, 2)
    img = cv2.warpAffine(img, np.float32([[1, 0, shift[0]], [0, 1, shift[1]]]), (1430, 804))
    if soft:
        img = cv2.GaussianBlur(img, (0, 0), soft)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


class TestSoftWords(unittest.TestCase):
    def test_every_word_at_any_softness(self):
        rng = random.Random(2)
        for head in prompt.HEADERS:
            for btn in prompt.BUTTONS:
                for soft in (0, .4, .6, .8, 1.0):
                    at = (rng.uniform(-.5, .5), rng.uniform(-.5, .5))
                    self.assertEqual(prompt.read(screen(head, btn, soft, at)), (head, btn), (head, btn, soft, at))

    def test_open_and_close_never_mix_up(self):
        for soft in np.arange(0, 2.6, .2):
            self.assertIn(prompt.door_state(screen("door", "open", soft)), ("shut", None), soft)
            self.assertIn(prompt.door_state(screen("door", "close", soft)), ("open", None), soft)

    def test_a_longer_word_isnt_door(self):
        for soft in (0, .5, .9):
            self.assertIsNone(prompt.door_state(screen("door", "open", soft, tail=True)), soft)
        self.assertEqual(prompt.read(screen(None, None)), (None, None))


if __name__ == "__main__":
    unittest.main()
