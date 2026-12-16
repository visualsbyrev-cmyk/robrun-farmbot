"""The runs folder must not fill the disk: only the newest 3 runs stay, and only recent everyday frames."""
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import runfiles  # noqa: E402


def touch(path, data=b"x" * 10, mtime=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    if mtime:
        os.utime(path, (mtime, mtime))


class TestPruneRuns(unittest.TestCase):
    def setUp(self):
        self.runs = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.runs, True)

    def make_run(self, name, frames=(), mtime=None):
        d = os.path.join(self.runs, name)
        os.makedirs(d)
        for f in frames:
            touch(os.path.join(d, f), mtime=mtime)
        return d

    def test_keeps_newest_three_runs_only(self):
        names = ["20261213-080000", "20261214-063000", "20261215-044300", "20261215-071900", "20261215-200000"]
        for n in names:
            self.make_run(n, ["00001_scan.jpg"])
        other = self.make_run("exp-20261215-045909", ["00001_x.jpg"])  # not a farm run: left alone
        touch(os.path.join(self.runs, "live.log"))
        n, freed = runfiles.prune_runs(self.runs)
        self.assertEqual(n, 2)
        self.assertGreater(freed, 0)
        left = sorted(d for d in os.listdir(self.runs) if os.path.isdir(os.path.join(self.runs, d)))
        self.assertEqual(left, sorted(names[2:] + [os.path.basename(other)]))
        self.assertTrue(os.path.exists(os.path.join(self.runs, "live.log")))

    def test_newest_safe_screenshot_survives(self):
        """The app reads the safe's $ from the newest *_safe_done.jpg: it must outlive its run folder."""
        t = time.time() - 3600
        self.make_run("20261215-010000", ["00010_safe_done.jpg"], mtime=t)
        for n in ("20261215-020000", "20261215-030000", "20261215-040000"):
            self.make_run(n, ["00001_scan.jpg"])  # newer runs that never opened the safe
        runfiles.prune_runs(self.runs)
        kept = os.path.join(self.runs, "_safe", "last_safe_done.jpg")
        self.assertTrue(os.path.exists(kept))
        self.assertAlmostEqual(os.path.getmtime(kept), t, delta=2)  # still says when it was taken
        self.assertFalse(os.path.exists(os.path.join(self.runs, "20261215-010000")))

    def test_trims_everyday_frames_keeps_events(self):
        frames = [f"{i:05d}_scan.jpg" for i in range(1, 11)] + ["00004_pre_e.jpg", "00005_safe_done.jpg",
                                                                 "00006_harvesting.jpg", "timing.txt"]
        d = self.make_run("20261215-071931", frames)
        cur = self.make_run("20261215-090000", [f"{i:05d}_nav.jpg" for i in range(1, 6)])
        runfiles.prune_runs(self.runs, current=cur, trim=3)
        left = sorted(os.listdir(d))
        self.assertEqual(left, ["00004_pre_e.jpg", "00005_safe_done.jpg", "00006_harvesting.jpg",
                                "00008_scan.jpg", "00009_scan.jpg", "00010_scan.jpg", "timing.txt"])
        self.assertEqual(len(os.listdir(cur)), 5)  # the run being written is left to its FrameKeeper

    def test_frame_numbers_past_99999_sort_right(self):
        d = self.make_run("20261215-071931", ["99999_scan.jpg", "100000_scan.jpg", "100001_scan.jpg"])
        runfiles.trim_frames(d, keep=2)
        self.assertEqual(sorted(os.listdir(d)), ["100000_scan.jpg", "100001_scan.jpg"])


class TestFrameKeeper(unittest.TestCase):
    def test_deletes_oldest_everyday_frames_only(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        k = runfiles.FrameKeeper(keep=3)
        for i in range(1, 9):
            tag = "_pre_e" if i == 2 else "_goto_ready"
            p = os.path.join(d, f"{i:05d}{tag}.jpg")
            touch(p)
            k.saved(p)
        self.assertEqual(sorted(os.listdir(d)), ["00002_pre_e.jpg", "00006_goto_ready.jpg",
                                                 "00007_goto_ready.jpg", "00008_goto_ready.jpg"])

    def test_event_tags(self):
        self.assertFalse(runfiles.everyday("00012_safe_done.jpg"))
        self.assertFalse(runfiles.everyday("00012_goto_safe.jpg"))
        self.assertTrue(runfiles.everyday("00012_goto_ready.jpg"))
        self.assertTrue(runfiles.everyday("00012.jpg"))  # see() with no tag
        self.assertFalse(runfiles.everyday("timing.txt"))


if __name__ == "__main__":
    unittest.main()
