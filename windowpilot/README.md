# WindowPilot

Let Claude control windows on your PC in the background, while you keep using your
computer. No screen glow, no cursor hijacking, no focus stealing. **Several Claude sessions can
work at once, each on its own window** (one on X, another on a game, …).

WindowPilot is a desktop app (Electron) with a Python engine. Claude Code connects to the
engine as an MCP server; the app shows you what Claude sees and does, and lets you stop it.

## Set up

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

Then open **WindowPilot** from the Start Menu, go to **Settings → Connect to Claude Code**,
and start a new Claude session. Claude Code reaches the engine at
`http://127.0.0.1:47823/mcp`, so the app has to be running. Turn on **Start with Windows**
if you want it always available (it starts hidden in the tray).

Dev run: `npm start`.

## The app

- **Claudes**: one card per connected Claude session, in its own color, with the window it
  controls. Click a card to watch that Claude. **Release** takes its window away.
- **Window picker**: every open window with its app icon; windows a Claude controls carry its
  tag. Click a free window to give it to the Claude you're watching (or, with no Claude yet, to
  the next Claude that needs one). Click a taken window to watch its Claude.
  **Lock** keeps every Claude on the window it has.
- **Live view**: the watched Claude's window (or a whole display), even when it's covered by
  other windows. Each click or invoke shows a ripple, in that Claude's color, where it landed.
- **Activity**: every tool call, which Claude made it, what it touched (`Button 'Equals'`), how
  long it took, and failures or blocked calls with the reason.
- **Pause**: the title-bar button, the tray menu, or **Ctrl+Alt+End** from anywhere.
  While paused, Claude can still look but every action is refused.
- **Settings**: allow or block foreground input, lock the target, always on top,
  keep running in the tray, start with Windows, connect to Claude Code, engine log and restart.

## How it works

| Piece | Where | What |
|---|---|---|
| `main.js` | Electron main | Starts and supervises the engine, tray, hotkey, Claude Code registration |
| `preload.js` | bridge | The only API the UI gets. The token never reaches the page |
| `renderer/` | UI | Picker, live view, activity feed, settings |
| `engine/server.py` | Python | MCP tools on `/mcp` plus the app's control API on `/api/*` |
| `engine/winapi.py` | Python | PrintWindow capture, child-window hit testing, background and foreground input |
| `engine/uia.py` | Python | UI Automation tree and actions |

Security: the engine listens on 127.0.0.1 only. Every request needs the random token in
`%USERPROFILE%\.windowpilot\token` and must not carry a web `Origin`, so websites and other
programs can't drive your desktop through it.

The live view uses PrintWindow frames, not Windows Graphics Capture, so Windows never
draws its yellow capture border around your window.

## Several Claudes at once

Each Claude Code session gets its own target window. A window one Claude controls is refused to
the others (`select_window` says which Claude has it); it frees up when that Claude calls
`release_window`, when you click Release, or when its session ends. Tool calls from different
Claudes run one at a time, so their clicks and keystrokes never interleave.

How the engine tells Claudes apart (`engine/procs.py`): it maps each HTTP connection to the
process that opened it and walks up to the nearest `claude.exe` / `node.exe`, so a session's own
MCP connection and any script it runs from its shell (`python wp.py …`) count as the same Claude.
If a shell `exec`s a command and breaks the parent chain, it falls back to the `CLAUDE_PID` that
Claude Code sets in every shell. Other clients can name themselves with an `X-WindowPilot-Pilot`
header. The clipboard and Pause are shared by everyone.

## What works where

| | Background (default) | UI Automation | `mode="foreground"` |
|---|---|---|---|
| Win32 / WinUI apps (Notepad) | ✅ click + type | ✅ | ✅ |
| Chromium / Electron apps | ✅ clicks | ✅ mostly | ✅ |
| UWP apps (Calculator, Settings) | ❌ ignores posted clicks | ✅ invoke / set text | ✅ |
| Games, raw-input apps | ❌ | ❌ | ✅ (briefly focuses the window) |

Limits: minimized windows can't be captured (Restore without focus fixes that), and
modifier combos like Ctrl+S are unreliable in background mode, so use foreground mode for those.

## Files

- `%USERPROFILE%\.windowpilot\token`: the secret Claude Code and the app use
- `%USERPROFILE%\.windowpilot\settings.json`, `app-settings.json`: your settings
- `%USERPROFILE%\.windowpilot\engine.log`: engine output
- `scripts\test_http.py`: end-to-end test that acts as Claude (needs Calculator open)
- `scripts\test_multi.py [port]`: several Claudes at once, on two throwaway off-screen
  windows (safe to run any time; never takes focus)
- `.backup\single-target-2026-11-25\`: the one-window version, before multi-Claude support
