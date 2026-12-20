"""The timetable of the six tables: started in the middle of a round, one table is still checked early."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from roomtimes import AFTER, BASE, STEPS, RoomTimes  # noqa: E402


class TestStartedMidGrowth(unittest.TestCase):
    def saved(self, ages):
        s, now = RoomTimes(), time.time()
        for i, age in ages.items():
            s.tables[i].harvests = [now - age - BASE, now - age]
            s.tables[i].hi = [BASE]
        path = os.path.join(tempfile.mkdtemp(), "schedule.json")
        s.save(path)
        return RoomTimes.load(path), now

    def test_the_table_harvested_first_is_checked_early(self):
        s, now = self.saved({i: 600 - 20 * i for i in range(1, 7)})
        self.assertEqual(s.probe, 1)
        self.assertAlmostEqual(s.due_time(1), now - 580 + STEPS[0] + AFTER, delta=1)
        self.assertGreater(s.due_time(2) - now, 45 * 60)
        s.harvested(1, now - 580 + STEPS[0] + AFTER)  # ready after 30 minutes: upgrades, the others follow
        self.assertLess(s.due_time(2) - now, 25 * 60)

    def test_not_when_a_table_is_due_anyway(self):
        s, _ = self.saved({1: BASE + 60, **{i: 600 for i in range(2, 7)}})
        self.assertIsNone(s.probe)
        self.assertEqual(s.next_table(), 1)


class TestWhich(unittest.TestCase):
    def test_the_table_that_is_due(self):
        """2026-12-20 13:53: 0.8 px from table 4 (due), 1.35 from table 2 (3 more minutes): booked on 2."""
        s, now = RoomTimes(), time.time()
        for i in s.tables:
            s.tables[i].harvests, s.tables[i].takes = [now - 1806 + (190 if i == 2 else -10)], 1806
        p, facing = (19.5, 17.9 + 0.7), 180  # a reading is 0.7 px behind the player
        self.assertEqual(s.which(p, facing, now), 4)
        s.tables[4].harvests = [now - 600]
        s.tables[2].harvests = [now - 1820]
        self.assertEqual(s.which((19.2, 18.9 - 0.7), 0, now), 2)

    def test_a_bar_at_nothing_was_harvested_just_now(self):
        s, now = RoomTimes(), time.time()
        s.tables[4].harvests, s.tables[4].takes = [now - 1830], 1806
        s.grown(4, now, 0.0)
        self.assertAlmostEqual(s.tables[4].last, now, delta=1)
        self.assertGreater(s.due_time(4) - now, 1700)


if __name__ == "__main__":
    unittest.main()
