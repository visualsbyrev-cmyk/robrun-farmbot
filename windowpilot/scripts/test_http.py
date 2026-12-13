"""End-to-end test: act as Claude Code and drive the running WindowPilot engine over HTTP.

Usage: python scripts/test_http.py
Needs the WindowPilot app running and a Calculator window open.
"""
import asyncio
import os

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOKEN = open(os.path.expanduser("~/.windowpilot/token"), encoding="utf-8").read().strip()
URL = "http://127.0.0.1:47823/mcp"


async def main():
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(URL, http_client=hc) as streams:
            async with ClientSession(streams[0], streams[1]) as s:
                await s.initialize()

                async def call(name, **args):
                    res = await s.call_tool(name, args)
                    text = " ".join(c.text for c in res.content if c.type == "text")
                    print(f"{'ERR ' if res.is_error else ''}{name} {args} -> {text[:160]}")
                    return text

                def eid(out):
                    return int(out[1:out.index("]")])

                await call("select_window", title="Calculator")
                if "MINIMIZED" in await call("get_target"):
                    pass
                await call("restore_window")
                await asyncio.sleep(0.5)
                await call("screenshot")
                await call("invoke_element", element_id=eid(await call("find_elements", text="Clear", control_type="Button", exact=True)))
                for name in ["One", "Two", "Multiply by", "Three", "Equals"]:
                    await call("invoke_element", element_id=eid(await call("find_elements", text=name, control_type="Button", exact=True)))
                    await asyncio.sleep(0.6)
                await call("find_elements", text="Display is")
                await call("click", x=150, y=429)  # background click: UWP ignores it, shows the ripple anyway


asyncio.run(main())
