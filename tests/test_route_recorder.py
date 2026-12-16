"""Base tab > Your other safes: recording the way in the app, for players who never ran the tools by hand."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402

ROUTE = [{"walk": [1, 2]}, {"door": {"a": [0, 0, 90], "b": [1, 0, 270]}}, {"walk": [3, 4]},
         {"safe": {"kind": "large_safe", "pos": [5, 5], "facing": 0}},
         {"door": {"a": [6, 6, 0], "b": [6, 7, 180]}}, {"safe": {"kind": "small_safe", "pos": [8, 8], "facing": 0}}]


class FakeProc:
    def __init__(self, code):
        self.code = code

    def wait(self):
        return self.code

    def poll(self):
        return self.code


class TestRouteRecorder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runs = self.tmp.name
        self.patches = [mock.patch.object(app, "RUNS", self.runs)]
        for p in self.patches:
            p.start()
        self.rec = app.RouteRecorder()
        self.rec.stopfile = os.path.join(self.runs, "walk-stop.txt")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_summary_counts_doors_and_safes(self):
        self.assertEqual(app.route_summary(ROUTE), {"doors": 2, "safes": 2})
        self.assertEqual(app.route_summary([]), {"doors": 0, "safes": 0})

    def test_refuses_while_the_bot_runs(self):
        with mock.patch.object(app.BOT, "running", return_value=True):
            ok, msg = self.rec.start()
        self.assertFalse(ok)
        self.assertIn("Stop the bot", msg)
        self.assertEqual(self.rec.state, "idle")

    def test_refuses_before_the_bot_knows_the_grow_room(self):
        import learned
        with mock.patch.object(app.BOT, "running", return_value=False), \
                mock.patch("importlib.reload", side_effect=lambda m: m), \
                mock.patch.object(learned, "home", return_value=None):
            ok, msg = self.rec.start()
        self.assertFalse(ok)
        self.assertIn("Start farming first", msg)

    def test_bot_wont_start_while_recording(self):
        self.rec.state = "recording"
        with mock.patch.object(app, "RECORDER", self.rec), mock.patch.object(app.BOT, "running", return_value=False):
            ok, msg = app.BOT.start()
        self.assertFalse(ok)
        self.assertIn("Finish recording", msg)

    def test_learned_walk_is_reported_and_old_walks_go(self):
        import learned
        old = os.path.join(self.runs, "walk-20260101-000000")
        new = os.path.join(self.runs, "walk-20260102-000000")
        os.makedirs(old)
        os.makedirs(new)
        self.rec.proc, self.rec.dir, self.rec.state = FakeProc(0), new, "recording"
        done = subprocess.CompletedProcess([], 0, "saved to learned.json\n", "")
        with mock.patch.object(subprocess, "run", return_value=done), \
                mock.patch("importlib.reload", side_effect=lambda m: m), \
                mock.patch.object(learned, "storage_route", return_value=ROUTE):
            self.rec._finish()
        self.assertEqual(self.rec.state, "idle")
        self.assertTrue(self.rec.ok)
        self.assertIn("2 doors, 2 safes", self.rec.msg)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))

    def test_a_walk_that_cant_be_learned_says_why(self):
        good = os.path.join(self.runs, "walk-20260101-000000")  # the walk the current route came from
        failed = os.path.join(self.runs, "walk-20260102-000000")
        os.makedirs(good)
        os.makedirs(failed)
        self.rec.proc, self.rec.dir, self.rec.state = FakeProc(0), failed, "recording"
        bad = subprocess.CompletedProcess([], 1, "", "Traceback...\nno safe was opened on this walk\n")
        with mock.patch.object(subprocess, "run", return_value=bad):
            self.rec._finish()
        self.assertTrue(os.path.exists(good))
        self.assertFalse(os.path.exists(failed))
        self.assertFalse(self.rec.ok)
        self.assertIn("no safe was opened on this walk", self.rec.msg)
        self.assertEqual(self.rec.state, "idle")

    def test_recorder_that_failed_to_start_says_why(self):
        with open(os.path.join(self.runs, "walk.log"), "w", encoding="utf-8") as f:
            f.write("ROB RUN isn't open.\n")
        self.rec.proc, self.rec.state = FakeProc(1), "recording"
        self.rec._finish()
        self.assertFalse(self.rec.ok)
        self.assertEqual(self.rec.msg, "ROB RUN isn't open.")

    def test_stop_drops_the_stop_file(self):
        self.rec.state = "recording"
        self.rec.stop()
        self.assertTrue(os.path.exists(self.rec.stopfile))


if __name__ == "__main__":
    unittest.main()
