"""The game's notice "YOUR BASE IS UNDER ATTACK!" (2026-12-24 14:55): it's only there for a few seconds, and the player's
phone has to ring. And: Stop while the bot stands in an open door must wait until that door is shut."""
import asyncio
import contextlib
import glob
import io
import os
import sys
import tempfile
import time
import unittest
import zipfile
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cv2  # noqa: E402
import app  # noqa: E402
import bugreport  # noqa: E402
import farm  # noqa: E402
import inventory  # noqa: E402

REAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "raid")


def world(seed=1):
    return cv2.resize(np.random.default_rng(seed).integers(40, 200, (20, 36, 3), np.uint8), (1430, 804))


def notice(text=True):
    img = world()
    img[201:246] = 228
    if text:
        img[206:242, 590:840] = inventory.ATTACK_TEXT[:, :, None]
    return img


class TestTheNotice(unittest.TestCase):
    def test_seen(self):
        self.assertTrue(inventory.under_attack(notice()))

    def test_anything_else(self):
        other = notice(text=False)
        cv2.putText(other, "NEW SERVER AVAILABLE", (560, 232), 0, 0.8, (0, 0, 0), 2)
        for img in (world(), notice(text=False), other, np.zeros((804, 1430, 3), np.uint8), np.full((804, 1430, 3), 228, np.uint8)):
            self.assertFalse(inventory.under_attack(img))

    def test_real_picture(self):
        fs = glob.glob(os.path.join(REAL, "*.jpg"))
        if not fs:
            self.skipTest("the pictures stay on the PC they were taken on")
        for f in fs:
            self.assertTrue(inventory.under_attack(cv2.imread(f)), f)


class TestTheBot(unittest.TestCase):
    def bot(self, shows):
        """A bot whose game shows the notice from second shows[0] to shows[1]; the clock only goes on while it sleeps."""
        now = [1000.0]
        bot = farm.Bot.__new__(farm.Bot)
        bot.looks = 0

        def grab(size):
            bot.looks += 1
            return (notice() if shows[0] <= now[0] - 1000 < shows[1] else world()), 1.0
        bot.cap = mock.Mock(grab_detection_frame=grab)

        async def sleep(s):
            now[0] += s

        async def here(f, *a):
            return f(*a)
        for p in (mock.patch.object(farm.time, "time", lambda: now[0]), mock.patch.object(farm.asyncio, "sleep", sleep),
                  mock.patch.object(farm.asyncio, "to_thread", here)):
            p.start()
            self.addCleanup(p.stop)
        return bot, now

    def out(self, co):
        with contextlib.redirect_stdout(io.StringIO()) as o:
            asyncio.run(co)
        return o.getvalue()

    def test_while_it_waits(self):
        bot, now = self.bot((3.1, 6))  # between two of its looks round, which are 10 s apart
        self.assertEqual(self.out(bot.rest(10)).count("YOUR BASE IS UNDER ATTACK"), 1)
        self.assertAlmostEqual(now[0], 1010, places=3)
        self.assertLessEqual(bot.looks, 5)

    def test_again_later(self):
        bot, _ = self.bot((0, 1e9))
        self.assertEqual(self.out(bot.rest(60)).count("UNDER ATTACK"), 1)  # one long notice
        bot.attacked -= 40
        self.assertEqual(self.out(bot.rest(3)).count("UNDER ATTACK"), 1)

    def test_without_its_own_pictures(self):
        bot, now = self.bot((0, 1e9))
        bot.cap = None
        self.assertEqual(self.out(bot.rest(10)), "")
        self.assertAlmostEqual(now[0], 1010, places=3)

    def test_the_app_shows_it(self):
        text = next(fn(None) for pat, fn, _ in app.FRIENDLY if __import__("re").search(pat, "*** YOUR BASE IS UNDER ATTACK ***"))
        self.assertEqual(text, "Your base is under attack!")


class Proc:
    """A bot that needs `secs` to stop."""
    def __init__(self, secs):
        self.t, self.killed = time.time() + secs, False

    def poll(self):
        return 1 if self.killed else 0 if time.time() > self.t else None

    def kill(self):
        self.killed = True


class TestStop(unittest.TestCase):
    def stop(self, secs, log):
        bot = app.Bot()
        bot.proc = Proc(secs)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(app, "CONTROL", os.path.join(d, "c")), \
                mock.patch.object(app, "read", lambda p: log):
            bot.stop(wait=0.3, door_wait=1.5)
        return bot.proc.killed

    def test_it_may_close_the_door_first(self):
        self.assertFalse(self.stop(0.8, "*** Stop pressed in the app: closing the open door first (F8 again = stop now) ***\n"))

    def test_but_not_for_ever(self):
        self.assertTrue(self.stop(9, "*** Stop pressed in the app: closing the open door first (F8 again = stop now) ***\n"))

    def test_a_bot_that_hangs(self):
        self.assertTrue(self.stop(9, "  walking to a ready table\n"))


class TestTheReport(unittest.TestCase):
    def test_telegram_stays_out_of_it(self):
        code = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "runs"))
            for name, text in (("telegram.json", '{"token": "locked"}'), ("runs/live.log", f"strange {code} my_farm_bot 555000111 end\n")):
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
            with zipfile.ZipFile(bugreport.make(d, {}, secrets=(code, "my_farm_bot", "555000111"), out_dir=d)) as z:
                self.assertNotIn("telegram.json", z.namelist())
                log = z.read("live.log").decode()
        self.assertIn("end", log)
        for s in (code[10:], "my_farm_bot", "555000111"):
            self.assertNotIn(s, log)


if __name__ == "__main__":
    unittest.main()
