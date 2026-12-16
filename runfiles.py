"""Keeps the runs folder from filling the disk.

Every screenshot the bot takes is saved (that's how problems get found), and a 6-hour run saved 36,000 of
them: 11 GB. So:
- prune_runs(): only the newest KEEP_RUNS run folders (named YYYYMMDD-HHMMSS) stay; older ones are deleted.
  The newest open-safe screenshot is copied to runs/_safe/ first: the app reads the safe's $ from it.
- FrameKeeper: inside a run, only the newest KEEP_EVERYDAY everyday frames (scanning, walking, checking
  tables, waiting) stay. Event frames (harvests, bag checks, safe visits, calibration) are all kept.
"""
import collections
import glob
import os
import re
import shutil

KEEP_RUNS = 3
KEEP_EVERYDAY = 3000  # about the last 30 minutes, ~1 GB
EVENT_TAGS = {"_pre_e", "_harvesting", "_bag", "_safe", "_open_safe", "_safe_done", "_goto_safe",
              "_goto_safe_lamps", "_goto_safe_nw", "_compass", "_cal", "_end",
              "_door", "_safe_prompt"}  # door checks are kept: proof each door was seen shut
RUN_NAME = re.compile(r"\d{8}-\d{6}$")
FRAME_NAME = re.compile(r"(\d+)(.*)\.jpg$")
SAFE_FRAME = "_safe_done.jpg"


def everyday(name):
    """True for a frame file that may be thrown away when it gets old (not an event frame)."""
    m = FRAME_NAME.match(name)
    return bool(m) and m.group(2) not in EVENT_TAGS


def frame_number(name):
    m = FRAME_NAME.match(name)
    return int(m.group(1)) if m else -1


def run_dirs(runs):
    """Run folders, oldest first (their names are their start times)."""
    return sorted(d for d in glob.glob(os.path.join(runs, "*"))
                  if RUN_NAME.match(os.path.basename(d)) and os.path.isdir(d))


def size_of(folder):
    total = 0
    for root, _, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def keep_safe_frame(runs, doomed):
    """Copy the newest open-safe screenshot out of folders about to be deleted."""
    found = []
    for f in glob.glob(os.path.join(runs, "*", "*" + SAFE_FRAME)):
        try:
            found.append((os.path.getmtime(f), f))
        except OSError:
            pass
    if not found:
        return
    newest = max(found)[1]
    if os.path.dirname(newest) in doomed:
        dst = os.path.join(runs, "_safe")
        os.makedirs(dst, exist_ok=True)
        shutil.copy2(newest, os.path.join(dst, "last" + SAFE_FRAME))  # copy2 keeps the time it was taken


def trim_frames(folder, keep=KEEP_EVERYDAY):
    """Delete everyday frames in a finished run folder, all but the newest `keep`. Returns bytes freed."""
    try:
        names = [n for n in os.listdir(folder) if everyday(n)]
    except OSError:
        return 0
    names.sort(key=frame_number)
    freed = 0
    for n in names[:max(0, len(names) - keep)]:
        p = os.path.join(folder, n)
        try:
            size = os.path.getsize(p)
            os.remove(p)
            freed += size
        except OSError:
            pass
    return freed


def prune_runs(runs, keep=KEEP_RUNS, current=None, trim=KEEP_EVERYDAY):
    """Delete all but the newest `keep` run folders and trim everyday frames in the kept ones (except
    `current`, the run being written now: its FrameKeeper does that). Returns (folders deleted, bytes freed)."""
    keep = max(1, keep)
    dirs = run_dirs(runs)
    old, kept = dirs[:-keep], dirs[-keep:]
    if old:
        keep_safe_frame(runs, set(old))
    freed = 0
    for d in old:
        freed += size_of(d)
        shutil.rmtree(d, ignore_errors=True)
    cur = os.path.normcase(os.path.abspath(current)) if current else None
    for d in kept:
        if os.path.normcase(os.path.abspath(d)) != cur:
            freed += trim_frames(d, trim)
    return len(old), freed


class FrameKeeper:
    """Remembers the everyday frames saved this run and deletes the oldest once there are more than `keep`."""

    def __init__(self, keep=KEEP_EVERYDAY):
        self.keep = keep
        self.paths = collections.deque()

    def saved(self, path):
        if not everyday(os.path.basename(path)):
            return
        self.paths.append(path)
        while len(self.paths) > self.keep:
            try:
                os.remove(self.paths.popleft())
            except OSError:
                pass


if __name__ == "__main__":  # clean up now: python runfiles.py
    here = os.path.dirname(os.path.abspath(__file__))
    n, b = prune_runs(os.path.join(here, "runs"))
    print(f"deleted {n} old run folders, freed {b / 1e9:.1f} GB")
