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


if __name__ == "__main__":
    unittest.main()
