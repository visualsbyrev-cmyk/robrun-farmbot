"""Timing benchmarks for every decision step. Sends NO input to the game.

  .venv/Scripts/python.exe bench.py            # offline (saved frames + Qwen) + live screenshot if the window is free
  .venv/Scripts/python.exe bench.py --offline  # skip WindowPilot
"""
import argparse
import asyncio
import glob
import os
import statistics as st
import time

import cv2

import farm_bot as fb
import inventory as inv

HERE = os.path.dirname(os.path.abspath(__file__))


def bench(name, fn, args_list, reps=1):
    ts = []
    for a in args_list:
        for _ in range(reps):
            t = time.perf_counter()
            fn(a)
            ts.append((time.perf_counter() - t) * 1000)
    ts.sort()
    p95 = ts[min(len(ts) - 1, int(len(ts) * 0.95))]
    print(f"  {name:<34} n={len(ts):>3}  median {st.median(ts):8.1f} ms   p95 {p95:8.1f} ms   max {ts[-1]:8.1f} ms")
    return st.median(ts)


def offline():
    frames = sorted(glob.glob(os.path.join(HERE, "runs", "*", "*.jpg")))[:60]
    imgs = [i for i in (cv2.imread(f) for f in frames) if i is not None and i.shape[:2] == (804, 1430)]
    print(f"\nOFFLINE (CPU vision, {len(imgs)} saved frames)")
    bench("detect() icons+menus", fb.detect, imgs)
    bench("  find ready icon only", lambda i: fb.find(i, fb.TPL["ready"], fb.ICON_SCALES, fb.ICON_THRESH), imgs)
    bench("  find harvest menu only", lambda i: fb.find(i, fb.TPL["harvest_menu"], fb.MENU_SCALES, fb.MENU_THRESH), imgs)
    bench("safe_open()", inv.safe_open, imgs)
    bench("bag_open()", inv.bag_open, imgs)
    bench("safe_prompt()", inv.safe_prompt, imgs)
    bench("find_safe_door()", inv.find_safe_door, imgs)
    bench("find_blueprint()", inv.find_blueprint, imgs)
    bag = [cv2.imread(os.path.join(HERE, "bagcheck.jpg"))]
    bench("bag_summary() (bag open)", inv.bag_summary, bag, reps=5)
    bench("cv2.imwrite frame log (jpg)", lambda i: cv2.imwrite(os.path.join(HERE, "runs", "_bench.jpg"), i), imgs[:20])
    os.remove(os.path.join(HERE, "runs", "_bench.jpg"))

    print("\nQWEN (local Ollama)")
    q = imgs[:6]
    inv._qwen(q[0], inv._ASK_FOUND)  # warm-up / model load
    bench("qwen yes/no (safe visible?)", lambda i: inv._qwen(i, inv._ASK_FOUND), q)
    bench("qwen bbox (safe box)", lambda i: inv._qwen(i, inv._ASK_BOX), q)
    bench("qwen_find_tables()", inv.qwen_find_tables, q)
    small = [cv2.resize(i, (715, 402), interpolation=cv2.INTER_AREA) for i in q]
    bench("qwen_find_tables() at half size", inv.qwen_find_tables, small)


async def live():
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    print("\nLIVE (WindowPilot, screenshots only, no input)")
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {fb.TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(fb.WP_URL, http_client=hc) as s_:
            async with ClientSession(s_[0], s_[1]) as s:
                await s.initialize()
                r = await s.call_tool("select_window", {"process": "ROB RUN.exe"})
                txt = " ".join(c.text for c in r.content if c.type == "text")
                if r.is_error:
                    print("  skipped:", txt[:160])
                    return
                shot, dec = [], []
                for _ in range(15):
                    t = time.perf_counter()
                    r = await s.call_tool("screenshot", {})
                    t2 = time.perf_counter()
                    img = fb.decode(next(c.data for c in r.content if c.type == "image"))
                    shot.append((t2 - t) * 1000)
                    dec.append((time.perf_counter() - t2) * 1000)
                print(f"  screenshot round trip      median {st.median(shot):7.1f} ms   max {max(shot):7.1f} ms")
                print(f"  jpeg decode                median {st.median(dec):7.1f} ms   ({img.shape[1]}x{img.shape[0]})")
                await s.call_tool("release_window", {})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args()
    offline()
    if not a.offline:
        try:
            asyncio.run(live())
        except Exception as e:
            print("  live skipped:", e)

