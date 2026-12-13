# ROB RUN farm bot

Auto-farms grow tables in **ROB RUN** (the Steam game): finds ready tables, walks to them, harvests,
checks the bag, and deposits into the safe, including whenever there's nothing ready to harvest.
It watches the game through screenshots and plays with real keyboard/mouse input, so it needs the
game window and you should keep your hands off while it runs (use the hotkeys below).

It runs on **WindowPilot** (included in `windowpilot/`), a small Windows app that screenshots one
window in the background and sends input to it. A local **Qwen** vision model in Ollama is only a
fallback (finding the safe from odd angles); everything else is fast OpenCV.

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

## Setup (Windows)

1. **WindowPilot**: `powershell -ExecutionPolicy Bypass -File windowpilot\scripts\install.ps1`,
   then open WindowPilot from the Start Menu (it must be running while the bot runs).
2. **Python 3.10** for the bot, in this folder:
   ```powershell
   py -3.10 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. **Ollama** (optional but recommended) with a vision model: `ollama pull qwen3.5:4b`.
   To use another model: `$env:ROBRUN_QWEN = "your-model:tag"`.
4. **Game settings**: run ROB RUN at **2560x1440**, windowed or borderless. The image templates and
   screen positions were measured at that size; other sizes need new templates (see below).
5. In WindowPilot, allow **foreground input** (games ignore background input).

## Run

Stand in your grow room, then:

```powershell
.venv\Scripts\python.exe farm.py --max-harvests 200 --fast-harvest
```

| Key | Does |
|---|---|
| **F8** | stop the bot at once (prints a timing report) |
| **Pause/Break** | pause / resume (to type in chat etc.) |
| Ctrl+Alt+End | WindowPilot's own pause: every input is refused |

If you stop it with F8 during a table tour, the camera stays tilted up a bit: move your mouse down.

Useful options: `--bag-every 10` (bag check every N harvests; earlier if it could be full),
`--min-free 3` (go deposit when fewer free slots), `--no-idle-bank`, `--no-patrol`.
Tests: `--goto ready` (walk to a ready table, no E), `--check-bag`, `--bank-now`, `--patrol` (one tour).

Every run saves its frames to `runs\<time>\` and writes `timing.txt` there, which helps when something goes wrong.

## Files

| File | What |
|---|---|
| `farm.py` | The bot: main loop, walking (`goto`), table tour, bag check, safe trip, deposit |
| `farm_bot.py` | Vision: icon/menu detection (`detect`), grow-lamp finder, fast template matching |
| `inventory.py` | Bag and safe screens, safe door finder, Qwen helpers |
| `hotkey.py` | F8 / Pause hotkeys |
| `watch.py` | Optional watcher: 1 screenshot a second plus alerts, no input |
| `wp.py` | Tiny WindowPilot command-line tool for calibration (`wp.py shot`) |
| `bench.py` | Timing benchmarks for every detector, on frames saved in `runs\` |
| `templates/` | Image templates cut from 2560x1440 screenshots |
| `windowpilot/` | The WindowPilot app (Electron + Python engine) |

## Game facts the bot relies on

- Ready table: floating leaf icon with a **green check**; growing: leaf with a **clock**.
- At a table, "GROW TABLE / [E] Harvest": Harvest is white when ready, grey when not or when done.
  A harvest takes ~7-8 s and shows "+N Harvest Bag".
- Safe: "LARGE SAFE / [E] Open". Inside, **Ctrl+click** moves a stack, **E = Take All** (dangerous),
  Esc closes. Bag: 6x9 grid, locked bottom rows show an X, weed stacks to 10.
- The grow room fits 6 tables. The safe is in the side room with the blue blueprint poster.

## Other resolutions

Take a screenshot with `wp.py shot` (saves `wp_last.jpg`, 1430 px wide), crop new templates into
`templates/` with the same names, and check `MENU_ROI`, `ICON_YMAX` and `LAMP_YMAX` in `farm_bot.py`
and the bag grid constants in `inventory.py`.
