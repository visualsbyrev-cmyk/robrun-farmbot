"""A slow or busy PC: "Show it my storage" gave up after 20 seconds on a friend's PC, the first time after an update, and
showed the whole command as its message (2026-12-24)."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import app  # noqa: E402
import run  # noqa: E402


class TestSlowPc(unittest.TestCase):
    def test_the_button_loads_only_what_it_needs(self):
        """mcp took longer to load than everything else together, and reading a picture doesn't need it."""
        code = ("import app, capture, inventory, learned, minimap, prompt, farm_bot, sys; "
                "print([m for m in ('mcp', 'httpx2') if m in sys.modules], callable(farm_bot.compass_heading))")
        r = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.stdout.strip(), "[] True", r.stderr)

    def test_too_slow_says_what_to_do(self):
        with mock.patch.object(run, "token"), \
                mock.patch.object(app.subprocess, "run", side_effect=subprocess.TimeoutExpired(["C:/x/python.exe"], 90)) as r:
            ok, msg = app.teach_safe()
        self.assertFalse(ok)
        self.assertGreaterEqual(r.call_args.kwargs["timeout"], 60)
        self.assertIn("try again", msg)
        for code in ("python", "Command", "import", "\\"):
            self.assertNotIn(code, msg)

    def test_before_the_very_first_start(self):
        """Nothing was ever started on this PC: the button must still get as far as looking for the game."""
        with tempfile.TemporaryDirectory() as home:
            env = {"USERPROFILE": home, "HOME": home}
            code = ("import app, os, sys; app.PY = sys.executable; import run; "
                    "assert run.WP_HOME.startswith(os.environ['USERPROFILE']); print(app.teach_safe()[1])")
            r = subprocess.run([sys.executable, "-c", code], cwd=HERE, env={**os.environ, **env}, capture_output=True,
                               text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        for word in ("Error", "token", "Errno"):
            self.assertNotIn(word, r.stdout)

    def _engine(self, ready_after, dies_after=None):
        """start_engine with a helper that answers after so many seconds (on a clock that isn't real)."""
        now = [0.0]
        proc = mock.Mock()
        proc.poll = lambda: 1 if dies_after is not None and now[0] >= dies_after else None
        with mock.patch.object(run.time, "sleep", side_effect=lambda s: now.__setitem__(0, now[0] + s)), \
                mock.patch.object(run.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(run.subprocess, "Popen", return_value=proc), \
                mock.patch.object(run, "open", mock.mock_open(), create=True), \
                mock.patch.object(run, "healthy", side_effect=lambda tok: now[0] >= ready_after):
            try:
                return run.start_engine("t" * 32) is proc, now[0]
            except SystemExit as e:
                return str(e), now[0]

    def test_start_waits_for_a_slow_helper(self):
        self.assertEqual(self._engine(40)[0], True)

    def test_start_gives_up_at_last(self):
        said, t = self._engine(10_000)
        self.assertIn("didn't start", said)
        self.assertLess(t, 120)

    def test_a_crashed_helper_is_noticed_at_once(self):
        said, t = self._engine(10_000, dies_after=1)
        self.assertIn("didn't start", said)
        self.assertLess(t, 3)


if __name__ == "__main__":
    unittest.main()
