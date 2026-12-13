"""WindowPilot engine: background window control for Claude.

Serves two things on 127.0.0.1 (one port, one secret token):
  /mcp   - the MCP endpoint Claude Code connects to (streamable HTTP)
  /api/* - a small control API the WindowPilot desktop app uses

Every request must come from localhost with `Authorization: Bearer <token>`,
so websites and other programs can't drive your desktop through it.

Several Claudes at once: every Claude Code session (and any script it runs from its shell) is a
"pilot" with its OWN target window, so two Claudes can drive two windows side by side. A window one
Claude controls can't be taken by another. procs.py tells the callers apart.
"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import inspect
import io
import json
import logging
import math
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
logging.getLogger("comtypes").setLevel(logging.WARNING)

import winapi  # noqa: E402

winapi.make_dpi_aware()  # before anything reads coordinates

from mcp.server.mcpserver import Context, Image, MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import JSONResponse, Response  # noqa: E402

import procs  # noqa: E402
from state import STALE_AFTER, STATE, Pilot  # noqa: E402

# --------------------------------------------------------------- workers
_com_keepalive = []


def _init_com():
    import uiautomation as auto
    _com_keepalive.append(auto.UIAutomationInitializerInThread())


# All tool bodies run on ONE thread: UI Automation is COM and hates thread hopping. It also means
# two Claudes' actions never interleave (no half-typed text, no fighting over foreground input).
EXEC = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wp-com", initializer=_init_com)
# Live-view frames for the app get their own thread so they never queue behind tools.
FRAMES = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wp-frames")


class Blocked(RuntimeError):
    """Refused by a user setting (pause, lock, foreground off) or another Claude's window."""


# ---------------------------------------------------------- per-call context
class _Call:
    """What one tool call is doing: who called, and what to show in the app."""
    __slots__ = ("pilot", "note", "marker")

    def __init__(self):
        self.pilot: Pilot | None = None
        self.note = ""
        self.marker: tuple[int, int] | None = None


_tls = threading.local()
_DEBUG = bool(os.environ.get("WP_DEBUG"))
_SID_PILOT: dict[str, str] = {}   # MCP session id -> pilot key, learned from calls traced to a Claude process


def P() -> Pilot:
    """The Claude making the current tool call (only valid inside a tool body)."""
    return _tls.call.pilot


def _mark(x: float, y: float) -> None:
    _tls.call.marker = (int(x), int(y))


def _note(text: str) -> None:
    _tls.call.note = text or ""


def _identify(ctx: Context | None) -> Pilot:
    """Which Claude is calling (see procs.py)."""
    req = None
    try:
        req = ctx.request_context.request if ctx is not None else None
    except Exception:
        req = None
    headers = getattr(req, "headers", None) or {}
    name = (headers.get("x-windowpilot-pilot") or "").strip()[:40]
    if name:  # explicit name from a client (tests, custom scripts)
        return STATE.pilot(f"hdr:{name.lower()}", "header", name=name)
    client = getattr(req, "client", None)
    server = (getattr(req, "scope", None) or {}).get("server")
    sid = headers.get("mcp-session-id")
    if client and server:
        cpid = procs.client_pid(int(client[1]), int(server[1]))
        agent = procs.agent_of(cpid)
        if _DEBUG:
            print(f"identify: client={client} server={server} pid={cpid} agent={agent} "
                  f"sid={headers.get('mcp-session-id')}", file=sys.stderr, flush=True)
        if agent:
            apid, started, _exe = agent
            p = STATE.pilot(f"proc:{apid}:{started}", "mcp" if apid == cpid else "script", apid, started)
            if sid:
                _SID_PILOT[sid] = p.key
            return p
    if sid:
        # A call we couldn't trace (its parent chain broke and CLAUDE_PID wasn't readable): if this MCP session was
        # already traced to a Claude, it's that Claude (helper scripts keep one session id across calls).
        known = STATE.pilots.get(_SID_PILOT.get(sid, ""))
        if known is not None:
            known.last_seen = time.time()
            return known
        return STATE.pilot(f"mcp:{sid}", "session")
    return STATE.pilot("shared", "shared")


def _stale(p: Pilot) -> bool:
    """Gone (its Claude process exited) or, when we can't check the process, idle for long."""
    if p.pid:
        return not procs.alive(p.pid, p.started)
    return time.time() - p.last_seen > STALE_AFTER


_last_prune = 0.0


def _prune(force: bool = False) -> None:
    """Forget Claudes whose session ended, freeing their windows."""
    global _last_prune
    now = time.time()
    if not force and now - _last_prune < 5:
        return
    _last_prune = now
    for p in list(STATE.pilots.values()):
        if p.pid and not procs.alive(p.pid, p.started):
            STATE.drop(p, "session ended")
        elif not p.pid and now - p.last_seen > (6 * 3600 if p.hwnd else 10 * 60):
            STATE.drop(p, "idle")
        elif p.hwnd and not winapi.is_window(p.hwnd):
            _release(p, "closed")


def _defaults(name: str) -> dict:
    fn = globals().get(name)
    try:
        return {k: p.default for k, p in inspect.signature(fn).parameters.items()
                if p.default is not inspect.Parameter.empty}
    except Exception:
        return {}


def _summary(args: dict, defaults: dict | None = None) -> str:
    parts = []
    defaults = defaults or {}
    for k, v in args.items():
        if k in defaults and v == defaults[k]:
            continue
        if v is None or v == "" or v is False or (k == "mode" and v == "background"):
            continue
        if k in ("button",) and v == "left":
            continue
        if k == "clicks" and v == 1:
            continue
        if isinstance(v, str):
            v = v if len(v) <= 48 else v[:47] + "…"
            parts.append(f"{k}={v!r}")
        elif isinstance(v, float) and v.is_integer():
            parts.append(f"{k}={int(v)}")
        else:
            parts.append(f"{k}={v}")
    return ", ".join(parts)


async def call(name: str, args: dict, fn, ctx: Context | None = None):
    """Run a tool body on the COM thread as the calling Claude, and record it in the activity feed."""
    args = {k: v for k, v in args.items() if k not in ("body", "ctx")}
    summary = _summary(args, _defaults(name))
    c = _Call()

    def run():
        _tls.call = c
        c.pilot = _identify(ctx)
        c.pilot.last_tool = time.time()
        return fn()

    t0 = time.perf_counter()
    STATE.last_tool = time.time()
    try:
        result = await asyncio.get_running_loop().run_in_executor(EXEC, run)
    except Exception as e:
        STATE.event("tool", tool=name, summary=summary,
                    status="blocked" if isinstance(e, Blocked) else "error",
                    error=str(e)[:400], ms=round((time.perf_counter() - t0) * 1000),
                    **(c.pilot.tag() if c.pilot else {}))
        raise ToolError(str(e) or type(e).__name__) from e
    ev = {"tool": name, "summary": summary, "status": "ok",
          "ms": round((time.perf_counter() - t0) * 1000), **c.pilot.tag()}
    if c.marker:
        ev["x"], ev["y"] = c.marker
    if c.note:
        ev["label"] = c.note[:120]
    if name == "find_elements" and isinstance(result, str):
        n = 0 if result.startswith("No matching") else result.count("\n") + 1
        ev["result"] = f"{n} match{'es' if n != 1 else ''}"
    STATE.event("tool", **ev)
    return result


# ------------------------------------------------------------------ helpers
MAX_EDGE = 1568
MAX_PIXELS = 1_150_000
Mode = Literal["background", "foreground"]
Button = Literal["left", "right", "middle"]


def _fit_scale(w: int, h: int) -> float:
    if w <= 0 or h <= 0:  # minimized windows report a 0x0 client area
        return 1.0
    return min(1.0, MAX_EDGE / max(w, h), math.sqrt(MAX_PIXELS / max(1, w * h)))


def _jpeg(img, q=85) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=q)
    return buf.getvalue()


def _encode(img, fmt="JPEG") -> Image:
    if fmt == "JPEG":
        return Image(data=_jpeg(img), format="jpeg")
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return Image(data=buf.getvalue(), format="png")


def _ago(t: float) -> str:
    s = max(0, time.time() - t)
    return f"{int(s)}s ago" if s < 90 else f"{int(s // 60)}m ago" if s < 5400 else f"{s / 3600:.1f}h ago"


def _adopt_default(p: Pilot) -> None:
    """A Claude without a window takes the one the user picked in the app for 'the next Claude'."""
    with STATE.lock:
        h = STATE.default_pick
        if not h:
            return
        STATE.default_pick = 0
    if not winapi.is_window(h):
        return
    other = STATE.holder(h, p)
    if other and not _stale(other):
        return
    if other:
        _release(other, "taken")
    set_target(p, h, "user")


def _require_target() -> int:
    p = P()
    if not p.hwnd:
        _adopt_default(p)
    if not p.hwnd:
        raise RuntimeError(f"No window selected for you ({p.label}). Call list_windows, then select_window. "
                           "Every Claude session has its own window; the user can also pick one for you "
                           "in the WindowPilot app.")
    if not winapi.is_window(p.hwnd):
        _release(p, "closed")
        raise RuntimeError("Your window was closed. Select another one.")
    return p.hwnd


def _require_active() -> int:
    hwnd = _require_target()
    if STATE.paused:
        raise Blocked("PAUSED by the user in WindowPilot. Do not retry; ask the user to press "
                      "Resume when they want you to continue.")
    return hwnd


def _require_foreground_ok(mode: str) -> None:
    if mode == "foreground" and not STATE.settings.get("allow_foreground", True):
        raise Blocked("Foreground input is turned off in WindowPilot settings. Use background "
                      "mode or UI Automation, or ask the user to allow foreground input.")


def _to_client(x: float, y: float) -> tuple[int, int]:
    s = P().scale or 1.0
    return round(x / s), round(y / s)


def _to_shot_fn(hwnd: int):
    ox, oy = winapi.client_origin(hwnd)
    s = P().scale or 1.0
    return lambda sx, sy: (round((sx - ox) * s), round((sy - oy) * s))


def _ensure_scale(p: Pilot) -> None:
    if p.hwnd:
        w, h = winapi.client_size(p.hwnd)
        p.scale = _fit_scale(w, h)


def _check_element(element_id: int) -> None:
    import uia
    own = uia.owner(element_id)
    if own and own != P().hwnd:
        raise ValueError(f"Element {element_id} belongs to a different window than yours. "
                         "Call get_ui_tree or find_elements again.")


def _pointer(element_id: int | None, x: float | None, y: float | None) -> tuple[int, int]:
    if element_id is not None:
        import uia
        _check_element(element_id)
        sx, sy = uia.element_center_screen(element_id)
        ox, oy = winapi.client_origin(P().hwnd)
        return sx - ox, sy - oy
    if x is None or y is None:
        raise ValueError("Give x and y (screenshot pixels) or element_id.")
    return _to_client(x, y)


def set_target(p: Pilot, hwnd: int, by: str) -> dict:
    import win32gui
    with STATE.lock:
        p.hwnd = hwnd
        p.title = win32gui.GetWindowText(hwnd)
        p.by = by
    _ensure_scale(p)
    info = target_info(hwnd)
    STATE.event("target", by=by, **info, **p.tag())
    return info


def _release(p: Pilot, by: str) -> None:
    """by: claude | user | closed | taken"""
    with STATE.lock:
        if not p.hwnd:
            return
        hwnd, title = p.hwnd, p.title
        p.hwnd, p.title, p.by = 0, "", ""
    STATE.event("target", by=by, hwnd=0, released=hwnd, title=title, **p.tag())


def target_info(hwnd: int) -> dict:
    if not hwnd or not winapi.is_window(hwnd):
        return {"hwnd": 0}
    import win32gui
    w, h = winapi.client_size(hwnd)
    path = winapi.process_path(hwnd)
    return {"hwnd": hwnd, "title": win32gui.GetWindowText(hwnd),
            "process": path.rsplit("\\", 1)[-1], "path": path,
            "width": w, "height": h, "minimized": bool(win32gui.IsIconic(hwnd))}


def pilot_info(p: Pilot) -> dict:
    return {"id": p.id, "n": p.n, "label": p.label, "via": p.via, "pid": p.pid, "by": p.by,
            "created": p.created, "last_seen": p.last_seen, "last_tool": p.last_tool,
            "target": target_info(p.hwnd)}


# ------------------------------------------------------------------ server
mcp = MCPServer(
    "window-pilot",
    instructions=(
        "WindowPilot controls a desktop window in the background, so the user can keep working. "
        "Each Claude session has its OWN selected window (other Claude sessions may be driving other "
        "windows at the same time). The user can also pick your window in the WindowPilot app. "
        "Workflow: get_target (you may already have one) -> list_windows -> select_window -> "
        "screenshot / get_ui_tree -> act.\n"
        "Prefer UI Automation (get_ui_tree / find_elements, then invoke_element, set_element_text, "
        "get_element_text): it is exact, needs no focus and works on modern apps (Calculator, "
        "Settings, Office, Chrome). Use click/type_text/press_key with coordinates from the latest "
        "screenshot when an element is not in the tree. All x/y are in screenshot pixels.\n"
        "Background input (default) does not move the user's mouse or take focus, but some apps "
        "(UWP apps like Calculator, games, some Chromium content) ignore it, and modifier combos "
        "like ctrl+s are unreliable. If an action has no effect, verify with a screenshot, then "
        "retry with mode='foreground', which briefly focuses the window and gives focus and the "
        "cursor back.\n"
        "If a tool says PAUSED, locked, turned off, or that another Claude has the window, stop and "
        "ask the user; never work around it."
    ),
)


# ---- windows -------------------------------------------------------------
@mcp.tool()
async def list_windows(ctx: Context, filter: str = "") -> str:
    """List visible top-level windows (hwnd, process, title). `filter` matches title or process.
    The `claude` column shows windows that you or another Claude session already control."""
    def body():
        me = P()
        f = filter.lower()
        wins = [w for w in winapi.list_windows()
                if (not f or f in w["title"].lower() or f in w["process"].lower())
                and w["title"] != "WindowPilot"]
        held = {p.hwnd: p for p in list(STATE.pilots.values()) if p.hwnd}

        def who(h):
            p = held.get(h)
            return "" if p is None else "you" if p is me else p.label

        lines = [f"{w['hwnd']}\t{w['process']}\t{who(w['hwnd'])}\t{'[min] ' if w['minimized'] else ''}{w['title']}"
                 for w in wins]
        return "hwnd\tprocess\tclaude\ttitle\n" + "\n".join(lines) if lines else "No windows match."
    return await call("list_windows", locals(), body, ctx)


@mcp.tool()
async def get_target(ctx: Context) -> str:
    """Show which window is selected for YOU (the user may have picked it in the app), and which
    windows other Claude sessions are controlling."""
    def body():
        me = P()
        if not me.hwnd:
            _adopt_default(me)
        others = [f"{p.label}: {p.title!r}" for p in list(STATE.pilots.values()) if p is not me and p.hwnd]
        if not me.hwnd or not winapi.is_window(me.hwnd):
            extra = f" Other Claudes: {'; '.join(others)}." if others else ""
            return f"No window selected for you ({me.label}).{extra}"
        info = target_info(me.hwnd)
        info["you"] = me.label
        info["picked_by"] = me.by
        if others:
            info["other_claudes"] = others
        return json.dumps(info)
    return await call("get_target", {}, body, ctx)


@mcp.tool()
async def select_window(ctx: Context, hwnd: int = 0, title: str = "", process: str = "", name: str = "") -> str:
    """Choose the window YOU control: by hwnd, or the first match of a title / process substring.
    All later tools act only on this window. Windows another Claude session controls are refused.
    `name` optionally labels you in the WindowPilot app (e.g. your task: "X DMs")."""
    def body():
        me = P()
        _prune(force=True)
        target = 0
        if hwnd:
            if not winapi.is_window(hwnd):
                raise ValueError(f"hwnd {hwnd} is not a window.")
            target = hwnd
        else:
            t, p = title.lower(), process.lower()
            if not t and not p:
                raise ValueError("Give hwnd, title or process.")
            matches = [w["hwnd"] for w in winapi.list_windows()
                       if w["title"] != "WindowPilot"
                       and (not t or t in w["title"].lower()) and (not p or p in w["process"].lower())]
            if not matches:
                raise ValueError("No window matches. Call list_windows.")
            free = [h for h in matches if not STATE.holder(h, me)]
            target = (free or matches)[0]
        if (STATE.settings.get("lock_target") and me.hwnd and target != me.hwnd
                and winapi.is_window(me.hwnd)):
            raise Blocked(f"The user locked your window to {me.title!r} in WindowPilot. "
                          "Ask them to unlock it or pick the window themselves.")
        other = STATE.holder(target, me)
        if other:
            if not _stale(other):
                raise Blocked(f"{other.label}, another Claude session, is controlling that window "
                              f"(last action {_ago(other.last_tool or other.last_seen)}). Pick a different "
                              "window, or ask the user to reassign it in the WindowPilot app.")
            _release(other, "taken")
        if name.strip():
            me.name = name.strip()[:40]
        info = set_target(me, target, "claude")
        note = " It is MINIMIZED: call restore_window before taking screenshots." if info["minimized"] else ""
        return (f"Selected hwnd {target}: {info['title']!r} ({info['process']}), "
                f"client {info['width']}x{info['height']}. You are {me.label} in WindowPilot.{note}")
    return await call("select_window", locals(), body, ctx)


@mcp.tool()
async def release_window(ctx: Context) -> str:
    """Let go of your window (when you're done with it) so another Claude or the user can use it."""
    def body():
        me = P()
        if not me.hwnd:
            return "You had no window."
        if STATE.settings.get("lock_target") and winapi.is_window(me.hwnd):
            # releasing would leave no window, and select_window only checks the lock while you hold one
            raise Blocked(f"The user locked your window to {me.title!r} in WindowPilot. "
                          "Ask them to unlock it or release it from the app.")
        title = me.title
        _release(me, "claude")
        return f"Released {title!r}."
    return await call("release_window", {}, body, ctx)


@mcp.tool()
async def restore_window(ctx: Context) -> str:
    """Un-minimize your window WITHOUT focusing it (minimized windows can't be captured)."""
    def body():
        hwnd = _require_active()
        winapi.restore_no_activate(hwnd)
        time.sleep(0.3)
        _ensure_scale(P())
        return "Restored (not focused)."
    return await call("restore_window", {}, body, ctx)


# ---- seeing ----------------------------------------------------------------
@mcp.tool()
async def screenshot(ctx: Context) -> list:
    """Capture your window's client area, even when other windows cover it.
    Coordinates for click/drag/scroll are pixels of THIS image."""
    def body():
        hwnd = _require_target()
        me = P()
        img = winapi.capture_client(hwnd)
        w, h = img.size
        s = _fit_scale(w, h)
        me.scale = s
        if s < 1:
            img = img.resize((round(w * s), round(h * s)))
        import win32gui
        me.title = win32gui.GetWindowText(hwnd)
        info = (f"{me.title[:80]!r}: client {w}x{h}, image {img.width}x{img.height} "
                f"(scale {s:.3f}). Use image pixel coordinates.")
        return [info, _encode(img)]
    return await call("screenshot", {}, body, ctx)


@mcp.tool()
async def zoom(ctx: Context, x0: int, y0: int, x1: int, y1: int) -> list:
    """Full-resolution crop of a region (given in screenshot pixels) for reading small text."""
    def body():
        hwnd = _require_target()
        img = winapi.capture_client(hwnd)
        a, b = _to_client(x0, y0)
        c, d = _to_client(x1, y1)
        crop = img.crop((min(a, c), min(b, d), max(a, c), max(b, d)))
        if crop.width < 2 or crop.height < 2:
            raise ValueError("Region too small.")
        up = min(4.0, MAX_EDGE / max(crop.size))
        if up > 1:
            crop = crop.resize((round(crop.width * up), round(crop.height * up)))
        return [f"Zoomed region ({x0},{y0})-({x1},{y1}). Coordinates for actions still use the "
                f"normal screenshot, not this zoom.", _encode(crop, "PNG")]
    return await call("zoom", locals(), body, ctx)


@mcp.tool()
async def list_displays(ctx: Context) -> str:
    """List monitors (index, position, size)."""
    return await call("list_displays", {}, lambda: json.dumps(winapi.list_displays(), indent=1), ctx)


@mcp.tool()
async def screenshot_display(ctx: Context, index: int = 0) -> list:
    """View-only capture of a whole monitor (to find windows or see context). Input tools act on
    your selected window, not on displays."""
    def body():
        img, _ = winapi.capture_display(index)
        w, h = img.size
        s = _fit_scale(w, h)
        if s < 1:
            img = img.resize((round(w * s), round(h * s)))
        return [f"Display {index}: {w}x{h} shown at {img.width}x{img.height}. View only.", _encode(img)]
    return await call("screenshot_display", locals(), body, ctx)


# ---- UI Automation ---------------------------------------------------------
@mcp.tool()
async def get_ui_tree(ctx: Context, max_depth: int = 12, max_nodes: int = 400, include_offscreen: bool = False) -> str:
    """Accessibility tree of your window: [id] Type 'Name' value=… @centerX,centerY.
    Centers are in screenshot pixels. Use ids with invoke_element / set_element_text /
    get_element_text / click(element_id=…). Ids expire when the UI changes; re-read then."""
    def body():
        import uia
        hwnd = _require_target()
        _ensure_scale(P())
        return uia.tree(hwnd, _to_shot_fn(hwnd), max_depth, max_nodes, include_offscreen)
    return await call("get_ui_tree", locals(), body, ctx)


@mcp.tool()
async def find_elements(ctx: Context, text: str = "", control_type: str = "", limit: int = 30, exact: bool = False) -> str:
    """Search your window's UI for elements whose name/automation id/value contains
    `text`, optionally filtered by control_type (Button, Edit, MenuItem, ListItem, CheckBox,
    Hyperlink, TabItem, Document, Text …). exact=True matches the element name exactly."""
    def body():
        import uia
        hwnd = _require_target()
        _ensure_scale(P())
        return uia.find(hwnd, _to_shot_fn(hwnd), text or None, control_type or None, limit, exact)
    return await call("find_elements", locals(), body, ctx)


@mcp.tool()
async def invoke_element(
    ctx: Context,
    element_id: int,
    action: Literal["default", "invoke", "toggle", "select", "expand", "collapse", "focus"] = "default",
) -> str:
    """Press / toggle / select / expand an element through UI Automation. No mouse, no focus
    change. 'default' picks the element's natural action."""
    def body():
        import uia
        hwnd = _require_active()
        _check_element(element_id)
        _note(uia.label(element_id))
        try:
            sx, sy = uia.element_center_screen(element_id)
            ox, oy = winapi.client_origin(hwnd)
            _mark(sx - ox, sy - oy)
        except Exception:
            pass
        return uia.invoke(element_id, action)
    return await call("invoke_element", locals(), body, ctx)


@mcp.tool()
async def set_element_text(ctx: Context, element_id: int, text: str) -> str:
    """Replace the whole value of an editable element (text box, combo box) via UI Automation."""
    def body():
        import uia
        _require_active()
        _check_element(element_id)
        _note(uia.label(element_id))
        return uia.set_text(element_id, text)
    return await call("set_element_text", locals(), body, ctx)


@mcp.tool()
async def get_element_text(ctx: Context, element_id: int) -> str:
    """Read the full text of an element (document body, text field, label)."""
    def body():
        import uia
        _require_target()
        _check_element(element_id)
        return uia.get_text(element_id)
    return await call("get_element_text", locals(), body, ctx)


# ---- pointer -------------------------------------------------------------
@mcp.tool()
async def click(
    ctx: Context,
    x: float | None = None,
    y: float | None = None,
    element_id: int | None = None,
    button: Button = "left",
    clicks: int = 1,
    mode: Mode = "background",
    modifiers: str = "",
) -> str:
    """Click at (x, y) in screenshot pixels, or at the center of element_id.
    clicks=2 for double-click, 3 for triple. mode='foreground' uses real input as a fallback.
    modifiers (foreground only): keys held during the click, e.g. 'ctrl' or 'shift'."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok(mode)
        if modifiers and mode != "foreground":
            raise ValueError("modifiers need mode='foreground'.")
        cx, cy = _pointer(element_id, x, y)
        if element_id is not None:
            import uia
            _note(uia.label(element_id))
        if mode == "foreground":
            winapi.fg_click(hwnd, cx, cy, button, clicks, modifiers)
        else:
            winapi.bg_click(hwnd, cx, cy, button, clicks)
        _mark(cx, cy)
        where = f"element [{element_id}]" if element_id is not None else f"({x},{y})"
        return f"Clicked {where}."
    return await call("click", locals(), body, ctx)


@mcp.tool()
async def move_mouse(ctx: Context, x: float, y: float) -> str:
    """Hover at (x, y) in screenshot pixels (background; does not move your real cursor)."""
    def body():
        hwnd = _require_active()
        cx, cy = _to_client(x, y)
        winapi.bg_move(hwnd, cx, cy)
        _mark(cx, cy)
        return "ok"
    return await call("move_mouse", locals(), body, ctx)


@mcp.tool()
async def drag(ctx: Context, x0: float, y0: float, x1: float, y1: float, mode: Mode = "background") -> str:
    """Left-button drag from (x0,y0) to (x1,y1), screenshot pixels."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok(mode)
        a, b = _to_client(x0, y0)
        c, d = _to_client(x1, y1)
        (winapi.fg_drag if mode == "foreground" else winapi.bg_drag)(hwnd, a, b, c, d)
        _mark(c, d)
        return "ok"
    return await call("drag", locals(), body, ctx)


@mcp.tool()
async def scroll(ctx: Context, x: float, y: float, down: int = 3, right: int = 0, mode: Mode = "background") -> str:
    """Scroll at (x, y). `down` notches (negative = up), `right` notches (negative = left)."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok(mode)
        cx, cy = _to_client(x, y)
        (winapi.fg_scroll if mode == "foreground" else winapi.bg_scroll)(hwnd, cx, cy, down, right)
        _mark(cx, cy)
        return "ok"
    return await call("scroll", locals(), body, ctx)


# ---- keyboard ------------------------------------------------------------
@mcp.tool()
async def type_text(ctx: Context, text: str, mode: Mode = "background") -> str:
    """Type text into whatever control has focus inside your window (click a field
    first). For replacing a field's whole contents, set_element_text is more reliable."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok(mode)
        if mode == "foreground":
            winapi.fg_type(hwnd, text)
        else:
            winapi.bg_type(hwnd, text)
        return f"Typed {len(text)} chars."
    return await call("type_text", locals(), body, ctx)


@mcp.tool()
async def press_key(ctx: Context, keys: str, mode: Mode = "background") -> str:
    """Press a key or combo, e.g. 'enter', 'tab', 'ctrl+s', 'alt+f4', 'shift+tab', 'f5'.
    Modifier combos are unreliable in background mode; use mode='foreground' if nothing happens."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok(mode)
        (winapi.fg_key if mode == "foreground" else winapi.bg_key)(hwnd, keys)
        return "ok"
    return await call("press_key", locals(), body, ctx)


@mcp.tool()
async def hold_key(ctx: Context, keys: str, seconds: float = 1.0) -> str:
    """Hold a key or combo down for `seconds` (max 10), then release. Foreground only:
    briefly focuses your window. For games: 'w' to walk forward, 'shift+w' to sprint,
    'e' for hold-to-interact. Sends real scan codes."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok("foreground")
        s = max(0.02, min(float(seconds), 10.0))
        winapi.fg_hold(hwnd, keys, s)
        return f"held {keys} for {s:.2f}s"
    return await call("hold_key", locals(), body, ctx)


@mcp.tool()
async def look(ctx: Context, dx: int, dy: int = 0, duration: float = 0.25) -> str:
    """Turn a game camera: relative mouse movement of dx/dy raw mouse counts (positive dx =
    right, positive dy = down), spread over `duration` seconds (max 5). Foreground only.
    Counts are not pixels: calibrate by comparing screenshots before and after."""
    def body():
        hwnd = _require_active()
        _require_foreground_ok("foreground")
        d = max(0.0, min(float(duration), 5.0))
        winapi.fg_look(hwnd, int(dx), int(dy), d)
        return f"looked dx={dx} dy={dy} over {d:.2f}s"
    return await call("look", locals(), body, ctx)


# ---- misc ------------------------------------------------------------------
@mcp.tool()
async def wait(seconds: float = 1.0) -> str:
    """Wait for the app to update (max 30 s)."""
    await asyncio.sleep(max(0.0, min(seconds, 30.0)))
    return "ok"


@mcp.tool()
async def read_clipboard(ctx: Context) -> str:
    """Read text from the clipboard (shared with the user and every Claude)."""
    return await call("read_clipboard", {}, winapi.read_clipboard, ctx)


@mcp.tool()
async def write_clipboard(ctx: Context, text: str) -> str:
    """Put text on the clipboard (shared with the user and every Claude)."""
    def body():
        _require_active()
        winapi.write_clipboard(text)
        return "ok"
    return await call("write_clipboard", locals(), body, ctx)


# ================================================================ control API
def _json(data, status=200):
    return JSONResponse(data, status_code=status)


def _snapshot() -> dict:
    _prune()
    with STATE.lock:
        pilots = sorted(STATE.pilots.values(), key=lambda p: p.n)
        dp = STATE.default_pick
    if dp and not winapi.is_window(dp):
        STATE.default_pick = dp = 0
    return {
        "pilots": [pilot_info(p) for p in pilots],
        "default_pick": target_info(dp),
        "paused": STATE.paused,
        "settings": STATE.settings,
        "seq": STATE.seq,
        "last_mcp": STATE.last_mcp,
        "last_tool": STATE.last_tool,
        "now": time.time(),
    }


@mcp.custom_route("/api/state", methods=["GET"])
async def api_state(request: Request) -> Response:
    return _json(await asyncio.get_running_loop().run_in_executor(FRAMES, _snapshot))


@mcp.custom_route("/api/events", methods=["GET"])
async def api_events(request: Request) -> Response:
    since = int(request.query_params.get("since", "0"))
    return _json(STATE.events_since(since))


@mcp.custom_route("/api/windows", methods=["GET"])
async def api_windows(request: Request) -> Response:
    wins = await asyncio.get_running_loop().run_in_executor(FRAMES, winapi.list_windows)
    return _json([w for w in wins if w["title"] != "WindowPilot"])


@mcp.custom_route("/api/displays", methods=["GET"])
async def api_displays(request: Request) -> Response:
    return _json(winapi.list_displays())


def _user_select(pilot_id: str, hwnd: int) -> tuple[dict, int]:
    """The user picks a window for one Claude (pilot_id), or for the next Claude (no pilot_id)."""
    if hwnd and not winapi.is_window(hwnd):
        return {"error": "not a window"}, 400
    if not pilot_id:
        STATE.default_pick = hwnd
        if hwnd:
            STATE.event("target", by="user", pending=True, **target_info(hwnd))
        else:
            STATE.event("target", by="user", pending=True, hwnd=0)
        return target_info(hwnd), 200
    p = STATE.by_id(pilot_id)
    if p is None:
        return {"error": "that Claude is gone"}, 404
    if not hwnd:
        _release(p, "user")
        return {"hwnd": 0}, 200
    other = STATE.holder(hwnd, p)
    if other:  # the user's word wins: move the window
        _release(other, "user")
    return set_target(p, hwnd, "user"), 200


@mcp.custom_route("/api/select", methods=["POST"])
async def api_select(request: Request) -> Response:
    body = await request.json()
    hwnd = int(body.get("hwnd", 0) or 0)
    pid = str(body.get("pilot", "") or "")
    data, status = await asyncio.get_running_loop().run_in_executor(FRAMES, _user_select, pid, hwnd)
    return _json(data, status)


def _hwnd_for(pilot_id: str) -> int:
    if pilot_id:
        p = STATE.by_id(pilot_id)
        return p.hwnd if p else 0
    return STATE.default_pick


@mcp.custom_route("/api/restore", methods=["POST"])
async def api_restore(request: Request) -> Response:
    body = await request.json()
    hwnd = _hwnd_for(str(body.get("pilot", "") or ""))
    if hwnd and winapi.is_window(hwnd):
        winapi.restore_no_activate(hwnd)
    return _json({"ok": True})


@mcp.custom_route("/api/pause", methods=["POST"])
async def api_pause(request: Request) -> Response:
    body = await request.json()
    paused = bool(body.get("paused", True))
    if paused != STATE.paused:
        STATE.paused = paused
        STATE.event("pause", paused=paused, source=body.get("source", "app"))
    return _json({"paused": STATE.paused})


@mcp.custom_route("/api/settings", methods=["POST"])
async def api_settings(request: Request) -> Response:
    body = await request.json()
    changed = {k: bool(v) for k, v in body.items() if k in STATE.settings}
    STATE.settings.update(changed)
    STATE.save_settings()
    if changed:
        STATE.event("settings", **changed)
    return _json(STATE.settings)


def _frame(mode: str, index: int, max_edge: int, pilot_id: str):
    if mode == "display":
        img, _ = winapi.capture_display(index)
        cw, ch = img.size
    else:
        hwnd = _hwnd_for(pilot_id)
        if not hwnd or not winapi.is_window(hwnd):
            return None, 0, 0, "No window selected"
        try:
            img = winapi.capture_client(hwnd)
        except Exception as e:
            return None, 0, 0, str(e)
        cw, ch = img.size
    s = min(1.0, max_edge / max(img.size))
    if s < 1:
        img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))))
    return _jpeg(img, 78), cw, ch, ""


@mcp.custom_route("/api/frame", methods=["GET"])
async def api_frame(request: Request) -> Response:
    q = request.query_params
    mode = q.get("mode", "window")
    index = int(q.get("index", "0"))
    max_edge = max(200, min(2560, int(q.get("max", "1600"))))
    pilot_id = q.get("pilot", "")
    data, cw, ch, err = await asyncio.get_running_loop().run_in_executor(
        FRAMES, _frame, mode, index, max_edge, pilot_id)
    if data is None:
        return _json({"error": err}, 404)
    return Response(data, media_type="image/jpeg",
                    headers={"X-Client-W": str(cw), "X-Client-H": str(ch), "Cache-Control": "no-store"})


@mcp.custom_route("/api/health", methods=["GET"])
async def api_health(request: Request) -> Response:
    return _json({"ok": True, "pid": os.getpid(), "multi": True})


# ==================================================================== guard
class Guard:
    """Only localhost, only with the token. Also notes when Claude is talking to /mcp."""

    def __init__(self, app, token: str):
        self.app = app
        self.auth = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            host = headers.get(b"host", b"").decode("latin-1").rsplit(":", 1)[0]
            origin = headers.get(b"origin")
            if host not in ("127.0.0.1", "localhost") or origin not in (None, b"null"):
                return await self._deny(send, 403, b"forbidden")
            if headers.get(b"authorization") != self.auth:
                return await self._deny(send, 401, b"missing or wrong token")
            if scope["path"].startswith("/mcp"):
                STATE.last_mcp = time.time()
        await self.app(scope, receive, send)

    @staticmethod
    async def _deny(send, status, msg):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": msg})


def _watch_parent(pid: int) -> None:
    """Exit when the desktop app that launched us goes away."""
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return
    k32.WaitForSingleObject(h, 0xFFFFFFFF)
    os._exit(0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("WP_PORT", "47823")))
    ap.add_argument("--parent", type=int, default=0)
    args = ap.parse_args()
    token = os.environ.get("WP_TOKEN") or ""
    if not token:
        tf = os.path.join(os.path.expanduser("~"), ".windowpilot", "token")
        token = open(tf, encoding="utf-8").read().strip()

    STATE.load_settings()
    if args.parent:
        threading.Thread(target=_watch_parent, args=(args.parent,), daemon=True).start()

    app = mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        host="127.0.0.1",
    )
    STATE.event("system", message="Engine started")

    import uvicorn
    uvicorn.run(Guard(app, token), host="127.0.0.1", port=args.port, log_level="warning",
                lifespan="on")


if __name__ == "__main__":
    main()
