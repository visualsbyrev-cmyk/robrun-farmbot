"""The bug report zip: what goes in, what must never go in, and that it fits in a Discord message."""
import json
import os
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402
import bugreport  # noqa: E402


class TestBugReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.runs = os.path.join(self.dir, "runs")
        os.makedirs(self.runs)
        p = mock.patch.multiple(app, HERE=self.dir, RUNS=self.runs, LOG=os.path.join(self.runs, "live.log"),
                                ERR=os.path.join(self.runs, "live.err"), OLD_LOGS=os.path.join(self.runs, "old_logs"),
                                LEARNED=os.path.join(self.dir, "learned.json"))
        p.start()
        self.addCleanup(p.stop)

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def make(self, frames=80, limit=bugreport.LIMIT):
        d = os.path.join(self.runs, "20261218-010000")
        os.makedirs(d, exist_ok=True)
        img = cv2.resize(np.random.default_rng(1).integers(0, 255, (100, 178, 3), np.uint8), (1430, 804))
        for i in range(frames):
            p = os.path.join(d, f"{i:05d}_scan.jpg")
            cv2.imwrite(p, img)
            os.utime(p, (1.7e9 + i * 10,) * 2)
        home = os.path.expanduser("~")
        self.write(app.LOG, f"screens saved to {home}\\x\nhello from {os.path.basename(home)}, key SECRETTOKEN123\n")
        self.write(os.path.join(self.dir, "settings.json"), json.dumps({"path": home + "\\y"}))
        self.write(os.path.join(self.dir, "learned.json.bak"), "{}")
        return bugreport.make(self.dir, {"version": "1.2.3"}, secrets=("SECRETTOKEN123",), out_dir=self.dir, limit=limit)

    def test_whats_in_it_and_whats_taken_out(self):
        z = zipfile.ZipFile(self.make())
        names = z.namelist()
        self.assertTrue({"live.log", "settings.json", "report.json", "learned.json.bak"} <= set(names))
        text = "".join(z.read(n).decode("utf-8") for n in names if not n.endswith(".jpg"))
        self.assertNotIn(os.path.basename(os.path.expanduser("~")).lower(), text.lower())
        self.assertNotIn("SECRETTOKEN123", text)
        self.assertIn("1.2.3", text)
        self.assertGreaterEqual(len([n for n in names if n.startswith("screens/")]), bugreport.SHARP + 20)

    def test_fits_in_a_discord_message(self):
        p = self.make(60, limit=1_500_000)
        self.assertLess(os.path.getsize(p), 1_600_000)
        self.assertIsNone(zipfile.ZipFile(p).testzip())

    def test_works_with_nothing_there(self):
        p = bugreport.make(self.dir, {}, out_dir=self.dir)
        self.assertIn("report.json", zipfile.ZipFile(p).namelist())

    def test_the_button(self):
        self.make(5)
        with mock.patch.object(bugreport, "desktop", return_value=self.dir), mock.patch.object(bugreport, "show") as show:
            ok, msg = app.bug_report()
        self.assertTrue(ok, msg)
        path = show.call_args[0][0]
        self.assertIn(os.path.basename(path), msg)
        info = json.loads(zipfile.ZipFile(path).read("report.json"))
        self.assertEqual((info["version"], info["state"]), (app.UPDATE["current"], "stopped"))
        self.assertNotIn(app.TOKEN, "".join(zipfile.ZipFile(path).read(n).decode("utf-8")
                                            for n in zipfile.ZipFile(path).namelist() if not n.endswith(".jpg")))

    def test_the_last_logs_survive_a_new_start(self):
        for i in range(7):
            self.write(app.LOG, f"session {i}")
            os.utime(app.LOG, (1.7e9 + i * 60,) * 2)
            app.keep_old_log()
        got = sorted(os.listdir(app.OLD_LOGS))
        self.assertEqual(len(got), 5)
        with open(os.path.join(app.OLD_LOGS, got[-1])) as f:
            self.assertEqual(f.read(), "session 6")
        names = zipfile.ZipFile(bugreport.make(self.dir, {}, out_dir=self.dir)).namelist()
        self.assertIn("earlier/" + got[-1], names)


if __name__ == "__main__":
    unittest.main()
