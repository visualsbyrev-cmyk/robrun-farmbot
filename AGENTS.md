# Instructions for an AI agent setting up or fixing this bot

You are helping someone run this ROB RUN farm bot on their PC. Read README.md first.

## Ground rules

- The bot plays with **real keyboard and mouse input** through WindowPilot (`foreground` mode briefly
  focuses the game). Only start it, or send any game input yourself, after the user says they're
  hands-off. Tell them: **F8** stops the bot, **Pause/Break** pauses it.
- Never press **E** while the safe screen is open: in the safe, E is "Take All" and empties the safe
  into the bag. `Bot.press_e()` refuses this; keep that check if you change things.
- Look at the game with WindowPilot screenshots (`wp.py shot`, or the WindowPilot MCP tools), not
  with desktop "computer use" screenshots.
- Change detectors only with evidence: test on saved frames in `runs\<time>\` (every run saves them)
  and compare before/after on all of them, not just one.

## Set it up

1. Run `install.bat` (or `powershell -ExecutionPolicy Bypass -File install.ps1`). It installs Python 3.12 with
   winget if no Python 3.10+ is found, creates `.venv`, installs `requirements.txt` +
   `windowpilot\engine\requirements.txt`, and makes a desktop shortcut to `start.bat`.
2. `start.bat` / `run.py` starts the WindowPilot engine in the background (no Electron app needed) and runs
   `farm.py`. If the WindowPilot app is already open, its engine is reused.
3. Qwen/Ollama is optional and off unless `ROBRUN_QWEN` names a model.
4. Check the frame size: `.venv\Scripts\python.exe wp.py shot` (with the engine running) prints it.

## Per-base learning (learned.py / learned.json)

The bot learns each player's base while it plays: the minimap rotation (from frames where the compass "N"
and the minimap outline are both readable), the outline size, table spots (at each harvest) and the safe spot
plus the route to it (when the safe opens). Until those exist it uses the visual search. Deleting
`learned.json` makes it relearn (do that if the player moves to a different base).

## Resolution

All detection runs on a **1430x804** frame (16:9). `Bot.normalize()` in farm.py handles this:

- **Any 16:9 resolution** works as-is. WindowPilot already sends 1430x804 for 16:9 windows from about
  1440x810 up, and smaller ones (720p) are scaled up, with clicks scaled back.
- **Other aspect ratios** (16:10, 21:9, 4:3) make the bot stop with a message. Easiest fix: set the game to a
  16:9 resolution (windowed or borderless). If the user wants to keep their aspect ratio, recalibrate:

### Recalibrating for another aspect ratio

1. Set `BASE_W, BASE_H` in farm.py to the screenshot size `wp.py shot` reports, and `CENTER_X` to
   half the width.
2. With the user's help, take screenshots (`wp.py shot`) of: a ready table icon, a growing table icon,
   the "GROW TABLE / Harvest" menu (one with white Harvest, one greyed), the open bag (Tab), the open
   safe, the "LARGE SAFE" prompt, and the safe door from mid and far range.
3. Crop new templates into `templates/` with the same file names (see `farm_bot.py` and `inventory.py`
   for which are used). Crop tightly, at the screenshot's own scale.
4. Update the fixed positions:
   - `farm_bot.py`: `MENU_ROI` (box around the GROW TABLE menu), `ICON_YMAX` (icons sit in the upper part of the frame), `LAMP_YMAX`.
   - `inventory.py`: `BAG_X0, BAG_Y0, PITCH` (first bag slot centre and slot spacing), `SAFE_X0`, and the regions in `safe_open`, `bag_open`, `safe_prompt`.
5. Verify offline before running live:
   - `.venv\Scripts\python.exe farm_bot.py --test-image shot.jpg` draws what it detects.
   - `.venv\Scripts\python.exe inventory.py bag.jpg` reads bag and safe screens.
   - Every ready icon must be found and none of the growing ones called ready.
6. Then live tests, one at a time, with the user hands-off: `farm.py --check-bag`, `farm.py --goto ready`,
   `farm.py --bank-now`, and finally `farm.py --max-harvests 3 --fast-harvest`.

## When something goes wrong

- The bot prints a timing report on exit, and `runs\<time>\timing.txt` keeps it.
- Read the log for loops: the same `goto` lines repeating, `gave up`, safe trips failing, `qwen error`.
  Then look at the saved frames around that point before changing code.
- "another Claude session is controlling that window": the user must release the window in the
  WindowPilot app. Don't work around it.
- Qwen calls get very slow when the game is using the GPU (~90 s seen). They are capped at 20 s and
  rarely needed; the bot works without Ollama.
