"""Watch the ROB RUN window once per second while the bot runs (background screenshots only, no input).

Prints one line per *event*: state changes (ready tables, menus, safe/bag open), health dropping,
the screen not changing for a long time, and a heartbeat every 2 minutes. Every frame goes to a
rolling buffer runs/watch/ring/ (last 180 s); frames at events are kept in runs/watch/events/.
"""
import asyncio
import os
import shutil
import time

import cv2
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import inventory
from farm_bot import TOKEN, WP_URL, decode, detect

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "runs", "watch")
RING = os.path.join(ROOT, "ring")
EVENTS = os.path.join(ROOT, "events")
RING_N = 180


def health(img) -> int:
    """White health bar under the name, bottom left: ~206 px when full."""
    row = cv2.cvtColor(img[754:755, 30:245], cv2.COLOR_BGR2HSV)[0]
    return int((row[:, 2] > 150).sum())


def state(img) -> dict:
    d = detect(img)
    return {
        "ready": len(d["ready"]),
        "growing": len(d["growing"]),
        "harvest": bool(d["harvest_menu"]),
        "safe_prompt": inventory.safe_prompt(img),
        "safe_open": inventory.safe_open(img),
        "bag_open": inventory.bag_open(img),
    }


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


async def main():
    os.makedirs(RING, exist_ok=True)
    os.makedirs(EVENTS, exist_ok=True)
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(WP_URL, http_client=hc) as st:
            async with ClientSession(st[0], st[1]) as s:
                await s.initialize()
                r = await s.call_tool("select_window", {"process": "ROB RUN.exe"})
                txt = " ".join(c.text for c in r.content if c.type == "text")
                if "(ROB RUN.exe)" not in txt:
                    log(f"WATCH ERROR wrong window: {txt[:100]}")
                    return
                log("WATCH started")
                prev_state, prev_img, still_since, last_beat, hp_prev, n = None, None, time.time(), 0, None, 0
                frozen_reported = False
                while True:
                    t0 = time.time()
                    try:
                        r = await s.call_tool("screenshot", {})
                        img = decode(next(c.data for c in r.content if c.type == "image"))
                    except Exception as e:
                        log(f"WATCH ERROR screenshot failed: {e}")
                        await asyncio.sleep(2)
                        continue
                    n += 1
                    path = os.path.join(RING, f"{n % RING_N:03d}.jpg")
                    cv2.imwrite(path, img)
                    cv2.imwrite(os.path.join(ROOT, "latest.jpg"), img)
                    st_ = state(img)
                    hp = health(img)

                    def keep(tag):
                        dst = os.path.join(EVENTS, f"{time.strftime('%H%M%S')}_{tag}.jpg")
                        shutil.copy(path, dst)
                        return os.path.basename(dst)

                    if prev_state is not None and st_ != prev_state:
                        changed = {k: v for k, v in st_.items() if prev_state.get(k) != v}
                        log(f"STATE {changed} -> {keep('state')}")
                    if hp_prev is not None and hp < hp_prev - 8 and not (st_["safe_open"] or st_["bag_open"]):
                        log(f"ALERT HEALTH dropped {hp_prev} -> {hp} -> {keep('health')}")
                    if hp < 30 and not (st_["safe_open"] or st_["bag_open"]):
                        log(f"ALERT HEALTH very low ({hp}), maybe dead -> {keep('lowhp')}")
                    if prev_img is not None and float(cv2.absdiff(img, prev_img).mean()) > 1.5:
                        still_since = time.time()
                        frozen_reported = False
                    elif time.time() - still_since > 240 and not frozen_reported:
                        log(f"NOTE screen unchanged for 4 min (bot waiting for plants?) -> {keep('still')}")
                        frozen_reported = True
                    if time.time() - last_beat > 120:
                        log(f"BEAT {st_} hp={hp}")
                        last_beat = time.time()
                    prev_state, prev_img = st_, img
                    hp_prev = hp if not (st_["safe_open"] or st_["bag_open"]) else hp_prev
                    await asyncio.sleep(max(0.0, 1.0 - (time.time() - t0)))


if __name__ == "__main__":
    asyncio.run(main())
