"""The bar on a grow table's own screen: how far its plants have grown, and what the timetable makes of it."""
import os
import sys
import time
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import inventory  # noqa: E402
from roomtimes import AFTER, RoomTimes  # noqa: E402


def screen(parts, green=(60, 255, 190), bold=1):
    img = np.full((804, 1430, 3), 49, np.uint8)
    for (x, y), part in zip(inventory.BARS, parts):
        if part is None:
            continue
        img[y - 1:y + 3, x:x + 102] = 100
        img[y - 1:y + 3, x:x + round(part * 100)] = 234
        for k in range(bold):  # (as heavy as the game's letters with bold=3)
            cv2.putText(img, "TAKE", (x + 34 + k, y + 23 + k), cv2.FONT_HERSHEY_SIMPLEX, 0.42, green, 2)
    return img


class TestBar(unittest.TestCase):
    def test_reads_the_plant_that_is_furthest_behind(self):
        for part in (0.05, 0.3, 0.62, 0.98, 1.0):
            self.assertAlmostEqual(inventory.growth(screen([1, 1, part, 1, 1, 1])), part, delta=0.015)

    def test_empty_pots_do_not_count(self):
        self.assertAlmostEqual(inventory.growth(screen([0.5, 0.5, None, None, None, None])), 0.5, delta=0.015)

    def test_ripe_plants_have_no_bar(self):
        """2026-12-20 10:00: read as 0% grown, and the ready table was left alone for an hour."""
        img = screen([1] * 6)
        for x, y in inventory.BARS:
            img[y - 1:y + 3, x:x + 102] = 49
        self.assertEqual(inventory.growth(img), 1.0)

    def test_no_such_screen(self):
        self.assertIsNone(inventory.growth(screen([None] * 6)))


class TestPalerColors(unittest.TestCase):
    def test_every_plant_is_seen(self):
        for green in ((60, 255, 190), (77, 235, 196), (110, 225, 200), (130, 215, 200)):
            self.assertEqual(len(inventory.plants(screen([0.2, 0.4, None, 1, 0.5, 0.9], green, bold=3))), 5, green)
        self.assertIsNone(inventory.plants(screen([None] * 6)))


class TestMenuFrame(unittest.TestCase):
    """2026-12-24, a player's pictures: the menu's green frame a little paler, so the line it's on wasn't read and neither
    was the growth of half his tables."""

    def menu(self, line, green=(77, 235, 196), pale=1.0, behind=(90, 50, 70)):
        rng = np.random.default_rng(3)
        img = np.clip(np.full((804, 1430, 3), behind, np.int16) + rng.integers(-25, 25, (804, 1430, 1)), 0, 255).astype(np.uint8)
        if line is not None:
            white = np.array([235, 235, 235])
            c = tuple(int(v) for v in white + (np.array(green) - white) * pale)
            cv2.rectangle(img, (765, 483 + 28 * line), (900, 509 + 28 * line), c, 2)
        for k, word in enumerate(("Harvest", "Open", "Modification")):
            cv2.putText(img, word, (795, 501 + 28 * k), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (240, 240, 240), 1)
        return img

    def test_every_line_in_every_shade(self):
        for line in (0, 1, 2, None):
            for pale in (1.0, 0.85, 0.7, 0.5):
                for behind in ((90, 50, 70), (20, 20, 20), (150, 150, 150), (40, 70, 65)):
                    img = self.menu(line, pale=pale, behind=behind)
                    self.assertEqual(inventory.menu_choice(img), line, (line, pale, behind))
                    small = cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1], 1)
                    self.assertEqual(inventory.menu_choice(small), line, (line, pale, behind, "jpg"))

    def test_a_yellowish_wall_is_no_frame(self):
        self.assertIsNone(inventory.menu_choice(self.menu(None, behind=(60, 170, 170))))


class TestTimetable(unittest.TestCase):
    def test_a_table_with_its_own_time(self):
        """2026-12-20: five tables took 30 minutes, one 33 (not one of the usual times). The bar tells."""
        s, now = RoomTimes(), time.time()
        for i in s.tables:
            s.tables[i].harvests, s.tables[i].hi = [now - 1200], [1806]
        self.assertEqual(s.unread(now), [1, 2, 3, 4, 5, 6])
        s.grown(2, now, 1200 / 1960)
        self.assertNotIn(2, s.unread(now))
        self.assertAlmostEqual(s.due_time(2), now - 1200 + 1960 + AFTER, delta=20)
        self.assertAlmostEqual(s.due_time(3), now - 1200 + 1806 + AFTER, delta=1)

    def test_two_readings_tell_the_time_by_themselves(self):
        """Its last harvest was booked on another table: the first reading doesn't fit, the second one tells."""
        s, now = RoomTimes(), time.time()
        s.tables[3].harvests = [now - 13 * 60]  # really planted 10.4 minutes ago, grows in 60.3
        s.grown(3, now, 10.4 / 60.3)
        self.assertNotEqual(s.tables[3].read, 1)
        s.grown(3, now + 300, 15.4 / 60.3)
        self.assertAlmostEqual(s.tables[3].takes / 60, 60.3, delta=0.5)
        self.assertAlmostEqual(s.tables[3].last, now - 10.4 * 60, delta=20)

    def test_ripe_is_due_at_once(self):
        s, now = RoomTimes(), time.time()
        s.tables[1].harvests, s.tables[1].takes = [now - 1830], 1806
        s.grown(1, now, 1.0)
        self.assertLessEqual(s.due_time(1), now + AFTER)

    def test_still_growing_when_it_should_be_ready(self):
        s, now = RoomTimes(), time.time()
        s.tables[1].harvests, s.tables[1].hi = [now - 1810], [1806]
        s.grown(1, now, 0.9)
        self.assertAlmostEqual(s.due_time(1) - now, 1810 / 0.905 - 1810 + AFTER, delta=5)


if __name__ == "__main__":
    unittest.main()
