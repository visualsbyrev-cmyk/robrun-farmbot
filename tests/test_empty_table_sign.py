"""A ready sign over a table that's empty on the Farm page: the game is right, not the page. (On 2026-12-24 three bushes were
filled in at the wrong table of the second farm, and the ripe table 1 was left standing all night.)"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import basemap  # noqa: E402
import farmsetup  # noqa: E402
import roomtimes  # noqa: E402


class TestWhoseSign(unittest.TestCase):
    def times(self, skip=(1, 3, 5)):
        s = roomtimes.RoomTimes()
        s.skip = set(skip)
        return s

    def test_the_sign_of_that_night(self):
        p = 19.1, 18.1 - basemap.BEHIND  # the player stood at (19.1, 18.1), looking along the aisle
        s = self.times()
        self.assertEqual(s.planted_after_all(p, -1, [703, 155]), 1, basemap.sign_over(p, -1, 155))

    def test_a_clear_sign_counts(self):
        s = self.times()
        at = 18.0, 18.0
        x = next(x for x in range(0, 1430) if basemap.sign_over(at, -45, x)[0] < (0.1, 9))
        i = basemap.sign_over(at, -45, x)[0][1] + 1
        s.skip = {i}
        self.assertEqual(s.planted_after_all(at, -45, [x]), i)
        self.assertNotIn(i, s.skip)
        self.assertIsNone(s.planted_after_all(at, -45, [x]))  # one of the farm's tables now: nothing new

    def test_a_table_next_to_it_is_about_to_be_ready(self):
        """A simulated night: table 2 had just become ripe, and with the position a bit off its sign hung over empty table 3."""
        at, facing, x, now = (19.35, 18.64), 199.8, 1009, 1e6
        s = self.times()
        self.assertEqual(basemap.sign_over(at, facing, x)[0][1] + 1, 3)
        for due, want in ((9, None), (-30, None), (600, 3)):
            s.skip = {1, 3, 5}
            for k in (2, 4, 6):
                s.tables[k].seen = now + 1000
            s.tables[2].seen = now + due
            self.assertEqual(s.planted_after_all(at, facing, [x], now), want, due)

    def test_it_may_be_another_tables(self):
        s = self.times(skip=range(1, 7))
        for x in range(0, 1430, 5):
            for at in ((18.0, 18.0), (18.0, 15.0), (18.0, 21.0)):
                for facing in range(-180, 180, 15):
                    (off, _), (second, _) = basemap.sign_over(at, facing, x)[:2]
                    if off >= 5 or second <= off + 8:
                        self.assertIsNone(s.planted_after_all(at, facing, [x]))
        self.assertIsNone(self.times().planted_after_all((18.0, 18.0), 0, []))


class TestToSkip(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "farm_setup2.json")
        farmsetup.save({"tables": {str(i): {"pots": ["uncommon"] * 6} for i in (2, 4, 6)}}, self.path)
        self.s = roomtimes.RoomTimes()

    def test_as_filled_in(self):
        self.assertEqual(farmsetup.to_skip(self.s, self.path), {1, 3, 5})

    def test_harvested_since(self):
        said = os.path.getmtime(self.path)
        self.s.tables[1].harvests, self.s.tables[3].harvests = [said + 600], [said - 600]  # 3 was emptied after its last one
        self.assertEqual(farmsetup.to_skip(self.s, self.path), {3, 5})


if __name__ == "__main__":
    unittest.main()
