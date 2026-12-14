# ROB RUN farm bot

Auto-farms grow tables in **ROB RUN** (the Steam game): finds ready tables, walks to them, harvests,
checks the bag, and deposits into the safe, including whenever there's nothing ready to harvest.
It watches the game through screenshots and plays with real keyboard/mouse input, so it needs the
game window and you should keep your hands off while it runs (use the hotkeys below).

## Quick start (Windows)

1. Download this repo: green **Code** button > **Download ZIP**, or the zip from **Releases**. Unzip it anywhere.
2. Double-click **`install.bat`**. It installs Python if you don't have it and sets everything up
   (a few minutes the first time), then puts **ROB RUN Farm Bot** on your desktop.
3. Open ROB RUN (any **16:9** resolution, windowed or borderless) and stand in your grow room.
4. Double-click **ROB RUN Farm Bot**. The app opens: press **Start farming** and keep your hands off the
   game. **Stop** / **Pause** are in the app, and **F8** / **Pause/Break** work from inside the game too.

That's it. Nothing else to install: it drives the game through the bundled **WindowPilot** engine
(`windowpilot/`, started automatically in the background) and plain image matching (OpenCV).

**It learns your base by itself.** Every base is laid out differently, so the bot learns yours while it
plays and saves it in `learned.json`: how your building sits on the minimap (a few seconds), where your
tables are (after a few harvests) and where your safe is (after its first trip there). Until then it
finds the safe and far tables by sight, which is slower; afterwards it walks straight there using the
minimap and walks back if it wanders out of the grow room.

## What makes it good

- **Reads every table state right.** Ready vs growing is decided by the check-mark colour, tuned on
  ~400 icons. Under the purple grow lights the check is pale, and a naive filter misses it. On a
  labelled test set it found 12/12 ready icons with 0 false alarms, same as Claude Haiku and Opus
  reading the screenshots, but 7-8x faster (~0.2 s a frame, no tokens).
- **Checks every table, even far ones.** Icons only draw near a table. When nothing ready is in view,
  the bot tilts the camera up, looks for the purple grow lamps (every table has them, visible from
  across the room) and tours the farthest lamps it hasn't visited until hidden ready icons appear.
- **Fast harvests.** It moves on as soon as the table's Harvest option greys out (~7-8 s), not after a
  fixed 12 s.
- **Locks on.** With several ready tables in view it tracks one icon across turns instead of
  flip-flopping, and it learns its own turn speed so it doesn't overshoot.
- **Banks during downtime** and never presses E with the safe open (E there is Take All).

## Manual setup (if you'd rather not use install.bat)

```powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt -r windowpilot\engine\requirements.txt
.venv\Scripts\python.exe run.py
```
Optional: a local vision model as an extra fallback for spotting the safe (Ollama, e.g. `ollama pull qwen3.5:4b`,
then `$env:ROBRUN_QWEN = "qwen3.5:4b"`). The bot doesn't need it; it's off by default.

## The app

Double-click **ROB RUN Farm Bot** on your desktop (or `Open App.bat`). In the app:

- **Start farming / Pause / Stop / Deposit now**
- **Status**: what the bot is doing, harvests, deposits, free bag slots, running time
- **Live view**: the bot's latest screenshot, every 2 seconds (Farm tab, next to Activity)
- **Activity**: harvests, deposits, safe trips and problems, in plain words (**Full log** for everything)
- **Large safe**: the safe's $ value from the last time the bot had it open (read with Windows' built-in OCR)
- **Settings**: wait time, how often to walk round the tables, bag checks, when to deposit, when to stop.
  Saved in `settings.json`; used the next time you press Start
- **My base**: what the bot has learned about your base, and **Forget my base** if you move

A 16:9 window with its own title bar (drag it to move; minimize and close on the right), styled like
Rob Run Overlay. Underneath it's a page served only on your own PC (`127.0.0.1`), shown with pywebview
(Microsoft's WebView2, already on every Windows 10/11 PC). Closing the window stops the bot.

## Run without the app

Stand in your grow room, then double-click `start.bat`, or from a terminal:

```powershell
.venv\Scripts\python.exe run.py                      # same as the shortcut
.venv\Scripts\python.exe run.py --check-bag          # any option below works
```

| Key | Does |
|---|---|
| **F8** | stop the bot at once (prints a timing report) |
| **Pause/Break** | pause / resume (to type in chat etc.) |
| Ctrl+Alt+End | WindowPilot's own pause: every input is refused |

If you stop it during a table tour the camera may stay tilted; the bot levels it again when it starts.

Useful options: `--bag-every 10` (bag check every N harvests; earlier if it could be full),
`--min-free 3` (go deposit when fewer free slots), `--no-idle-bank`, `--no-patrol`.
Tests: `--goto ready` (walk to a ready table, no E), `--check-bag`, `--bank-now`, `--patrol` (one tour).

Every run saves its frames to `runs\<time>\` and writes `timing.txt` there, which helps when something goes wrong.

## Files

| File | What |
|---|---|
| `app.py` / `ui/` / `Open App.bat` | The app (same look as Rob Run Overlay): start/pause/stop, settings, live view, safe value |
| `ocr.ps1` | Reads the safe's $ value with Windows' built-in OCR |
| `install.bat` / `start.bat` / `run.py` | One-click setup, console start, and the launcher that starts the WindowPilot engine |
| `farm.py` | The bot: main loop, walking (`goto`), table tour, bag check, safe trip (minimap route), deposit |
| `minimap.py` / `learned.py` | Position on your base from the HUD minimap; what the bot has learned about your base |
| `farm_bot.py` | Vision: icon/menu detection (`detect`), grow-lamp finder, fast template matching |
| `inventory.py` | Bag and safe screens, safe door finder, Qwen helpers |
| `hotkey.py` | F8 / Pause hotkeys, and the app's pause/stop (a control file) |
| `watch.py` | Optional watcher: 1 screenshot a second plus alerts, no input |
| `wp.py` | Tiny WindowPilot command-line tool for calibration (`wp.py shot`) |
| `bench.py` | Timing benchmarks for every detector, on frames saved in `runs\` |
| `templates/` | Image templates cut from 2560x1440 screenshots |
| `windowpilot/` | The WindowPilot app (Electron + Python engine) |
| `AGENTS.md` / `CLAUDE.md` | Instructions for an AI agent setting up, recalibrating or fixing the bot |

## Game facts the bot relies on

- Ready table: floating leaf icon with a **green check**; growing: leaf with a **clock**.
- At a table, "GROW TABLE / [E] Harvest": Harvest is white when ready, grey when not or when done.
  A harvest takes ~7-8 s and shows "+N Harvest Bag".
- Safe: "LARGE SAFE / [E] Open". Inside, **Ctrl+click** moves a stack, **E = Take All** (dangerous),
  Esc closes. Bag: 6x9 grid, locked bottom rows show an X, weed stacks to 10.
- The grow room fits 6 tables. The safe is in the side room with the blue blueprint poster.

## Other aspect ratios

16:9 at any size works automatically: all detection runs on a 1430x804 frame, and smaller windows are
scaled up, with clicks scaled back. Other aspect ratios move the HUD, so the bot stops and asks you to
switch to 16:9 or recalibrate. **AGENTS.md** has the step-by-step recalibration guide. Open this folder in
Claude Code (or any coding agent) and ask it to "recalibrate for my resolution".
