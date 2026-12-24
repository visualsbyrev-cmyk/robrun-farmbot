"""The PC stands still for a while right when a harvest is started (2026-12-24 13:30: out of memory, 22 s). The time the
harvest gets counts from the key, not from before the standstill."""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import farm  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def perf_counter(self):
        return self.t

    def time(self):
        return self.t + 5e8

    async def sleep(self, s):
        self.t += s


class TestStandstill(unittest.TestCase):
    def harvest(self, stall):
        """(how long after the key the bot stayed, was it seen to start, when it was booked - when the key went down)."""
        c, bot = Clock(), farm.Bot.__new__(farm.Bot)
        key = []

        async def press_e():
            c.t += 0.35 + stall
            key.append(c.t)
            c.t += 0.1

        async def see(tag="", **k):
            c.t += 0.15
            done = c.t - key[0] > 5.8
            return "bar" if 0.2 < c.t - key[0] < 5.8 else "none", {"table_menu": [1], "harvest_menu": [] if done else [1]}
        bot.press_e, bot.see, bot._t = press_e, see, lambda *a: None

        async def go():
            now = c.time()
            t0, now = await bot.press_harvest(now)
            started = await bot.harvest_started(t0)
            await bot.wait_harvest(22.0, early_exit=True, t0=t0)
            return started, now
        with mock.patch.object(farm, "time", c), mock.patch.object(farm.asyncio, "sleep", c.sleep), \
                mock.patch.object(farm, "harvest_bar", lambda img: 1e9 if img == "bar" else 0), mock.patch("builtins.print"):
            started, now = asyncio.run(go())
        return c.t - key[0], started, now - 5e8 - key[0]

    def test_no_standstill(self):
        stayed, started, booked = self.harvest(0)
        self.assertTrue(started)
        self.assertTrue(6.5 < stayed < 9, stayed)
        self.assertLess(abs(booked), 1.1)

    def test_standstill(self):
        stayed, started, booked = self.harvest(22.5)
        self.assertTrue(started)
        self.assertTrue(6.5 < stayed < 9, stayed)  # (it was 0.1 s: off to the next table, and the harvest cut off)
        self.assertLess(abs(booked), 1.1)


if __name__ == "__main__":
    unittest.main()
