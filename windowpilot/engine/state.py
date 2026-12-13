"""State shared between MCP tools, the control API and the UI."""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field

HOME = os.path.join(os.path.expanduser("~"), ".windowpilot")
SETTINGS_FILE = os.path.join(HOME, "settings.json")

DEFAULT_SETTINGS = {
    "allow_foreground": True,   # tools may use mode="foreground" (briefly takes focus)
    "lock_target": False,       # a Claude can't switch away from the window it has
}

# A Claude that isn't a live process we can check (a script outside Claude, a header-named
# client) gives up its window to another Claude after this long without a tool call.
STALE_AFTER = 15 * 60


@dataclass
class Pilot:
    """One Claude session and the window it controls."""
    id: str                    # short id for the app ("p1")
    key: str                   # identity ("proc:<pid>:<start>", "hdr:<name>", "mcp:<sid>", "shared")
    n: int                     # 1, 2, 3 … in arrival order
    via: str                   # "mcp" (its own MCP connection), "script", "header", "session", "shared"
    pid: int = 0               # the Claude process, when known
    started: int = 0           # its creation time (guards pid reuse)
    name: str = ""             # a label the Claude gave itself (select_window name=…)
    hwnd: int = 0
    title: str = ""
    scale: float = 1.0         # screenshot px = client px * scale
    by: str = ""               # who picked the window: "claude" | "user"
    created: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    last_tool: float = 0.0

    @property
    def label(self) -> str:
        return self.name or f"Claude {self.n}"

    def tag(self) -> dict:
        """Fields stamped on events so the app can say which Claude did what."""
        return {"pilot": self.id, "plabel": self.label, "pn": self.n}


@dataclass
class State:
    paused: bool = False
    settings: dict = field(default_factory=lambda: dict(DEFAULT_SETTINGS))
    events: deque = field(default_factory=lambda: deque(maxlen=800))
    seq: int = 0
    last_mcp: float = 0.0              # last time an MCP request arrived
    last_tool: float = 0.0
    pilots: dict = field(default_factory=dict)   # key -> Pilot
    next_n: int = 0
    default_pick: int = 0              # window the user picked for the next Claude that needs one
    lock: threading.RLock = field(default_factory=threading.RLock)

    # ---------------------------------------------------------------- events
    def event(self, kind: str, **data) -> dict:
        with self.lock:
            self.seq += 1
            ev = {"seq": self.seq, "ts": int(time.time() * 1000), "kind": kind, **data}
            self.events.append(ev)
            return ev

    def events_since(self, since: int) -> list[dict]:
        with self.lock:
            return [e for e in self.events if e["seq"] > since]

    # ---------------------------------------------------------------- pilots
    def pilot(self, key: str, via: str, pid: int = 0, started: int = 0, name: str = "") -> Pilot:
        """The Pilot for an identity, created on first contact."""
        with self.lock:
            p = self.pilots.get(key)
            if p is None:
                self.next_n += 1
                p = Pilot(id=f"p{self.next_n}", key=key, n=self.next_n, via=via, pid=pid, started=started,
                          name=name)
                self.pilots[key] = p
                self.event("pilot", action="joined", via=via, **p.tag())
            p.last_seen = time.time()
            return p

    def by_id(self, pid: str) -> Pilot | None:
        with self.lock:
            return next((p for p in self.pilots.values() if p.id == pid), None)

    def holder(self, hwnd: int, exclude: Pilot | None = None) -> Pilot | None:
        """The other Claude that has this window, if any."""
        if not hwnd:
            return None
        with self.lock:
            return next((p for p in self.pilots.values() if p.hwnd == hwnd and p is not exclude), None)

    def drop(self, p: Pilot, reason: str) -> None:
        with self.lock:
            if self.pilots.get(p.key) is p:
                del self.pilots[p.key]
                self.event("pilot", action="left", reason=reason, hwnd=p.hwnd, title=p.title, **p.tag())

    # -------------------------------------------------------------- settings
    def load_settings(self) -> None:
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            self.settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
        except Exception:
            pass

    def save_settings(self) -> None:
        os.makedirs(HOME, exist_ok=True)
        try:
            with open(SETTINGS_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
        data.update(self.settings)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)


STATE = State()
