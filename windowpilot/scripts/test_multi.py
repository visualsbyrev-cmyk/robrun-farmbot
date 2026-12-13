"""End-to-end test for several Claudes at once: separate MCP clients, each with its own window.

usage: python scripts/test_multi.py [port=47823]
Opens two throwaway OFF-SCREEN windows shown without activation (scripts/_testwin.py), so it never
touches your real apps and never steals focus from what you're doing.
"""
import asyncio
import os
import subprocess
import sys
from contextlib import AsyncExitStack

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 47823
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = open(os.path.expanduser("~/.windowpilot/token"), encoding="utf-8").read().strip()
HERE = os.path.dirname(os.path.abspath(__file__))
failures: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("  PASS  " if ok else "  FAIL  ") + what)
    if not ok:
        failures.append(what)


async def connect(stack: AsyncExitStack, name: str | None):
    """One MCP client = one Claude. name=None: identified by process, like a real Claude session."""
    headers = {"Authorization": f"Bearer {TOKEN}"}
    if name:
        headers["X-WindowPilot-Pilot"] = name
    hc = await stack.enter_async_context(httpx2.AsyncClient(headers=headers, timeout=60))
    streams = await stack.enter_async_context(streamable_http_client(f"{BASE}/mcp", http_client=hc))
    s = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
    await s.initialize()
    tag = name or "process"

    async def call(tool, **args):
        res = await s.call_tool(tool, args)
        text = " ".join(c.text for c in res.content if c.type == "text")
        print(f"    [{tag}] {'ERR ' if res.is_error else ''}{tool} {args} -> {text[:140]!r}")
        return res.is_error, text
    return call


def first_id(text: str) -> int:
    return int(text[1:text.index("]")])


async def main() -> None:
    wins = [subprocess.Popen([sys.executable, os.path.join(HERE, "_testwin.py"), t, "120"],
                             stdout=subprocess.PIPE, text=True) for t in ("WP Test A", "WP Test B")]
    try:
        (h_a, _), (h_b, _) = [tuple(map(int, w.stdout.readline().split())) for w in wins]
        async with AsyncExitStack() as st:
            a = await connect(st, "alpha")
            b = await connect(st, "beta")
            me = await connect(st, None)

            print("own windows")
            err, t = await a("select_window", hwnd=h_a)
            check(not err and "alpha" in t, "alpha takes window A")
            err, t = await b("select_window", hwnd=h_b)
            check(not err and "beta" in t, "beta takes window B")
            err, t = await b("select_window", hwnd=h_a)
            check(err and "another Claude" in t, "beta is refused alpha's window")
            err, t = await b("select_window", title="WP Test")
            check(not err and "WP Test B" in t, "title match skips windows other Claudes hold")
            err, t = await a("get_target")
            check(not err and '"you": "alpha"' in t and "beta" in t, "get_target shows you + the other Claude")

            print("actions go to each Claude's own window")
            ids = {}
            for call_, who in ((a, "alpha"), (b, "beta")):
                err, t = await call_("find_elements", control_type="Edit")
                ids[who] = first_id(t)
                err, t = await call_("set_element_text", element_id=ids[who], text=f"hello from {who}")
                check(not err, f"{who} sets its text box")
            for call_, who in ((a, "alpha"), (b, "beta")):
                err, t = await call_("get_element_text", element_id=ids[who])
                check(t == f"hello from {who}", f"{who}'s window has {who}'s text")
            err, t = await a("get_element_text", element_id=ids["beta"])
            check(err and "different window" in t, "alpha can't use an element from beta's window")
            err, t = await a("screenshot")
            check(not err and "WP Test A" in t, "alpha's screenshot is window A")
            err, t = await b("screenshot")
            check(not err and "WP Test B" in t, "beta's screenshot is window B")

            print("a Claude identified by its process (no name header)")
            err, t = await me("get_target")
            check(not err and "No window selected for you" in t and "alpha" in t, "process client is a separate Claude")
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}) as hc:
                stt = (await hc.get(f"{BASE}/api/state")).json()
            mine = [p for p in stt["pilots"] if p["via"] in ("script", "mcp")]
            check(bool(mine) and (not os.environ.get("CLAUDE_PID") or str(mine[-1]["pid"]) == os.environ["CLAUDE_PID"]),
                  f"process client traced to its Claude (CLAUDE_PID={os.environ.get('CLAUDE_PID')}): "
                  f"{[(p['label'], p['via'], p['pid']) for p in mine]}")
            err, t = await me("list_windows", filter="WP Test")
            check("\talpha\t" in t and "\tbeta\t" in t, "list_windows shows who holds what")

            print("release and hand over")
            err, t = await a("release_window")
            check(not err and "Released" in t, "alpha releases A")
            err, t = await b("select_window", hwnd=h_a)
            check(not err and "WP Test A" in t, "beta can now take A")

            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}) as hc:
                stt = (await hc.get(f"{BASE}/api/state")).json()
                labels = {p["label"]: p["target"].get("title", "") for p in stt["pilots"]}
                check(labels.get("beta") == "WP Test A" and "alpha" in labels, f"app state lists the Claudes: {labels}")

                print("the user picks a window in the app")
                await hc.post(f"{BASE}/api/select", json={"hwnd": h_b, "pilot": ""})
                gamma = await connect(st, "gamma")
                err, t = await gamma("get_target")
                check(not err and "WP Test B" in t and '"picked_by": "user"' in t, "next Claude adopts the user's pick")
                alpha_id = next(p["id"] for p in stt["pilots"] if p["label"] == "alpha")
                r = await hc.post(f"{BASE}/api/select", json={"hwnd": h_b, "pilot": alpha_id})
                check(r.status_code == 200, "user can give a window to a specific Claude")
                err, t = await a("get_target")
                check('"title": "WP Test B"' in t, "alpha now has the window the user gave it")
                err, t = await gamma("get_target")
                check("No window selected for you" in t, "the Claude it was moved from no longer has it")
    finally:
        for w in wins:
            w.kill()
    print("\nALL PASSED" if not failures else f"\n{len(failures)} FAILED: {failures}")
    sys.exit(1 if failures else 0)


asyncio.run(main())
