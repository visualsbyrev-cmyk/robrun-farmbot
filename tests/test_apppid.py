"""Ending the app (Task Manager) must take the bot and the in-game overlay with it (apppid.py)."""
import os
import subprocess
import sys
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = ("import sys, time; sys.path.insert(0, %r); from apppid import app_gone\n"
         "print(app_gone(), flush=True); sys.stdin.readline(); time.sleep(0.3); print(app_gone(), flush=True)") % HERE


class TestAppGone(unittest.TestCase):
    def run_check(self, env, end_app=None):
        p = subprocess.Popen([sys.executable, "-c", CHECK], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        before = p.stdout.readline().strip()
        if end_app:
            end_app()
        p.stdin.write("\n")
        p.stdin.flush()
        after = p.stdout.readline().strip()
        p.wait(timeout=10)
        return before, after

    def test_follows_the_app(self):
        app = subprocess.Popen([sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(30)"],
                               stdout=subprocess.PIPE, text=True)
        pid = int(app.stdout.readline())  # the interpreter's own pid (a venv launcher may sit in between)

        def end_app():
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
            app.wait(timeout=10)
            time.sleep(0.2)

        env = dict(os.environ, ROBRUN_APP_PID=str(pid))
        self.assertEqual(self.run_check(env, end_app), ("False", "True"))

    def test_not_started_by_the_app(self):
        env = {k: v for k, v in os.environ.items() if k != "ROBRUN_APP_PID"}
        self.assertEqual(self.run_check(env), ("False", "False"))


if __name__ == "__main__":
    unittest.main()
