"""Live experiments in the grow room (drives the game: stop the bot first).

  .venv\\Scripts\\python.exe tools\\exp.py look      # how fast can a camera turn be and still fully register?
  .venv\\Scripts\\python.exe tools\\exp.py harvest   # does turning the camera during a harvest cancel it?
  .venv\\Scripts\\python.exe tools\\exp.py walkharvest  # does a short step during a harvest cancel it?
"""
import asyncio
import os
import sys
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.chdir(HERE)

import httpx2  # noqa: E402
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402

import farm  # noqa: E402
from farm_bot import TOKEN, WP_URL, compass_heading, fmt  # noqa: E402


async def find_n(bot):
    for _ in range(8):
        img, _ = await bot.see("_exp")
        h = compass_heading(img)
        if h is not None and abs(h) < 60:
            return h
        await bot.call("look", dx=600, dy=0, duration=0.4)
        await asyncio.sleep(0.3)
    return None


async def exp_look(bot):
    """Turn +400 then -400 raw counts at shrinking durations; read degrees on the compass."""
    h0 = await find_n(bot)
    if h0 is None:
        print("compass N not found"); return
    print(f"start heading {h0:.1f}")
    for dur in (0.4, 0.25, 0.15, 0.1, 0.06, 0.03, 0.0):
        res = []
        for _ in range(2):
            img, _ = await bot.see("_exp"); a = compass_heading(img)
            t = time.perf_counter(); await bot.call("look", dx=400, dy=0, duration=dur); tc = time.perf_counter() - t
            await asyncio.sleep(0.35)
            img, _ = await bot.see("_exp"); b = compass_heading(img)
            await bot.call("look", dx=-400, dy=0, duration=dur)
            await asyncio.sleep(0.35)
            img, _ = await bot.see("_exp"); c = compass_heading(img)
            if None in (a, b, c):
                res.append("N lost"); continue
            res.append(f"+{b - a:.1f}deg back {c - b:.1f} (call {tc * 1000:.0f} ms)")
        print(f"duration {dur:.2f}s: " + " | ".join(res))


async def exp_look2(bot):
    """Big instant turns, and how soon after a turn the picture is settled."""
    h0 = await find_n(bot)
    if h0 is None:
        print("compass N not found"); return
    for dx, dur in ((1500, 0.0), (1500, 0.05), (-1500, 0.0)):
        img, _ = await bot.see("_exp"); a = compass_heading(img)
        await bot.call("look", dx=dx, dy=0, duration=dur)
        await asyncio.sleep(0.4)
        await bot.call("look", dx=-dx, dy=0, duration=dur)   # back (N may be off-compass at +77 deg)
        await asyncio.sleep(0.4)
        img, _ = await bot.see("_exp"); c = compass_heading(img)
        print(f"turn {dx} @ {dur}s and back: heading drift {None if None in (a, c) else round(c - a, 1)} deg")
    for settle in (0.0, 0.05, 0.12, 0.25, 0.4):
        img, _ = await bot.see("_exp"); a = compass_heading(img)
        await bot.call("look", dx=300, dy=0, duration=0.0)
        await asyncio.sleep(settle)
        img, _ = await bot.see("_exp"); b = compass_heading(img)
        await asyncio.sleep(0.5)
        img, _ = await bot.see("_exp"); c = compass_heading(img)
        await bot.call("look", dx=-300, dy=0, duration=0.0); await asyncio.sleep(0.4)
        print(f"settle {settle:.2f}s: immediately +{b - a:.1f} deg, final +{c - a:.1f} deg" if None not in (a, b, c) else "N lost")


async def wait_for_ready_table(bot, minutes=40):
    """Stand at a table with an active Harvest option (walks there with the bot's own goto)."""
    t_end = time.time() + minutes * 60
    while time.time() < t_end:
        img, d = await bot.see("_exp")
        if d["harvest_menu"]:
            return True
        if d["ready"]:
            await bot.goto("ready")
            continue
        if await bot.scan_around():
            continue
        print(f"  [{time.strftime('%H:%M:%S')}] no ready table yet, waiting 60 s")
        await asyncio.sleep(60)
    return False


async def exp_harvest(bot, action):
    if not await wait_for_ready_table(bot):
        print("no ready table came up"); return
    img, d = await bot.see("_exp_before")
    print("before:", fmt(d))
    await bot.press_e()
    t0 = time.perf_counter()
    await asyncio.sleep(1.0)
    if action == "turn":
        await bot.call("look", dx=500, dy=0, duration=0.2)     # look well away from the table
        await asyncio.sleep(1.0)
        img, d = await bot.see("_exp_away")
        print("looking away:", fmt(d))
        await asyncio.sleep(max(0.0, 8.5 - (time.perf_counter() - t0)))
        await bot.call("look", dx=-500, dy=0, duration=0.2)    # and back
    else:
        await bot.call("hold_key", keys="s", seconds=0.25)      # small step back
        await asyncio.sleep(max(0.0, 8.5 - (time.perf_counter() - t0)))
        await bot.call("hold_key", keys="w", seconds=0.25)
    await asyncio.sleep(1.0)
    img, d = await bot.see("_exp_after")
    print("after:", fmt(d), "| table menu:", bool(d["table_menu"]))
    if d["harvest_menu"]:
        print(f"RESULT: Harvest is still active -> the {action} CANCELLED the harvest")
    elif d["table_menu"]:
        print(f"RESULT: Harvest greyed out -> the harvest COMPLETED despite the {action}")
    else:
        print("RESULT: no table menu in view, check the saved _exp_after frame")


async def main(what):
    log_dir = os.path.join(HERE, "runs", "exp-" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(log_dir, exist_ok=True)
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(WP_URL, http_client=hc) as st:
            async with ClientSession(st[0], st[1]) as s:
                await s.initialize()
                bot = farm.Bot(s, log_dir)
                farm.BOT = bot
                _, txt = await bot.call("select_window", process="ROB RUN.exe")
                print(txt[:120])
                if what == "look2":
                    await exp_look2(bot)
                elif what == "look":
                    await exp_look(bot)
                elif what == "harvest":
                    await bot.calibrate_sensitivity(); await bot.level_camera()
                    await exp_harvest(bot, "turn")
                elif what == "walkharvest":
                    await bot.calibrate_sensitivity(); await bot.level_camera()
                    await exp_harvest(bot, "step")
    print("frames in", log_dir)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "look"))
