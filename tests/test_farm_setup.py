"""The bushes and upgrades picked on the app's Farm page: the file, and what the timetable does with them."""
import json
import os
import random
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import farmsetup  # noqa: E402
from roomtimes import BASE, RoomTimes  # noqa: E402

FULL = {"pots": ["uncommon"] * 6, "fan": True, "pump": True, "lamp": True}
M = 60


class TestFile(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "farm_setup.json")

    def test_nothing_picked_says_nothing(self):
        self.assertEqual(set(farmsetup.times(farmsetup.load(self.path)).values()), {0.0})

    def test_grow_times(self):
        d = farmsetup.save({"tables": {"1": {"pots": ["epic"]}, "2": FULL, "3": {**FULL, "lamp": False}}}, self.path)
        self.assertEqual(d, farmsetup.load(self.path))
        t = {i: round(s / M, 1) for i, s in farmsetup.times(d).items()}
        self.assertEqual((t[1], t[2], t[3], t[4]), (60.2, 30.1, 44.5, 0.0))

    def test_rubbish_never_gets_in(self):
        d = farmsetup.clean({"tables": {"1": {"pots": ["gold", 5, None, "epic"] + ["epic"] * 9, "fan": "yes"}, "9": FULL, "2": 3},
                             "reservoir": 1, "more": "x"})
        self.assertEqual(d["tables"]["1"]["pots"], [None, None, None, "epic", "epic", "epic"])
        self.assertFalse(d["tables"]["1"]["fan"] or d["reservoir"])
        self.assertEqual(sorted(d["tables"]), list("123456"))
        for bad in ("[]", "{", "null", '{"tables": []}'):
            with open(self.path, "w") as f:
                f.write(bad)
            self.assertEqual(farmsetup.load(self.path), farmsetup.clean({}))

    def test_the_bot_sees_a_change_once(self):
        w = farmsetup.Watch(self.path)
        self.assertEqual(set(w.changed().values()), {0.0})
        self.assertIsNone(w.changed())
        farmsetup.save({"tables": {"2": FULL}}, self.path)
        self.assertAlmostEqual(w.changed()[2], BASE / 2, delta=1)
        self.assertIsNone(w.changed())

    def test_upgrades_that_explain_a_time(self):
        for minutes, ups in ((60.2, ()), (53, ("fan",)), (44.6, ("fan", "pump")), (30.1, ("fan", "pump", "lamp")), (38, ("fan", "lamp"))):
            self.assertEqual(farmsetup.upgrades_for(minutes * M), ups)


def bar(age, takes):
    return min(1.0, round(age / takes, 2))  # as exact as it's read off the screen


class Room:
    """Six tables that really take `real` seconds, and a bot that does what the timetable says."""

    def __init__(self, real, picks, seed=1, known=False):
        r = random.Random(seed)
        self.now, self.real, self.late, self.looks = 1_000_000.0, real, [], 0
        with mock.patch.object(time, "time", lambda: self.now):
            self.s = RoomTimes()
        self.s.started = self.now
        self.planted = {i: self.now - r.uniform(0.05, 0.9) * real[i] for i in real}
        if known:
            for i, t in self.planted.items():
                self.s.tables[i].harvests = [t]
        self.s.plan(picks, self.now)

    def look(self, i):
        self.now += 20  # walking there
        self.looks += 1
        age = self.now - self.planted[i]
        if age >= self.real[i]:
            self.late.append((i, age - self.real[i]))
            self.s.harvested(i, self.now)
            self.planted[i] = self.now
        else:
            self.s.grown(i, self.now, bar(age, self.real[i]))

    def run(self, hours, each=None):
        end = self.now + hours * 3600
        while self.now < end:
            if each:
                each(self)
            due = self.s.due_tables(self.now)
            if due:
                self.look(due[0])
                continue
            todo = self.s.unread(self.now)
            if todo:
                self.look(todo[0])
            else:
                self.now += min(60, max(1, self.s.seconds_until_next(self.now)))
        return self


def same(minutes):
    return {i: minutes * M for i in range(1, 7)}


class TestPicks(unittest.TestCase):
    def test_right_picks_give_the_time_at_the_first_look(self):
        for takes in (60.2, 52.98, 44.55, 30.1):
            for seed in range(8):
                room = Room(same(takes), same(takes), seed)
                for i in range(1, 7):
                    room.look(i)
                    real = room.planted[i] + takes * M
                    self.assertAlmostEqual(room.now + room.s.timers(room.now)[i]["in"], real, delta=0.012 * takes * M + 5)
                room.run(4)
                self.assertFalse(any(x.real for x in room.s.tables.values()), (takes, seed))
                self.assertLess(sum(d for _, d in room.late) / len(room.late), 100)

    def test_a_forgotten_upgrade_is_noticed(self):
        for real in (30.1, 44.55, 52.98):
            for known in (False, True):
                for seed in range(8):
                    room = Room(same(real), same(60.2), seed, known).run(3.2)
                    for i, x in room.s.tables.items():
                        self.assertAlmostEqual(x.real / M, real, delta=1.5, msg=(real, known, seed, i))
                        self.assertAlmostEqual(room.s.grow_time(i) / M, real, delta=1.5)

    def test_an_upgrade_that_isnt_there_is_noticed(self):
        for seed in range(8):
            room = Room(same(60.2), same(30.1), seed, known=True).run(3)
            for i, x in room.s.tables.items():
                self.assertAlmostEqual(x.real / M, 60.2, delta=1.5, msg=(seed, i))

    def test_harvesting_by_hand_is_no_wrong_pick(self):
        for seed in range(12):
            r = random.Random(seed)
            room = Room(same(60.2), same(60.2), seed, known=True)
            for i in room.planted:
                room.planted[i] = room.now - r.uniform(0.02, 0.6) * 60 * M  # the bot thinks something else
            room.run(4)
            self.assertFalse([i for i, x in room.s.tables.items() if x.real], seed)
            for i in room.planted:
                self.assertAlmostEqual(room.s.timers(room.now)[i]["grow"] / M, 60.2, delta=1.5)

    def test_an_upgrade_bought_on_the_way(self):
        room = Room(same(60.2), same(60.2), 3).run(2.5)
        room.real = same(52.98)
        room.s.plan(same(52.98), room.now)
        room.run(3)
        self.assertFalse([i for i, x in room.s.tables.items() if x.real])
        self.assertAlmostEqual(room.s.grow_time(1) / M, 53, delta=1)

    def test_all_harvested_in_one_round(self):
        """One table's real time is known already; the next one's bar fits that one too. It's still its own."""
        s, now = RoomTimes(), 1_800_000_000.0
        for i in s.tables:
            s.tables[i].harvests = [now - 20 * M - 10 * i]
        s.plan(same(60.2), now)
        s.tables[4].takes = 30.1 * M
        self.assertIsNone(s.neighbours_bar(3, now, 0.67))
        s.tables[3].harvests = [now - 50 * M]  # harvested in another round: then it can't be table 3's
        self.assertEqual(s.neighbours_bar(3, now, 0.67), 4)

    def test_two_lots_on_one_table(self):
        """Table 4 on 2026-12-22: read at 07:05, five bushes harvested at 07:07, the sixth had 32 minutes to go."""
        s, now, grow = RoomTimes(), 1_800_000_000.0, 52.98 * M
        s.plan(same(52.98), now)
        parts = [0.37, 0.972, 0.968, 0.968, 0.971, 0.968]
        s.grown(4, now, min(parts), parts)
        self.assertAlmostEqual(s.due_time(4) - now, 0.03 * grow, delta=20)
        at = now + 100
        s.harvested(4, at)
        self.assertTrue(s.check_after(4, at))
        self.assertTrue(s.after_harvest(4, at + 10, [0.37 + 110 / grow] + [0.003] * 5))
        self.assertAlmostEqual(s.due_time(4) - now, 0.63 * grow, delta=20)
        s.harvested(4, now + 0.63 * grow)
        self.assertAlmostEqual(s.due_time(4), at + grow, delta=20)
        self.assertAlmostEqual(s.grow_time(4), grow, delta=5)

    def test_ready_again_after_ten_minutes(self):
        """Table 2 on 2026-12-22: one bush at 06:57, another one at 07:07. It doesn't grow in ten minutes."""
        for pick in ({}, same(52.98)):
            s, now = RoomTimes(), 1_800_000_000.0
            s.plan(pick, now)
            s.harvested(2, now)
            s.harvested(2, now + 621)
            self.assertGreater(s.grow_time(2), 30 * M)
            self.assertTrue(s.check_after(2, now + 621))
            s.after_harvest(2, now + 631, [0.0, 0.2, 0.5, 0.5, 0.5, 0.9])
            self.assertAlmostEqual(s.due_time(2) - now - 631, 0.1 * s.grow_time(2), delta=5)

    def test_older_bushes_keep_the_exact_time_of_their_harvest(self):
        """2026-12-22 08:32: four bushes at table 2, ripe 15 s later than their bar had said."""
        s, now, grow = RoomTimes(), 1_800_000_000.0, 52.98 * M
        s.plan(same(52.98), now)
        s.tables[2].harvests = [now - 2550, now - 1200]
        s.grown(2, now, 0.377, [0.377, 0.81, 0.81, 0.81, 0.81, 0.59])
        self.assertAlmostEqual(s.tables[2].rest[0], now - 2550, delta=0.1)       # the bar says 2575 s ago
        self.assertAlmostEqual(s.tables[2].rest[1], now - 0.59 * grow, delta=1)  # no harvest known then

    def test_never_due_while_the_bars_say_no(self):
        """2026-12-22 07:18: table 2 was thought to take ten minutes, and its screen was opened every four seconds."""
        s, now = RoomTimes(), 1_800_000_000.0
        s.plan(same(52.98), now)
        s.tables[2].harvests, s.tables[2].hi = [now - 760], [621]
        s.grown(2, now, 0.23, [0.23, 0.42, 0.42, 0.42, 0.42, 0.24])
        self.assertGreater(s.due_time(2) - now, 0.5 * 30 * M)
        path = os.path.join(tempfile.mkdtemp(), "schedule.json")
        s.save(path)
        self.assertEqual(RoomTimes.load(path).tables[2].hi, [])

    def test_only_a_part_was_ripe_says_nothing_about_upgrades(self):
        s, now = RoomTimes(), 1_800_000_000.0
        for i in s.tables:
            s.tables[i].harvests, s.tables[i].hi = [now - 80 * M, now - 40 * M], [60.2 * M]
        s.harvested(1, now)
        self.assertLess(s.grow_time(2), 45 * M)  # looks like upgrades ...
        s.after_harvest(1, now + 10, [0.003, 0.003, 0.66, 0.66, 0.66, 0.66])  # ... but the other bushes went on growing
        self.assertAlmostEqual(s.grow_time(1) / M, 60.2, delta=0.1)
        self.assertAlmostEqual(s.grow_time(2) / M, 60.2, delta=0.1)
        self.assertAlmostEqual((s.due_time(1) - now) / M, 0.34 * 60.2, delta=0.5)

    def test_news_once(self):
        room = Room(same(44.55), same(60.2), 1, known=True).run(3)
        self.assertIn("really takes 4", room.s.news(1))
        self.assertIn("not the 60 you picked", "x " + (Room(same(44.55), same(60.2), 1, known=True).run(3).s.news(2)))
        self.assertIsNone(room.s.news(1))

    def test_kept_between_sessions(self):
        room = Room(same(44.55), same(60.2), 1, known=True).run(3)
        path = os.path.join(tempfile.mkdtemp(), "schedule.json")
        room.s.save(path)
        with open(path) as f:
            self.assertIn("real", json.load(f)["tables"]["1"])
        s = RoomTimes.load(path)
        s.plan(same(60.2))  # the same pick again: what was found out stays
        self.assertAlmostEqual(s.tables[1].real / M, 44.55, delta=1.5)
        s.plan(same(44.55))  # corrected in the app
        self.assertEqual(s.tables[1].real, 0)
        self.assertAlmostEqual(s.grow_time(1) / M, 44.55, delta=0.1)

    def test_no_early_check_when_told(self):
        s, now = RoomTimes(), time.time()
        s.plan(same(60.2))
        for i in s.tables:
            s.harvested(i, now + i)
        self.assertGreater(s.seconds_until_next(now + 10), 59 * M)
        self.assertFalse(s.probe)

    def test_better_than_not_picking(self):
        """What it's for: ready tables wait less in the first hours, with fewer looks."""
        def lost(real, picks):
            rooms = [Room(same(real), picks, seed).run(3) for seed in range(8)]
            late = [d for r in rooms for _, d in r.late]
            return sum(late) / len(late), sum(r.looks for r in rooms)
        for real in (30.1, 44.55, 60.2):
            (late, looks), (late0, looks0) = lost(real, same(real)), lost(real, {})
            print(f"  {real} min: with picks {late:.0f} s late, {looks} looks; without {late0:.0f} s, {looks0} looks")
            self.assertLess(late, late0 + 5)
            self.assertLess(looks, 1.1 * looks0)


class TestApp(unittest.TestCase):
    def setUp(self):
        import app
        self.app, self.dir = app, tempfile.mkdtemp()
        for p in (mock.patch.object(app, "HERE", self.dir), mock.patch.object(farmsetup, "PATH", os.path.join(self.dir, "farm_setup.json"))):
            p.start()
            self.addCleanup(p.stop)

    def saved(self, **tables):
        s, now = RoomTimes(), time.time()
        for i, (ago, real) in tables.items():
            s.tables[int(i[1])].harvests, s.tables[int(i[1])].real = [now - ago * M], real * M
            s.tables[int(i[1])].takes = real * M
        s.plan({})
        s.save(os.path.join(self.dir, "schedule.json"))

    def test_nothing_yet(self):
        d = self.app.farm_info()
        self.assertEqual((d["timers"], d["reservoir"], len(d["tables"])), ({}, False, 6))

    def test_picking_upgrades_moves_the_timers_at_once(self):
        self.saved(t1=(20, 0), t2=(50, 0), t3=(600, 0))  # table 3: before the player went to bed
        farmsetup.save({"tables": {str(i): FULL for i in range(1, 7)}})
        t = self.app.farm_info()["timers"]
        self.assertAlmostEqual(t[1]["in"] / M, 10.1, delta=0.1)
        self.assertEqual(t[2]["in"], 0)
        self.assertNotIn(3, t)
        self.assertEqual(self.app.schedule_info()["due_now"], 2)
        json.dumps(self.app.farm_info())

    def test_a_wrong_pick_comes_with_the_fix(self):
        farmsetup.save({"tables": {"3": {"pots": ["epic"] * 6}}})
        s = RoomTimes()
        s.plan(farmsetup.times())
        s.tables[3].harvests, s.tables[3].takes, s.tables[3].real = [time.time()], 44.55 * M, 44.55 * M
        s.save(os.path.join(self.dir, "schedule.json"))
        v = self.app.farm_info()["timers"][3]
        self.assertEqual((round(v["real"] / M), v["fix"], round(v["grow"] / M)), (45, ("fan", "pump"), 45))
        farmsetup.save({"tables": {"3": {"pots": ["epic"] * 6, "fan": True, "pump": True}}})
        self.assertIsNone(self.app.farm_info()["timers"][3]["fix"])

    def test_forgetting_the_base_and_defaults_keep_it(self):
        farmsetup.save({"tables": {"3": FULL}})
        with mock.patch.object(self.app, "LEARNED", os.path.join(self.dir, "learned.json")):
            self.app.forget_base()
        self.assertTrue(farmsetup.load()["tables"]["3"]["lamp"])


if __name__ == "__main__":
    unittest.main()
