"""Unit tests for schedule.py and a short sim check. Offline only (no game, no WindowPilot)."""
import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from schedule import Schedule  # noqa: E402
from sim import grow_room_sim as sim  # noqa: E402

MIN = 60.0


class TestIdentity(unittest.TestCase):
    def test_noise_matches_same_table(self):
        s, rng = Schedule(), random.Random(0)
        ids = {s.register_harvest((24.5 + rng.uniform(-.2, .2), -0.1 + rng.uniform(-.2, .2)),
                                  110 + rng.gauss(0, 6), 1000.0 * k) for k in range(20)}
        self.assertEqual(len(ids), 1)
        e, n = s.table_pos(ids.pop())
        self.assertAlmostEqual(e, 24.5, delta=0.1)
        self.assertAlmostEqual(n, -0.1, delta=0.1)

    def test_neighbours_and_headings_separate(self):
        s = Schedule()
        a = s.register_harvest((24.5, -0.1), 110, 0)
        b = s.register_harvest((24.6, -2.7), 290, 10)       # 2.6 px away
        c = s.register_harvest((24.5, 1.9), 290, 20)        # other side of a's table: 2 px away
        d = s.register_harvest((25.3, -0.1), 20, 30)         # 0.8 px away but facing 90 deg differently
        self.assertEqual(len({a, b, c, d}), 4)
        self.assertEqual(s.register_harvest((24.4, 0.0), 115, 2000), a)

    def test_heading_wraparound(self):
        s = Schedule()
        a = s.register_harvest((27.3, -1.5), 355, 0)
        self.assertEqual(s.register_harvest((27.2, -1.4), 10, 2000), a)
        self.assertLess(min(abs(s.table_heading(a) - 2.5), abs(s.table_heading(a) - 362.5)), 1.0)

    def test_heading_only_flip(self):
        s = Schedule()
        a = s.register_harvest((25.8, -4.7), 160, 0)
        self.assertEqual(s.register_harvest((25.9, -4.6), 340, 2000), a)   # within 0.5 px
        self.assertLess(abs(s.table_heading(a) - 160), 1.0)                 # stored corrected
        self.assertNotEqual(s.register_harvest((26.8, -4.7), 340, 4000), a)  # 1 px + flip: too loose

    def test_mirrored_flip(self):
        s = Schedule()
        a = s.register_harvest((23.1, -7.1), 250, 0)
        s.register_harvest((22.3, 1.5), 200, 0)
        self.assertEqual(s.register_harvest((-23.0, 7.2), 70, 2000), a)
        self.assertAlmostEqual(s.table_pos(a)[0], 23.05, delta=0.1)

    def test_planned_id_hint(self):
        s = Schedule()
        a = s.register_harvest((24.6, -2.7), 290, 0)
        self.assertEqual(s.register_harvest((25.3, -3.3), 280, 2000, table_id=a), a)   # 0.9 px, trusted
        self.assertNotEqual(s.register_harvest((20.0, -8.0), 280, 4000, table_id=a), a)

    def test_planned_hint_does_not_take_neighbour(self):
        # review finding 1: tables 2-5 px apart; a neighbour facing the other way must not be booked here
        s = Schedule()
        a = s.register_harvest((0.0, 0.0), 0, 0)
        b = s.register_harvest((2.2, 0.0), 180, 900, table_id=a)   # 15 min later: a isn't due yet
        self.assertNotEqual(b, a)
        self.assertEqual(s.tables[a].positions, [[0.0, 0.0]])

    def test_duplicate_harvest_is_one_harvest(self):
        # review finding 6: E not registered, pressed again 15 s later -> same harvest, same table
        s = Schedule()
        a = s.register_harvest((24.0, -2.0), 30, 1000)
        self.assertEqual(s.register_harvest((24.0, -2.0), 30, 1015), a)
        self.assertEqual(len(s.tables), 1)
        self.assertEqual(s.tables[a].harvests, [1000])

    def test_neighbour_minutes_later_is_new_table(self):
        s = Schedule()
        a = s.register_harvest((24.0, -2.0), 30, 1000)
        self.assertNotEqual(s.register_harvest((24.2, -2.1), 35, 1180), a)


class TestReviewFixes(unittest.TestCase):
    def _two_cycles(self):
        s = Schedule(prior_grow_s=35 * 60, flip_radius=0.0)  # as farm.py uses it
        a = s.register_harvest((24.0, -2.0), 30, 0)
        s.register_harvest((24.0, -2.0), 30, 35 * 60)
        b = s.register_harvest((28.0, -6.0), 200, 60)
        s.register_harvest((28.0, -6.0), 200, 60 + 35 * 60)
        return s, a, b

    def test_stale_spot_gets_retired(self):
        # review finding 3: a spot that never turns ready again must be dropped, not re-visited for hours
        s, a, b = self._two_cycles()
        t = 35 * 60
        for k in range(12):
            t += 600
            if s.resolve(a) is None:
                break
            s.mark_not_ready(a, t)
        self.assertIsNone(s.resolve(a))
        self.assertIsNotNone(s.resolve(b))

    def test_stale_spot_does_not_inflate_global_grow_time(self):
        # review finding 2: not-ready visits to a stale spot must not drag the shared estimate up
        s, a, b = self._two_cycles()
        before = s.grow_time()
        t = 35 * 60
        for k in range(3):
            t += 300
            s.mark_not_ready(a, t)
        self.assertLess(abs(s.grow_time() - before), 60)

    def test_overdue_spot_adopts_new_pose(self):
        # the same table reached from a new spot while its old spot is due: one table, moved
        s, a, b = self._two_cycles()
        t = 35 * 60 + 36 * 60                       # spot a is due again
        c = s.register_harvest((25.8, -3.1), 120, t)  # 2.0 px away, other facing
        self.assertEqual(c, a)
        self.assertEqual(len(s.tables), 2)
        self.assertEqual(s.tables[a].positions, [[25.8, -3.1]])

    def test_across_aisle_is_not_adopted(self):
        s, a, b = self._two_cycles()
        t = 35 * 60 + 36 * 60
        self.assertNotEqual(s.register_harvest((24.3, -2.2), 210, t), a)  # 0.4 px, facing the other way

    def test_nearby_spot_not_due_is_not_adopted(self):
        s, a, b = self._two_cycles()
        t = 35 * 60 + 10 * 60                       # a was harvested 10 min ago: not due
        c = s.register_harvest((25.8, -3.1), 120, t)
        self.assertNotEqual(c, a)

    def test_postpone_records_no_grow_evidence(self):
        s, a, b = self._two_cycles()
        before = s.grow_time(a)
        s.postpone(a, 35 * 60 + 2400)
        self.assertEqual(s.grow_time(a), before)
        self.assertGreaterEqual(s.due_time(a), 35 * 60 + 2400 + 89)

    def test_merge_duplicates(self):
        s = Schedule(match_radius=0.3)          # force a duplicate, then let the merge fix it
        a = s.register_harvest((24.0, -2.0), 100, 0)
        b = s.register_harvest((24.45, -2.0), 100, 1500)    # no match at 0.3 px -> new, then merged
        self.assertEqual(len(s.tables), 1)
        self.assertEqual(b, a)
        self.assertEqual(s.tables[a].harvests, [0, 1500])
        self.assertEqual(s.grow_time(a), s.grow_time())

    def test_no_merge_when_harvests_overlap(self):
        s = Schedule(match_radius=0.3)
        s.register_harvest((24.0, -2.0), 100, 0)
        s.register_harvest((24.45, -2.0), 100, 30)          # 30 s apart: two different tables
        s.register_harvest((24.25, -2.0), 100, 60)
        self.assertGreaterEqual(len(s.tables), 2)


class TestGrowTime(unittest.TestCase):
    def test_prior(self):
        self.assertEqual(Schedule().grow_time(), 25 * MIN)

    def test_low_percentile_of_intervals(self):
        s, rng = Schedule(probe_frac=0.0), random.Random(1)
        for i, (x, y) in enumerate(sim.SPOTS):
            t = 0.0
            for _ in range(6):
                t += 22 * MIN + rng.uniform(0, 8 * MIN)    # grow 22 min + up to 8 min sitting ready
                s.register_harvest((x, y), sim.FACING[i], t)
        self.assertTrue(22 * MIN <= s.grow_time() <= 24 * MIN, s.grow_time() / MIN)

    def test_outlier_and_clamp(self):
        s = Schedule(probe_frac=0.0)
        for k, t in enumerate([0, 25 * MIN, 50 * MIN, 75 * MIN, 77 * MIN, 102 * MIN]):  # 2-min outlier
            s.register_harvest((24.5, -0.1), 110, t)
        self.assertGreater(s.grow_time(), 20 * MIN)
        s2 = Schedule()
        s2.register_harvest((24.5, -0.1), 110, 0)
        s2.register_harvest((24.5, -0.1), 110, 400 * MIN)
        self.assertEqual(s2.grow_time(), 25 * MIN)          # > max_grow ignored -> prior

    def test_mark_not_ready(self):
        s = Schedule()
        a = s.register_harvest((24.5, -0.1), 110, 0)
        s.register_harvest((24.5, -0.1), 110, 20 * MIN)
        s.register_harvest((24.5, -0.1), 110, 40 * MIN)
        due = s.due_time(a)
        self.assertAlmostEqual(due, 40 * MIN + 20 * MIN * 0.98, delta=1)
        s.mark_not_ready(a, due)
        d1 = s.due_time(a)
        self.assertAlmostEqual(d1, due + 60, delta=1)       # first retry +60 s
        s.mark_not_ready(a, d1)
        self.assertAlmostEqual(s.due_time(a), d1 + 96, delta=1)  # growing backoff
        self.assertGreater(s.grow_time(a), d1 - 40 * MIN)   # estimate nudged above the lower bound
        s.register_harvest((24.5, -0.1), 110, d1 + 100)
        self.assertGreater(s.due_time(a) - (d1 + 100), 20 * MIN)  # next cycle starts from new estimate

    def test_seen_ready(self):
        s = Schedule()
        a = s.register_harvest((24.5, -0.1), 110, 0)
        s.note_seen_ready(a, 15 * MIN)
        self.assertEqual(s.due_tables(15 * MIN, slack_s=0), [a])
        self.assertLess(s.grow_time(), 25 * MIN)


class TestPlanning(unittest.TestCase):
    def setUp(self):
        self.s = Schedule()
        self.ids = [self.s.register_harvest(p, sim.FACING[i], 100.0 * i) for i, p in enumerate(sim.SPOTS)]

    def test_due_and_sleep(self):
        s = self.s
        self.assertEqual(s.due_tables(0), [])
        self.assertAlmostEqual(s.seconds_until_next(0), 25 * MIN, delta=1)
        self.assertEqual(s.due_tables(25 * MIN + 150, slack_s=0), self.ids[:2])
        self.assertEqual(s.seconds_until_next(10 ** 6), 0.0)
        self.assertIsNone(Schedule().seconds_until_next(0))

    def test_route_is_optimal_for_small_sets(self):
        import itertools
        start = (21.0, 3.0)
        route = self.s.plan_route(start, list(reversed(self.ids)))
        self.assertEqual(sorted(route), sorted(self.ids))
        L = lambda o: Schedule.route_length(start, [self.s.table_pos(i) for i in o])  # noqa: E731
        best = min(L(p) for p in itertools.permutations(self.ids))
        self.assertAlmostEqual(L(route), best, places=6)

    def test_route_large_set(self):
        s, rng = Schedule(), random.Random(3)
        ids = [s.register_harvest((rng.uniform(0, 40), rng.uniform(0, 40)), 0, 0) for _ in range(12)]
        route = s.plan_route((0, 0), ids)
        self.assertEqual(sorted(route), sorted(ids))


class TestPersistence(unittest.TestCase):
    def test_round_trip(self):
        s = Schedule()
        a = s.register_harvest((24.5, -0.1), 110, 0)
        s.register_harvest((24.5, -0.1), 110, 21 * MIN)
        s.mark_not_ready(a, 40 * MIN)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "schedule.json")
            s.save(p)
            s2 = Schedule.load(p)
        self.assertEqual(s2.to_dict(), s.to_dict())
        self.assertEqual(s2.due_time(a), s.due_time(a))
        self.assertNotEqual(s2.register_harvest((10, 10), 0, 0), a)     # ids keep counting

    def test_missing_or_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "schedule.json")
            self.assertEqual(len(Schedule.load(p).tables), 0)
            with open(p, "w") as f:
                f.write("{not json")
            self.assertEqual(len(Schedule.load(p).tables), 0)


class TestSim(unittest.TestCase):
    def test_schedule_beats_baseline(self):
        for seed in (1, 2):
            b = sim.run_baseline(seed, 3.0)
            s = sim.run_schedule(seed, 3.0)
            self.assertGreater(s["per_hour"], b["per_hour"])
            self.assertLess(s["lat_mean_s"], b["lat_mean_s"] / 3)
            self.assertLess(s["wasted"], b["wasted"])
            self.assertEqual(s["tables_learned"], 6)


if __name__ == "__main__":
    unittest.main()
