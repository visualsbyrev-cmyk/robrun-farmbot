"""Tiny WindowPilot CLI for calibration: run tool calls in order, then screenshot + detect.

  .venv/Scripts/python.exe wp.py look dx=200 -- wait seconds=0.5
  .venv/Scripts/python.exe wp.py shot
Each step: <tool> key=value ...; steps separated by "--". Saves wp_last.jpg.
"""
import asyncio
import sys

import cv2
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from farm_bot import TOKEN, WP_URL, decode, detect, fmt


def parse(argv):
    steps, cur = [], []
    for a in argv + ["--"]:
        if a == "--":
            if cur:
                steps.append(cur)
            cur = []
        else:
            cur.append(a)
    out = []
    for st in steps:
        args = {}
        for kv in st[1:]:
            k, v = kv.split("=", 1)
            try:
                v = int(v)
            except ValueError:
                try:
                    v = float(v)
                except ValueError:
                    pass
            args[k] = v
        out.append((st[0], args))
    return out


async def main():
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(WP_URL, http_client=hc) as st:
            async with ClientSession(st[0], st[1]) as s:
                await s.initialize()
                await s.call_tool("select_window", {"process": "ROB RUN.exe"})
                for name, args in parse(sys.argv[1:]):
                    if name == "shot":
                        continue
                    r = await s.call_tool(name, args)
                    print(name, args, "->", " ".join(c.text for c in r.content if c.type == "text")[:120])
                await asyncio.sleep(0.4)
                r = await s.call_tool("screenshot", {})
                img = decode(next(c.data for c in r.content if c.type == "image"))
                cv2.imwrite("wp_last.jpg", img)
                h, wd = img.shape[:2]
                ok = "OK (16:9)" if abs(wd / h - 1430 / 804) <= 0.02 else "NOT 16:9: see AGENTS.md"
                print(f"screenshot {wd}x{h} -> {ok}; saved wp_last.jpg")
                print(fmt(detect(img)) if ok.startswith("OK") and (wd, h) == (1430, 804) else "(detection skipped: frame is not 1430x804)")


asyncio.run(main())
