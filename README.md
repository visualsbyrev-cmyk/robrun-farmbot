# ROB RUN Farm Bot

Auto-farms your grow room in **ROB RUN** (the Steam game): finds ready tables, walks to them, harvests,
and deposits the weed into your safe, all night if you want. Comes with an app to start/stop it, change
settings, and watch what it's doing.

**[⬇ Download the installer (Windows)](https://github.com/visualsbyrev-cmyk/robrun-farmbot/releases/latest/download/RobRunFarmBot-Setup.exe)**

**Website:** <https://visualsbyrev-cmyk.github.io/robrun-farmbot/> (see it work, live demos)

## Install (once, about 5 minutes)

1. Run **RobRunFarmBot-Setup.exe**.
   - Windows may say *"Windows protected your PC"* because the installer isn't code-signed: click
     **More info > Run anyway**.
2. Click through the setup. It downloads Python and a few packages the first time (needs internet),
   then puts **Rob Run Farm Bot** in your Start menu and on your desktop.

It **updates itself**: when a new version is out, an **Update** button appears in the app's title bar.
Remove it any time from **Settings > Apps** like any other program. Installing a newer version over
it keeps your settings and what it learned about your base.

<sub>Prefer no installer? Get [the zip](https://github.com/visualsbyrev-cmyk/robrun-farmbot/releases/latest/download/robrun-farmbot.zip),
unzip it, and double-click `install.bat`.</sub>

## Use it

1. In ROB RUN, set **Display mode: Borderless Windowed** and a **16:9 resolution** (1920x1080, 2560x1440, ...).
   Not a stretched resolution: the bot needs the normal 16:9 picture.
2. Walk into your **grow room**.
3. Double-click **ROB RUN Farm Bot** on your desktop and press **Start farming**.
   The first time, it asks for your **keybinds** (interact, inventory, movement): the bot presses
   your keys for you, so they have to match your game. If you changed any in ROB RUN (some players
   interact with **F** instead of E), set them here. Change them later in **Settings > Keybinds**.
4. **Hands off the game** while it farms. To stop: **Stop** in the app, or **F8** from anywhere
   (even in game). **Pause/Break** pauses and resumes.

**In-game overlay:** while ROB RUN is in front, a small strip on the game shows what the bot is doing,
your harvests and your safe's value. Clicks go straight through it. On the app's **Farm** tab, **Hide**
turns it off and **Move** lets you drag it anywhere on the game (press **Done** when it's where you want it).

**Nothing to set up.** Every grow room is built the same inside, so when you press Start in yours the bot sees which way
the base faces and knows where the six tables and your safe or nightstand (small, medium or large) stand. A new wipe or a new base needs
nothing either. Between rounds it opens each table's own screen once and reads the bar on its plants, so it knows to the
minute when that table is ready, whatever Fan, Water Pump or UV Lamp you have. Then it waits next to the one that's
ready next. If it ever can't find your storage, stop the bot, stand right in
front of it so its prompt shows, and press **Base > Show it my storage**.

**Start from anywhere in your base.** In the yard or in your house (the bedroom where you wake up, the living room, the
garage) the bot walks to the grow room first and shuts every door behind it. **Walk to grow room** does only that, without
farming. (Not from inside a trailer: walk out of it first.)

**Safes or nightstands in your house?** Turn on **Base > House safes**. When the grow room's storage **and** the
bag are full, the bot takes the weed there: two places in the living room, five in the garage. Nothing to record or set up: every house is built the same, so it
already knows the way. It **closes every door behind it** and checks on screen that it's shut before it moves on
(an open door lets raiders in), finds out on the first trip which places you use, fills them one after the other
and comes back to farm. **Try it** sends it on one trip with what's in your bag so you can watch. It needs the
**house**: with the trailer it finds no front door, comes back and says so. Off (the default), the bot stays in the
grow room and stops when the storage and the bag are full.

**Two grow farms?** If you own the second grow farm in your compound as well, press **+ Farm 2** on the **Farm** tab and
pick what's planted there. It's the same room turned half round, so there's nothing to show the
bot. It goes to whichever farm has something ready, about 30 seconds from one to the other, and closes both doors behind it.
Each farm's weed goes into that farm's own storage, then into the other one's, and with **House safes** on into your house
when both are full.

### Messages on your phone (Telegram)

Free, and set up in about 3 minutes: **Settings > Telegram > Connect Telegram**. You make your own Telegram bot with
Telegram's @BotFather, paste its last message into the app, scan a code and press Start. From then on you get:

- **Raid alarm**: three messages in a row when the game says your base is under attack, or when another player knocks you out
- **Problems**: you dropped out of the server, the bot stopped or is stuck, a door may be open, the storage is full
- **Summary**: every few hours and when it stops: tables harvested, about how much that made, what's in the storage
- **Buttons**: status, a picture of the game, start, pause and stop (it asks before it starts or stops)

Only your own chat is obeyed. The app has to be open and the PC on. To start from your phone, your character has to stand in
your grow room. The alarm looks at the game's own notice, so it works while the bot is running.

### When you're being raided

As soon as the game says your base is under attack, the bot stays in the farm it's in with the doors shut: it keeps harvesting
there, but doesn't go to your other farm or your house until there was no new attack for 20 minutes.

### Good to know

- It plays with real keyboard and mouse input and briefly brings the game to the front when it moves,
  so leave the PC alone while it runs (watching something on a second screen is fine).
- It deposits into a **safe in or next to your grow room**. Keep some free bag slots. When the safe is
  full it takes the weed to your house if **House safes** is on (above); otherwise it stops and tells you:
  empty it and press Start again.
- It only ever puts **weed** in a safe. If a full safe pushes one of its items into your bag (the game
  swaps when you quick-transfer into a full safe), the bot puts it straight back.
- If the bot gets stuck it walks back into the grow room and tries again; the **Activity** list in the
  app shows what it's doing, and **Full log** has every detail.
- **Something went wrong?** Press **Send report** next to Activity and write what happened. The logs, your settings,
  what the bot learned about your base and the last minutes of game screenshots go to the bot's developer, who is the
  only one who can open them. Nothing is ever sent by itself. The screenshots show your name, the chat and your base.
  Your Windows user name, PC name and keys are taken out of the text. No internet? Then the zip lands on your Desktop.
- Unofficial fan tool, not made by or linked to Kefir. The plants, tables and upgrades pictured on the Farm page are
  ROB RUN's own, © Kefir. Botting may be against the game's rules:
  **use it at your own risk.**

### "Virus detected"?

Some antivirus programs and browsers flag tools like this one by guesswork (heuristics), because it
presses keys and moves the mouse for you and runs setup scripts. It isn't a virus: all the code is
here to read, and Windows Defender with current signatures finds nothing in the installer or the zip.

**Don't turn your antivirus or browser protection off.** If you trust this download, allow just
this one file instead:

- **Windows Security**: *Virus & threat protection > Protection history*, open the blocked item,
  **Actions > Allow on device**.
- **Chrome / Edge**: open the downloads list, and on the blocked file choose **Keep** (or
  *Download dangerous file*), if it offers it.
- Another antivirus (Avast, Norton, ...): restore it from its quarantine and add an exception
  for that file only.

The detection name helps: one ending in `!ml` (e.g. `Trojan:Script/Wacatac.B!ml`) is a
machine-learning guess. You can report it as a false positive at
<https://www.microsoft.com/wdsi/filesubmission>.

### Problems?

| Problem | Fix |
|---|---|
| "ROB RUN isn't open" | Start the game first, then press Start farming. |
| "not 16:9" / stopped right away | Set the game to a **16:9** resolution, e.g. your monitor's normal one. **Stretched resolutions (1440x1080 etc.) aren't supported**: switch while botting. |
| It doesn't move or turn | Use **Borderless Windowed**, not Fullscreen. |
| It walks to ready tables but never harvests / "doesn't start a harvest" | Your interact key isn't E: set **Settings > Keybinds > Interact** to the key shown next to *Harvest* on a grow table. |
| "doesn't open your bag" | Set **Settings > Keybinds > Inventory** to the key that opens your bag. |
| "Your safe is full" | Empty the safe, or turn on **Base > House safes** if you have safes in your house, then press Start farming again. |
| "A door ... might still be OPEN" | The bot couldn't see a door shut: close it in the game. It stops rather than leave your base open. |
| "couldn't find your house's front door" | House safes only work with the house. With the trailer, turn them off (**Base > House safes**). |
| App window blank or won't open | Close it, open it again. Still nothing: run the installer again. |
| Anything else | Open the folder in Claude Code or another AI agent: `AGENTS.md` tells it how to fix the bot. |

## How it works

It watches the game through screenshots and drives it through the bundled **WindowPilot** engine
(`windowpilot/`, started automatically in the background), using plain image matching (OpenCV), the
HUD minimap to find its way, and Windows' built-in text recognition to read the safe's value.
Everything runs on your PC. Nothing is sent anywhere unless you press **Send report**.

It saves which way your base faces and where your storage's prompt shows in `learned.json`, and when each table was
harvested in `schedule.json`. The rest is the same in every base and built in (`basemap.py`).

## What makes it good

- **Reads every table state right.** Ready vs growing by the green check's colour and, when the check
  is pale under purple grow light, by its shape (ready vs clock icon). A 259-screenshot regression
  set plus a hand-labelled set (12/12 ready icons, 0 false alarms) keep it honest.
- **Quick.** Camera turns are sent instantly (measured: exact, picture settled on the next frame) and
  screenshots are taken in-process (~120 ms instead of ~180 ms), so a look-around step takes ~0.5 s.
- **Works at any mouse sensitivity.** It measures yours with the compass when you press Start.
- **Knows the six tables.** They stand in the same places in every grow room. Each has its own timetable; the bot walks
  round the table rows to the right spot, harvests, and is back when that table is ready again (60 min, down to 30 with
  all three upgrades: it checks at the times that are possible). Nothing to look for, no touring while plants grow.
- **Gets unstuck.** If walking doesn't change the view it backs off, sidesteps and turns; it walks
  back into the grow room if it wanders out.
- **Fast harvests.** It moves on as soon as the table's Harvest option greys out (~7 s).
- **Knows a harvest really started** by the game's HARVEST progress bar. If pressing your interact key
  doesn't start one, it stops and tells you to check your keybinds instead of trying forever.
- **Runs the straight stretches** (Shift, or your own run key) and walks the last bit, round corners and through doors.
- **Uses your keybinds** for everything it presses (interact, inventory, WASD, quick transfer, run).
- **Banks during downtime** and never presses interact with the safe open (that's Take All there).
- **Stops when the safe is full** (and your bag too) instead of walking to tables it can't harvest, or
  **carries the weed to your other safes** and closes every door behind it (each one checked shut on screen;
  F8 during a trip closes the open door first).
- **Learns how you walk.** It times its own steps and remembers where each door and safe prompt shows, so
  its trips get quicker the more it makes.

### For developers

- `python -m unittest discover -s tests -v`: timetable unit tests, plus vision regression tests that use
  screenshots in `tests/fixtures/frames/` (local only; build them from your own `runs\` with
  `python -m tests.vision_fixtures --build`; without them those tests skip).
- `python -m sim.grow_room_sim`: simulated grow room comparing the timetable with the old fixed-wait
  behaviour (harvest rate, ready-to-harvest wait).
- `tools/harvest_rate.py [since HH:MM] [until HH:MM]`: real harvests/hour from the saved frames (E presses
  at the safe left out; matches the log's harvest count).
- `tools/exp.py look|look2|harvest`: live experiments (turn speed, turning during a harvest).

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
- **Grow room**: your six tables with their timers. Click one to say what's on it: its bushes (Uncommon, Epic,
  Legendary) and its Fan, Water Pump and UV Lamp, for all six tables at once or just that one. The bot then knows each
  table's grow time from the first look. Forgot one, or picked wrong? It reads the real time off the table's own screen,
  goes by that, and marks the table with a **!**. Saved in `farm_setup.json`
- **Live view**: the bot's latest screenshot, every 2 seconds (Farm tab, the switch above the tables)
- **Activity**: harvests, deposits, safe trips and problems, in plain words (**Full log** for everything,
  **Send report** when something went wrong)
- **In storage**: the $ value of your safe or nightstand (of all of them together with two grow farms or a house) from
  the last time the bot had it open (read with Windows' built-in OCR)
- **Settings**: wait time, how often to walk round the tables, bag checks, when to deposit, when to stop.
  Saved in `settings.json`; used the next time you press Start
- **Telegram** (in Settings): messages on your phone and buttons to control the bot from there (above)
- **My base**: what the bot has learned about your base, and **Forget my base** if it keeps walking to the wrong places.
  Not needed for new bushes or upgrades: change those on the Farm tab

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
To keep your disk from filling up (a 6-hour run used to save 11 GB), only the 3 newest runs are kept,
and in each only the last ~30 minutes of everyday screenshots. Every harvest, bag check and safe visit is kept.

## Files

| File | What |
|---|---|
| `app.py` / `ui/` / `Open App.bat` | The app (same look as Rob Run Overlay): start/pause/stop, settings, live view, safe value |
| `phone.py` | Telegram: the messages, the buttons in the chat and connecting it (`telegram.json` = your connection, locked by Windows) |
| `overlay.py` | The in-game strip (click-through, never takes focus; not in the bot's screenshots) |
| `ocr.ps1` | Reads the safe's $ value with Windows' built-in OCR |
| `hands.py` | Steering while walking: mouse turns and letting go of W, sent while WindowPilot holds the key |
| `spots.py` | Learns the best spots to stand at and the spots where the bot gets stuck, in the grow room |
| `farmsetup.py` | The bushes and upgrades picked on the Farm tab, and the grow times they give (`farm_setup.json`, `farm_setup2.json` for the second farm = your data) |
| `roomtimes.py` | The timetable of the six tables: harvests, grow time, what's due when (`schedule.json`, `schedule2.json` for the second farm = your data) |
| `schedule.py` | The older timetable that learns spots; only used when the bot can't read which way the base faces |
| `runfiles.py` | Keeps `runs\` small: the newest 3 runs, recent everyday screenshots, every event screenshot |
| `capture.py` | Fast in-process screenshots of the game window |
| `tests/`, `sim/`, `tools/` | Tests, grow-room simulator, live experiments and measurements |
| `install.bat` / `start.bat` / `run.py` | One-click setup, console start, and the launcher that starts the WindowPilot engine |
| `farm.py` | The bot: main loop, walking (`goto`), table tour, bag check, safe trip (minimap route), deposit |
| `minimap.py` / `learned.py` | Position on your base from the HUD minimap; what the bot has learned about your base |
| `farm_bot.py` | Vision: icon/menu detection (`detect`), grow-lamp finder, fast template matching |
| `inventory.py` | Bag and safe screens, safe door finder, Qwen helpers |
| `prompt.py` | Reads the game's interaction prompt (DOOR Open/Close, SMALL/MEDIUM/LARGE SAFE) |
| `basemap.py` | The inside of a base, the same for every player: ways round the tables, the stairs, the house's doors and places for safes |
| `tools/record_walk.py` / `tools/learn_walk.py` | For developers: record a walk and print it as a route for `basemap.py` |
| `hotkey.py` | F8 / Pause hotkeys, and the app's pause/stop (a control file) |
| `watch.py` | Optional watcher: 1 screenshot a second plus alerts, no input |
| `wp.py` | Tiny WindowPilot command-line tool for calibration (`wp.py shot`) |
| `bench.py` | Timing benchmarks for every detector, on frames saved in `runs\` |
| `templates/` | Image templates cut from 2560x1440 screenshots |
| `windowpilot/` | The WindowPilot app (Electron + Python engine) |
| `docs/` | The website (GitHub Pages; not part of the installer or zip) |
| `AGENTS.md` / `CLAUDE.md` | Instructions for an AI agent setting up, recalibrating or fixing the bot |

## Game facts the bot relies on

- Ready table: floating leaf icon with a **green check**; growing: leaf with a **clock**.
- At a table, "GROW TABLE / [E] Harvest": Harvest is white when ready, grey when not or when done.
  A harvest takes ~7-8 s and shows "+N Harvest Bag".
- Safe: "LARGE SAFE / [E] Open". Inside, **Ctrl+click** moves a stack, **E = Take All** (dangerous),
  Esc closes. Bag: 6x9 grid, locked bottom rows show an X, weed stacks to 10.
- The grow room fits 6 tables. The safe is in the side room with the blue blueprint poster.
- Doors: "DOOR / [E] Open" when shut, "DOOR / [E] Close" when open. Gates: "GATE / [E] Press" both ways.
- Quick transfer into a full safe can swap one of the safe's items into your bag, or show "Cannot perform action".

## Other aspect ratios

16:9 at any size works automatically: all detection runs on a 1430x804 frame, and smaller windows are
scaled up, with clicks scaled back. Other aspect ratios move the HUD, so the bot stops and asks you to
switch to 16:9 or recalibrate. **AGENTS.md** has the step-by-step recalibration guide. Open this folder in
Claude Code (or any coding agent) and ask it to "recalibrate for my resolution".
