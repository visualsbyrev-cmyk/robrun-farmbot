"""The app's TABLES tile: tables, not harvest spots (6 tables showed as 13 on 2026-12-16)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

G = 30 * 60


class TestCountTables(unittest.TestCase):
    def test_six_tables_harvested_every_30_min(self):
        # 6 tables, staggered, each harvested every 30-31 min for 4 hours, some from 2-3 different spots
        ts = [k * 290 + n * (G + 20) for k in range(6) for n in range(8)]
        self.assertEqual(app.count_tables(ts, G), 6)

    def test_not_enough_history_yet(self):
        self.assertIsNone(app.count_tables([0, 60, 120], G))
        self.assertIsNone(app.count_tables([], G))

    def test_a_late_table_doesnt_count_twice(self):
        ts = [k * 290 + n * (G + 20) for k in range(6) for n in range(8)]
        ts += [3 * 290 + 2 * (G + 20) + 15]  # a re-press 15 s later
        self.assertLessEqual(app.count_tables(ts, G), 7)


if __name__ == "__main__":
    unittest.main()
