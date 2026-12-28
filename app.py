"""ROB RUN Farm Bot: the app. Start/pause/stop the bot, change settings, watch what it's doing.

  .venv\\Scripts\\pythonw.exe app.py      (the desktop shortcut runs this)

A small web page served on 127.0.0.1 only, shown in its own window (Microsoft Edge app mode, which
every Windows 10/11 PC has; falls back to the normal browser). The bot itself still runs as
run.py, exactly as from the command line; the app passes the settings as options and controls it
through a small file (see hotkey.py). F8 and Pause/Break keep working too.
Closing the window stops the bot.
"""
import glob
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import netsafe
import phone
import runfiles

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "runs")
LOG = os.path.join(RUNS, "live.log")
ERR = os.path.join(RUNS, "live.err")
CONTROL = os.path.join(RUNS, "control.txt")
OLD_LOGS = os.path.join(RUNS, "old_logs")     # the last few sessions' logs, for bug reports
SETTINGS = os.path.join(HERE, "settings.json")
LEARNED = os.path.join(HERE, "learned.json")
UI = os.path.join(HERE, "ui", "index.html")
PY = os.path.join(HERE, ".venv", "Scripts", "python.exe")
if not os.path.exists(PY):
    PY = sys.executable.replace("pythonw.exe", "python.exe")

DEFAULTS = {
    "max_harvests": 500,      # stop after this many harvests
    "idle_wait_min": 10,      # minutes to wait when nothing is ready
    "tour_every_min": 10,     # minutes between "visit every table" rounds when idle
    "bag_every": 10,          # check the bag every N harvests
    "min_free": 3,            # go to the safe when fewer free bag slots than this
    "fast_harvest": True,     # move on as soon as a harvest finishes
    "house_safes": False,     # carry the weed to the house's safes when the grow room's storage and the bag are full
    "two_farms": False,       # farm the second grow farm in the compound as well
    "bedroom_walk": False,    # not on the page: walk out of the bedroom too, and show "Walk to grow room". Only simulated so far
    "idle_bank": True,        # deposit into the safe while waiting
    "visit_tables": True,     # walk round the tables when no ready icon is in view
    "overlay": True,          # small in-game strip showing what the bot is doing
    "overlay_pos": "top-right",  # top-right / top-middle / bottom-middle, or custom (dragged: overlay_x/y)
    "overlay_x": 500,         # custom spot: strip centre, per mille of the game's width
    "overlay_y": 60,          # custom spot: strip top, per mille of the game's height
    "auto_update": True,      # check GitHub for a new version when the app opens
    # The player's keybinds (WindowPilot key names). Asked for before the first Start: a friend's game
    # used F to interact, and the bot pressing E did nothing.
    "key_interact": "e",
    "key_inventory": "tab",
    "key_forward": "w",
    "key_back": "s",
    "key_left": "a",
    "key_right": "d",
    "key_transfer": "ctrl",
    "key_run": "shift",
    "keys_set": False,        # the player has confirmed the keybinds once
}
OVERLAY_POS = ("top-right", "top-middle", "bottom-middle", "custom")
KEY_NAMES = {"tab", "space", "shift", "ctrl", "alt", "capslock", "enter", "backspace", "insert", "delete", "home",
             "end", "pageup", "pagedown", "left", "up", "right", "down", *(f"f{i}" for i in range(1, 25))}
RANGES = {"overlay_x": (0, 1000), "overlay_y": (0, 1000)}  # other numbers: 1..100000


def valid_key(v):
    """A key WindowPilot can press: a name from KEY_NAMES or one printable character (not '+')."""
    v = str(v).strip().lower()
    return v if v in KEY_NAMES or (len(v) == 1 and v.isprintable() and v not in "+ ") else None
TOKEN = secrets.token_urlsafe(16)  # the page gets it; other web pages can't drive the bot
os.makedirs(RUNS, exist_ok=True)


def load_settings():
    s = dict(DEFAULTS)
    try:
        s.update({k: v for k, v in json.load(open(SETTINGS, encoding="utf-8")).items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return s


def keep_house_safes():
    """Up to 1.7.5 the bot used the house once the player had recorded the way. Nobody records it any more, so
    House safes is its own switch: on for whoever had recorded a way and not switched it off, off for the rest."""
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        return  # a new player: off
    if not isinstance(old, dict) or "house_safes" in old:
        return
    try:
        recorded = bool(json.loads(read(LEARNED)).get("storage_route"))
    except (ValueError, AttributeError):
        recorded = False
    save_settings({"house_safes": bool(old.get("use_other_storage", True)) and recorded})


def save_settings(new):
    s = load_settings()
    for k, v in new.items():
        if k not in DEFAULTS:
            continue
        if isinstance(DEFAULTS[k], bool):
            s[k] = bool(v)
        elif k.startswith("key_"):
            if valid_key(v):
                s[k] = valid_key(v)
        elif isinstance(DEFAULTS[k], str):
            if v in OVERLAY_POS:
                s[k] = v
        else:
            lo, hi = RANGES.get(k, (1, 100000))
            s[k] = max(lo, min(hi, int(float(v))))
    json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2)
    return s


def bot_args(s, extra=()):
    a = ["--max-harvests", str(s["max_harvests"]), "--idle-wait", str(s["idle_wait_min"] * 60),
         "--tour-every", str(s["tour_every_min"] * 60), "--bag-every", str(s["bag_every"]),
         "--min-free", str(s["min_free"])]
    if s["fast_harvest"]:
        a.append("--fast-harvest")
    if not s["house_safes"]:
        a.append("--grow-room-only")
    if s["two_farms"]:
        a += ["--farms", "2"]
    if s["bedroom_walk"]:
        a.append("--bedroom-walk")
    if not s["idle_bank"]:
        a.append("--no-idle-bank")
    if not s["visit_tables"]:
        a.append("--no-patrol")
    for k in ("interact", "inventory", "forward", "back", "left", "right", "transfer"):
        a += [f"--key-{k}", s[f"key_{k}"]]
    return a + list(extra)


def keep_old_log(n=5):
    """Starting the bot empties live.log: put the last one aside first (the newest n stay)."""
    for src in (LOG, ERR):
        try:
            if os.path.getsize(src) > 0:
                os.makedirs(OLD_LOGS, exist_ok=True)
                when = time.strftime("%Y%m%d-%H%M%S", time.localtime(os.path.getmtime(LOG)))
                shutil.copyfile(src, os.path.join(OLD_LOGS, when + os.path.splitext(src)[1]))
        except OSError:
            pass
    for ext in (".log", ".err"):
        for f in sorted(glob.glob(os.path.join(OLD_LOGS, "*" + ext)))[:-n]:
            try:
                os.remove(f)
            except OSError:
                pass


class Bot:
    def __init__(self):
        self.proc = None
        self.started = None
        self.mode = "farm"
        self.lock = threading.Lock()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, extra=(), mode="farm"):
        with self.lock:
            if self.running():
                return False, "The bot is already running."
            open(CONTROL, "w").write("run")
            env = dict(os.environ, PYTHONUNBUFFERED="1", ROBRUN_CONTROL=CONTROL, ROBRUN_APP_PID=str(os.getpid()))
            keep_old_log()
            out, err = open(LOG, "w", encoding="utf-8"), open(ERR, "w", encoding="utf-8")
            self.proc = subprocess.Popen([PY, os.path.join(HERE, "run.py")] + bot_args(load_settings(), extra),
                                         cwd=HERE, env=env, stdout=out, stderr=err,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.started, self.mode = time.time(), mode
            return True, "Started."

    def control(self, cmd):
        open(CONTROL, "w").write(cmd)

    def stop(self, wait=6.0, door_wait=30.0):
        """Ask it to stop, and end it if it doesn't. If it stands in an open door it closes that first (hotkey.py), which
        can take 25 s: until 1.9.8 it was ended after 6, and the door stayed open."""
        if not self.running():
            return
        self.control("stop")
        t0 = time.time()
        while self.running() and time.time() - t0 < wait:
            time.sleep(0.1)
            if wait < door_wait and "closing the open door first" in read(LOG)[-2000:]:
                wait = door_wait
        if self.running():
            self.proc.kill()


BOT = Bot()


class Overlay:
    """The in-game strip (overlay.py), its own process; restarted when its settings change."""
    def __init__(self):
        self.proc = None
        self.url = None
        self.cfg = None

    def sync(self):
        s = load_settings()
        cfg = s["overlay"] or OVERLAY_MOVE["on"]  # its position it reads from /api/status by itself
        if cfg == self.cfg and (not cfg or (self.proc and self.proc.poll() is None)):
            return
        self.stop()
        self.cfg = cfg
        if cfg and self.url:
            pyw = PY.replace("python.exe", "pythonw.exe")
            env = dict(os.environ, ROBRUN_APP=self.url, ROBRUN_TOKEN=TOKEN, ROBRUN_APP_PID=str(os.getpid()))
            self.proc = subprocess.Popen([pyw if os.path.exists(pyw) else PY, os.path.join(HERE, "overlay.py"),
                                          s["overlay_pos"]], cwd=HERE, env=env,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def stop(self):
        if self.proc and self.proc.poll() is None:
            # the whole tree: in a venv, pythonw.exe is a launcher that starts the real strip as its child, and
            # killing only the launcher left the strip on the game (2026-12-20: "Hide" didn't hide it)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if self.proc.poll() is None:
                self.proc.kill()
        self.proc = None


OVERLAY = Overlay()
OVERLAY_MOVE = {"on": False}  # the strip takes the mouse so it can be dragged (Move overlay in the app)


# ---------------------------------------------------------------- reading the log
FRIENDLY = [  # (pattern, text, kind) -- the activity feed shows these, newest first
    (r"^\s*farm (\d): there, every door is shut", lambda m: f"Now in grow farm {m[1]}, every door is shut", "info"),
    (r"^\s*farm (\d): the character was moved there", lambda m: f"Your character is in farm {m[1]} now: going on from there", "info"),
    (r">>> harvest (\d+)/(\d+)", lambda m: f"Harvested a table  ({m[1]} so far)", "good"),
    (r"deposited \((\d+) clicks\)", lambda m: "Deposited the weed into the safe", "good"),
    (r"weed stacks still in bag: ([1-9]\d*)", lambda m: f"{m[1]} stacks didn't fit in the safe", "warn"),
    (r"learned: (.+)", lambda m: "Learned: " + m[1], "good"),
    (r"table (\d) really takes (\d+) min, not the (\d+)", lambda m: f"Table {m[1]} grows in {m[2]} min, not {m[3]}: check its upgrades", "warn"),
    (r"table (\d) has ripe plants, although", lambda m: f"Table {m[1]} has ripe plants, but it's empty on the Farm page: harvesting it anyway", "warn"),
    (r"nothing ready: waiting .* \(ready in ([\d.]+) min(?:; farm \d in ([\d.]+) min)?\)",
     lambda m: f"Waiting, the next table is ready in {min(float(v) for v in m.groups() if v):.0f} min", "idle"),
    (r"table (\d): (\d+)% grown\b.*ready in ([\d.]+) min", lambda m: f"Table {m[1]} is {m[2]}% grown, ready in {float(m[3]):.0f} min", "info"),
    (r"storage: found the (.+) by itself", lambda m: f"Found your {m[1]}", "good"),
    (r"nothing ready anywhere, waiting ([\d.]+)s", lambda m: f"Nothing ready, waiting {float(m[1]) / 60:.0f} min", "idle"),
    (r"walking to a ready table", lambda m: "Walking to a ready table", "info"),
    (r"no ready icon in range: visiting every table", lambda m: "Visiting every table to check them", "info"),
    (r"downtime: depositing into the safe|bag nearly full: going to the safe", lambda m: "Going to the safe", "info"),
    (r"^\s*bag: .*'free': (\d+)", lambda m: f"Bag checked: {m[1]} slots free", "info"),
    (r"base: NEW BASE", lambda m: "New base: starting a fresh map of it", "info"),
    (r"base: \d+ saved spots didn't fit", lambda m: "Removed saved spots that don't fit this base", "info"),
    (r"route: in the bedroom", lambda m: "In the bedroom: walking to the grow room, shutting every door", "info"),
    (r"route: on the storage route|out in the yard: going in", lambda m: "Walking to the grow room, shutting every door", "info"),
    (r"\*\*\* in the grow room(?: of farm (\d))?, every door is shut", lambda m: f"In {'grow farm ' + m[1] if m[1] else 'your grow room'}, every door is shut", "good"),
    (r"home: outside the grow room", lambda m: "Wandered out of the grow room, walking back", "warn"),
    (r"gave up|couldn't get back|couldn't reach", lambda m: "Got stuck, trying again", "warn"),
    (r"YOUR BASE IS UNDER ATTACK", lambda m: "Your base is under attack!", "bad"),
    (r"raid: staying inside with the doors shut until (\S+)", lambda m: f"Raid: staying inside, doors shut, until {m[1]}", "warn"),
    (r"raid: no new attack for (\d+) min", lambda m: f"No new attack for {m[1]} min, going on as usual", "good"),
    (r"\*\*\* (.+) \*\*\*", lambda m: m[1], "info"),
    (r"Selected hwnd \d+: 'ROB RUN'", lambda m: "Found the ROB RUN window", "good"),
    (r"WindowPilot engine: ready|engine: already running", lambda m: "Input engine ready", "info"),
    (r"stopping so nothing gets wasted", lambda m: "Stopped: couldn't reach the safe with a full bag", "bad"),
    (r"harvest didn't start: .* pressing (\S+)", lambda m: f"Pressed {m[1]} but the harvest didn't start", "warn"),
    (r"safe is full: no room", lambda m: "The main safe is full", "warn"),
    (r"storage: main safe full", lambda m: "Taking the weed to your house", "info"),
    (r"the game pushed one of its items into the bag", lambda m: "Safe full: the game swapped an item out, putting it back", "warn"),
    (r"put the safe's item back", lambda m: "Put the safe's item back", "good"),
    (r"WARNING: couldn't put the safe's item back", lambda m: "An item from a safe is in your bag: put it back", "bad"),
    (r"door: shut \(checked on screen\)", lambda m: "Closed a door behind it (checked)", "good"),
    (r"door: can't confirm it's shut yet \((\d+)x\)", lambda m: f"Can't see a door shut yet ({m[1]}x): still trying", "bad"),
    (r"storage: (\d+) clicks into the (\w+ (?:safe|nightstand))", lambda m: f"Deposited into the {m[2]}", "good"),
    (r"storage: every safe on the route is full", lambda m: "All your safes are full", "bad"),
    (r"storage: (couldn't .*); going back", lambda m: f"Storage trip: {m[1]}, coming back", "warn"),
    (r"closing the open door first", lambda m: "Stopping: closing the open door first", "warn"),
    (r"A DOOR MAY BE OPEN", lambda m: "A door may be open: close it in the game", "bad"),
    (r"window not found|isn't running|Open ROB RUN first", lambda m: "ROB RUN isn't open: start the game first", "bad"),
]


def read(path):
    try:
        return open(path, encoding="utf-8", errors="ignore").read()
    except OSError:
        return ""


def count_harvests(log):
    return len(re.findall(r">>> harvest \d+/", log))


def run_state(log, err):
    """(stopped / starting / farming / paused, why it stopped by itself or None)."""
    lines, running, paused = log.splitlines(), BOT.running(), False
    for ln in reversed(lines):
        if "Paused from the app" in ln or "Pause key: paused" in ln:
            paused = True
            break
        if "Resumed from the app" in ln or "Pause key: resumed" in ln:
            break
    if running:
        return "paused" if paused else ("starting" if "screens saved to" not in log else "farming"), None
    error = None
    code = None if BOT.proc is None else BOT.proc.poll()
    if code not in (None, 0):
        # The bot's own explanations (SystemExit) can be buried inside an asyncio exception-group report:
        # look for them anywhere first, then fall back to the last real error line.
        why = re.findall(r"SystemExit: (.+)", err)
        if why:
            error = why[-1].strip()[:300]
        else:
            lines = [l.strip(" |+") for l in err.splitlines() if l.strip(" |+")]
            errs = [l for l in lines if re.match(r"^[A-Za-z_.]*(Error|Exception|Exit)\b.*:", l) or not l.startswith(("File ", "Traceback", "^", "~"))]
            msg = errs[-1] if errs else f"The bot stopped unexpectedly (exit code {code})."
            error = re.sub(r"^[\w.]*(Error|Exception|Exit\w*): ", "", msg)[:300]
        if "not 16:9" in error:
            error += " (Stretched resolutions aren't supported: use your monitor's normal 16:9 resolution while botting.)"
    return "stopped", error


def status():
    log, err = read(LOG), read(ERR)
    lines = log.splitlines()
    feed = []
    t_cur = None
    for ln in lines:
        m = re.match(r"\[(\d\d:\d\d):\d\d\]", ln)
        if m:
            t_cur = m[1]
            continue
        for pat, fn, kind in FRIENDLY:
            mm = re.search(pat, ln)
            if mm:
                e = {"t": t_cur or "", "text": fn(mm), "kind": kind}
                if not feed or feed[-1]["text"] != e["text"]:  # one line per event
                    feed.append(e)
                break
    state, error = run_state(log, err)
    running = state != "stopped"
    harvests = count_harvests(log)
    deposits = len(re.findall(r"deposited \(\d+ clicks\)", log))
    free = re.findall(r"'free': (\d+), 'usable': (\d+)", log)
    # what it's doing right now: the last meaningful line
    doing = ""
    for ln in reversed(lines):
        s = ln.strip()
        if not s or s.startswith(("wp.", "timing", "[", "turn ")) or re.match(r"[a-z_.]+\s+\d+\s+\d+", s):
            continue
        doing = s
        break
    last_h = re.findall(r"\[(\d\d:\d\d):\d\d\][^\n]*\n\s*>>> harvest", log)
    safe_frames = safe_frames_saved()
    import importlib
    import learned
    importlib.reload(learned)  # re-read learned.json (the bot updates it while farming)
    tc = table_count()
    lrn = {"tables": tc if tc is not None else len(learned.table_spots(own=True)), "safe": learned.safe() is not None,
           "map": learned.angle_sum() is not None, "home": learned.home() is not None,
           "house": learned.house_safes()}
    places = storages()
    return {
        "state": state, "mode": BOT.mode, "error": error, "overlay_move": OVERLAY_MOVE["on"],
        "uptime": int(time.time() - BOT.started) if running and BOT.started else 0,
        "harvests": harvests, "deposits": deposits,
        "bag_free": int(free[-1][0]) if free else None, "bag_size": int(free[-1][1]) if free else None,
        "last_harvest": last_h[-1] if last_h else None,
        "doing": doing[:140], "feed": feed[-30:][::-1],
        "safe_value": safe_value(places), "storages": places,
        "schedule": schedule_info(),
        "per_hour": round(harvests / (time.time() - BOT.started) * 3600, 1)
        if running and BOT.started and time.time() - BOT.started > 900 else None,
        "safe_seen": taken_at(safe_frames[-1]) if safe_frames else None,
        "learned": lrn,
        "settings": load_settings(), "defaults": DEFAULTS, "farm": farm_info(), "farm2": farm_info(2) if load_settings()["two_farms"] else None,
        "update": {k: UPDATE[k] for k in ("current", "latest", "available", "notes", "page", "state",
                                          "error", "installed")},
        "phone": PHONE.public(),
    }


def count_tables(harvest_times, grow_s):
    """How many grow tables there are: each table can only be harvested once per grow time, so the most
    harvests in any window a bit shorter than that is the number of tables. (The old count, distinct
    harvest spots, said 13 for 6 tables: one table gets harvested from several spots.) None until the
    harvests span 1.5 grow times."""
    ts = sorted(harvest_times)
    if not ts or not grow_s or ts[-1] - ts[0] < 1.5 * grow_s:
        return None
    w, best, j = 0.92 * grow_s, 0, 0
    for i in range(len(ts)):
        while ts[i] - ts[j] > w:
            j += 1
        best = max(best, i - j + 1)
    return best


def table_count():
    try:
        import roomtimes
        rt = roomtimes.saved_by_room(os.path.join(HERE, "schedule.json"))
        if rt:
            return sum(1 for t in rt.tables.values() if t.harvests)
        import schedule
        sc = schedule.Schedule.load(os.path.join(HERE, "schedule.json"), prior_grow_s=35 * 60)
        return count_tables([t for tb in sc.tables.values() for t in tb.harvests], sc.grow_time())
    except Exception:
        return None


def farm_info(n=1):
    """The Farm page's tables (of grow farm 1 or 2): what the player picked, and each one's timer. `fix`: the upgrades it
    most likely has, for a table that turned out to grow slower or faster than picked."""
    import farmsetup
    setup, timers = farmsetup.load(farmsetup.PATH2 if n == 2 else None), {}
    try:
        import roomtimes
        rt = roomtimes.saved_by_room(os.path.join(HERE, "schedule2.json" if n == 2 else "schedule.json"))
        if rt:
            rt.plan(farmsetup.times(setup))
            timers = rt.timers(time.time())
            for v in timers.values():
                v["fix"] = farmsetup.upgrades_for(v["real"]) if v["real"] else None
    except Exception:
        pass
    return {**setup, "timers": timers}


def schedule_info():
    """What the bot's timetable knows (schedule.json): spots, grow time, when the next one is due."""
    try:
        import roomtimes
        import schedule
        now = time.time()
        rt = roomtimes.saved_by_room(os.path.join(HERE, "schedule.json"))
        if rt:
            import farmsetup
            rt.plan(farmsetup.times())
            mine = [i for i, t in rt.tables.items() if t.harvests]
            if not mine:
                return None
            nxt = min(rt.due_time(i) for i in mine) - now
            two = roomtimes.saved_by_room(os.path.join(HERE, "schedule2.json")) if load_settings()["two_farms"] else None
            if two and any(t.harvests for t in two.tables.values()):
                two.plan(farmsetup.times(farmsetup.load(farmsetup.PATH2)))
                nxt = min(nxt, min(two.due_time(i) for i, t in two.tables.items() if t.harvests) - now)
            return {"grow_min": round(rt.grow_time() / 60), "next_s": int(max(0, nxt)),
                    "due_now": sum(1 for i in mine if rt.due_time(i) <= now)}
        sc = schedule.Schedule.load(os.path.join(HERE, "schedule.json"), prior_grow_s=35 * 60)  # as the bot
        if not sc.tables:
            return None
        now = time.time()
        nxt = sc.seconds_until_next(now)
        return {"grow_min": round(sc.grow_time() / 60),
                "next_s": None if nxt is None else int(nxt),
                "due_now": len(sc.due_tables(now, slack_s=0))}
    except Exception:
        return None


def game_window():
    """Size of the game's picture ("1920 x 1080"), or why there isn't one."""
    import win32gui
    h = win32gui.FindWindow(None, "ROB RUN")
    if not h:
        return "not open"
    if win32gui.IsIconic(h):
        return "minimized"
    return "{2} x {3}".format(*win32gui.GetClientRect(h))


def bug_report(note="", who=""):
    """Send a report: the zip goes straight to the bot's developer (bugreport.send). No internet, or the report
    box is down: it's saved on the Desktop instead, to send by hand. (ok, message)."""
    import tempfile
    import bugreport
    s = status()
    facts = {"from": str(who)[:60], "note": str(note)[:1000], "version": UPDATE["current"], "installed": INSTALLED,
             "state": s["state"], "mode": BOT.mode, "harvests": s.get("harvests"), "error": s.get("error"),
             "game": None, "house_safes": None}
    try:
        import learned  # status() just re-read it
        facts["game"] = game_window()
        facts["house_safes"] = learned.house_safes()
    except Exception as e:
        facts["game"] = facts["game"] or f"{type(e).__name__}: {e}"
    wp = read(os.path.join(os.path.expanduser("~"), ".windowpilot", "token")).strip()
    with tempfile.TemporaryDirectory() as tmp:
        path = bugreport.make(HERE, facts, secrets=(TOKEN, wp, *PHONE.secrets()), out_dir=tmp)
        try:
            rid = bugreport.send(path, UPDATE["current"])
            return True, f"Report sent, thank you! (number {rid})"
        except Exception as e:
            why = str(e) if isinstance(e, bugreport.NotSent) else "no connection"
            saved = os.path.join(bugreport.desktop(), os.path.basename(path))
            shutil.move(path, saved)
    bugreport.show(saved)
    return False, f"Couldn't send it ({why}). It's on your Desktop instead: {os.path.basename(saved)}"


def forget_base():
    """New wipe or moved base: forget everything that only fits the old one. The harvest timetable counts too:
    it holds the old tables' spots, and the bot would walk to them. The last copies stay as .bak files."""
    for f in (LEARNED, os.path.join(HERE, "schedule.json"), os.path.join(HERE, "schedule2.json")):
        if os.path.exists(f):
            shutil.copy(f, f + ".bak")
            os.remove(f)


TEACH_WAIT = 90  # s. It takes 1-3, but the first time after an update on a busy PC 20 weren't enough (2026-12-24)


def teach_safe():
    import run
    run.token()  # farm_bot reads this file; before the very first Start it isn't there yet
    # A desktop app launched with system Python may not have the capture modules.
    try:
        result = subprocess.run(
            [PY, "-c", "import app,json; print(json.dumps(app.capture_storage_spot()))"],
            cwd=HERE, capture_output=True, text=True, timeout=TEACH_WAIT,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return False, ("Your PC took too long to look at the game. Click into ROB RUN once, stand in front of your storage "
                       "and try again. Or just press Start in your grow room: the bot looks for the storage itself.")
    if result.returncode:
        if "ModuleNotFoundError" in result.stderr:
            return False, "Missing capture components. Run the latest installer again, then reopen the app."
        return False, (result.stderr.strip().splitlines() or ["Storage capture failed."])[-1]
    return json.loads(result.stdout.strip().splitlines()[-1])


def capture_storage_spot():
    """The player stands at their safe with the LARGE SAFE prompt showing: record that spot and facing
    (minimap + compass) as the safe, so the bot never has to search for it by sight. Screenshot only."""
    import importlib
    import math
    import capture
    import inventory
    import learned
    import minimap
    import win32gui
    from farm_bot import compass_heading
    importlib.reload(learned)
    hwnd = win32gui.FindWindow(None, "ROB RUN")
    if not hwnd:
        return False, "ROB RUN isn't open."
    got = capture.WindowCapture(hwnd).grab_detection_frame()
    if got is None:
        return False, "Couldn't take a screenshot of the game (is it minimized?)."
    img = got[0]
    if not (inventory.safe_prompt(img) or inventory.safe_open(img)):
        return False, "Stand close enough to see your safe or nightstand with Open, then press Show it my storage again."
    h = compass_heading(img)
    if h is None:  # no N on the compass: use the minimap outline (needs the map rotation learned)
        o = minimap.outline(img)
        if o is None or learned.angle_sum() is None:
            return False, ("Can't tell which way you're facing. Start the bot once so it learns your map, "
                           "or turn a little so the N shows on the compass while the prompt still shows.")
        home = learned.home()
        cands = []
        for near in (0, 180):
            hh = minimap.heading_from_outline(o[2], near)
            q = None if hh is None else minimap.position(img, hh)
            if q is not None:
                cands.append((math.hypot(q[0] - home[0], q[1] - home[1]) if home else 0, hh))
        if not cands or (home is None and len(cands) > 1):
            return False, "Can't tell which way you're facing: turn so the N shows on the compass and press Show it my storage again."
        h = min(cands)[1]
    p = minimap.position(img, h)
    if p is None:
        return False, "Couldn't read your position on the minimap."
    import prompt
    kind = inventory.safe_kind(img) or prompt.read(img)[0]
    learned.teach_storage(p, h, kind)
    return True, "Storage saved. The bot will walk straight to it."


def taken_at(f):
    """HH:MM a saved screenshot was taken (None if it's gone)."""
    try:
        return time.strftime("%H:%M", time.localtime(os.path.getmtime(f)))
    except OSError:
        return None


def safe_frames_saved():
    """Screenshots of the open safe, oldest first. The bot deletes old runs while the app is reading them,
    so a file can vanish between listing and looking at it."""
    found = []
    for f in glob.glob(os.path.join(RUNS, "*", "*_safe_done.jpg")):
        try:
            found.append((os.path.getmtime(f), f))
        except OSError:
            pass
    return [f for _, f in sorted(found)]


def latest_frame(max_age=None):
    """The bot's newest picture of the game (jpg), if it's not older than `max_age` seconds."""
    dirs = sorted(d for d in glob.glob(os.path.join(RUNS, "2*")) if os.path.isdir(d))
    if not dirs:
        return None
    # by frame number: past 99999 the names get a 6th digit and sort wrong as text
    fs = sorted(glob.glob(os.path.join(dirs[-1], "*.jpg")), key=lambda f: runfiles.frame_number(os.path.basename(f)))
    for f in reversed(fs[-3:]):  # newest may still be being written
        try:
            if max_age is not None and time.time() - os.path.getmtime(f) > max_age:
                return None
            if os.path.getsize(f) > 1000:
                return open(f, "rb").read()
        except OSError:
            pass
    return None


def safe_crop():
    """The LARGE SAFE header (with its $ value) from the last time the bot had the safe open."""
    fs = safe_frames_saved()
    if not fs:
        return None
    import cv2
    import numpy as np
    img = cv2.imread(fs[-1])
    if img is None:
        return None
    h, w = img.shape[:2]
    sx, sy = w / 1430, h / 804
    crop = img[int(113 * sy):int(133 * sy), int(700 * sx):int(797 * sx)]  # just the "$1.880.000" part
    crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    # light text on the safe's grey header -> white text on transparent, to sit on the app's cards
    g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype("float32")
    bg = float(np.median(g))
    a = np.clip((g - bg - 12) / max(1.0, 200 - bg) * 255, 0, 255).astype("uint8")
    out = np.dstack([np.full_like(a, 241), np.full_like(a, 239), np.full_like(a, 246), a])  # --ink colour
    ok, buf = cv2.imencode(".png", out)
    return buf.tobytes() if ok else None


_safe_last = [None]  # the last one that could be read
_ocr_one = threading.Lock()
STORED = os.path.join(RUNS, "_stored.json")  # {place: {"t": when, "value": $}}
_stored_one = threading.Lock()
_safe_cache = {}  # screenshot path -> value in $ (or None if it couldn't be read for sure)


def _ocr_value(img, scale):
    """Read the safe's '$5.778.000' with Windows' own OCR; None unless it's clearly a valid amount."""
    import cv2
    import numpy as np
    h, w = img.shape[:2]
    sx, sy = w / 1430, h / 804
    g = cv2.cvtColor(img[int(110 * sy):int(136 * sy), int(690 * sx):int(800 * sx)], cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, None, fx=scale / sx, fy=scale / sy, interpolation=cv2.INTER_CUBIC)
    g = cv2.normalize(255 - g, None, 0, 255, cv2.NORM_MINMAX)  # dark text on light reads best
    g = cv2.copyMakeBorder(g, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=int(np.median(g)))
    tmp = os.path.join(RUNS, "_ocr_%d.png" % scale)
    cv2.imwrite(tmp, g)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            os.path.join(HERE, "ocr.ps1"), tmp], capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    t = r.stdout.strip().replace(" ", "").replace("o", "0").replace("O", "0").replace(",", ".")
    m = re.fullmatch(r"\$(\d{1,3}(?:\.\d{3})*)", t)  # the game writes $5.778.000; no "$" = a misread
    return int(m[1].replace(".", "")) if m else None


def _value_on(f):
    """The $ on a picture of an open storage, or None: it's being read (in the background), or can't be."""
    if f not in _safe_cache:
        _safe_cache[f] = None  # reading (in the background)

        def work():
            import cv2
            img = cv2.imread(f)
            if img is None:
                return
            with _ocr_one:  # (two storages at once would write over each other's picture)
                a, b = _ocr_value(img, 4), _ocr_value(img, 6)
            _safe_cache[f] = a if a is not None and (a == b or b is None) else (b if a is None else None)
        threading.Thread(target=work, daemon=True).start()
    return _safe_cache[f]


def storages():
    """[{name, value, seen}] of each storage the bot has put weed into in this base: with two grow farms (and the
    house) there are several. The values are kept in a file: the pictures they were read from get deleted."""
    with _stored_one:  # (one request at a time: one that read the file while another wrote it saw nothing in it, wrote
        return _storages()  # that back, and farm 1's $4,068,000 were gone from the total, 2026-12-24 09:29)


def _storages():
    import learned
    try:
        with open(STORED, encoding="utf-8") as f:
            kept = json.load(f)
    except (OSError, ValueError):
        kept = {}
    now, out = dict(kept), []
    for place, (shot, t) in learned.stored().items():
        f = os.path.join(RUNS, *shot.split("/"))
        v = kept[place]["value"] if kept.get(place, {}).get("t") == t else _value_on(f) if os.path.exists(f) else None
        if v is not None:
            now[place] = {"t": t, "value": v}
        elif t - kept.get(place, {}).get("t", 0) < 6 * 3600:
            v = kept[place]["value"]  # the newest picture can't be read (yet): what it was before
        out.append({"name": f"Farm {place}" if place in ("1", "2") else "House", "value": v, "t": t})
    if now != kept:
        try:
            with open(STORED + ".new", "w", encoding="utf-8") as f:
                json.dump(now, f)
            os.replace(STORED + ".new", STORED)
        except OSError:
            pass
    return out


def safe_value(places=None):
    """$ in the storage (all of them together) from the last time the bot had it open and the number could be read
    (the game's info box about an item sometimes covers it). None = not read yet."""
    known = [p["value"] for p in places or [] if p["value"] is not None]
    if known:
        return sum(known)
    fs = safe_frames_saved()
    v = _value_on(fs[-1]) if fs else None
    _safe_last[0] = v if v is not None else _safe_last[0]
    return _safe_last[0]


# ---------------------------------------------------------------- auto-update
# Checks GitHub for a newer release when the app opens (and every 6 hours). Installed copies (made by
# RobRunFarmBot-Setup.exe, so unins000.exe sits next to app.py) update in one click: download the new
# installer, check its SHA-256 against the one GitHub publishes, close the bot, run it silently; the
# installer reopens the app. Copies from the zip/git just get a link to the download page.
REPO = "visualsbyrev-cmyk/robrun-farmbot"
SETUP_NAME = "RobRunFarmBot-Setup.exe"


def app_version():
    try:
        return open(os.path.join(HERE, "VERSION"), encoding="utf-8").read().strip()
    except OSError:
        return "0"


def _vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4]) or (0,)


INSTALLED = os.path.exists(os.path.join(HERE, "unins000.exe"))
UPDATE = {"current": app_version(), "latest": None, "available": False, "notes": "", "page": None,
          "url": None, "sha256": None, "size": 0, "state": "idle", "error": None, "installed": INSTALLED,
          "checked": 0}


def check_update():
    import urllib.request as ur
    try:
        req = ur.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                         headers={"User-Agent": "RobRunFarmBot-updater", "Accept": "application/vnd.github+json"})
        with netsafe.urlopen(req, timeout=15) as r:
            rel = json.loads(r.read())
        asset = next((a for a in rel.get("assets", []) if a.get("name") == SETUP_NAME), None)
        latest = rel.get("tag_name", "").lstrip("v")
        UPDATE.update(latest=latest, page=rel.get("html_url"), notes=(rel.get("body") or "")[:4000],
                      available=_vtuple(latest) > _vtuple(UPDATE["current"]), checked=time.time(), error=None)
        if asset:
            dg = asset.get("digest") or ""
            UPDATE.update(url=asset.get("browser_download_url"), size=asset.get("size", 0),
                          sha256=dg[7:] if dg.startswith("sha256:") else None)
    except Exception as e:  # offline, GitHub down, rate-limited: try again later
        UPDATE["error"] = f"Couldn't check for updates ({type(e).__name__})."


def update_loop():
    while True:
        if load_settings().get("auto_update", True):
            check_update()
        time.sleep(6 * 3600)


def install_update():
    """Download, verify and run the new installer. Returns (ok, message)."""
    import hashlib
    import tempfile
    import urllib.request as ur
    if not (UPDATE["available"] and UPDATE["url"]):
        return False, "No update available."
    if not INSTALLED:
        return False, "This copy wasn't installed with the installer: download the update from the page."
    if not UPDATE["sha256"]:
        return False, "GitHub didn't give a checksum for the update, so it won't be installed automatically."
    try:
        UPDATE.update(state="downloading", error=None)
        dest = os.path.join(tempfile.gettempdir(), f"RobRunFarmBot-Setup-{UPDATE['latest']}.exe")
        h = hashlib.sha256()
        req = ur.Request(UPDATE["url"], headers={"User-Agent": "RobRunFarmBot-updater"})
        with netsafe.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
            while True:
                b = r.read(1 << 16)
                if not b:
                    break
                h.update(b)
                f.write(b)
        if h.hexdigest().lower() != UPDATE["sha256"].lower():
            os.remove(dest)
            UPDATE.update(state="idle", error="The download didn't match GitHub's checksum, so it wasn't installed.")
            return False, UPDATE["error"]
        UPDATE["state"] = "installing"
        BOT.stop()
        OVERLAY.stop()
        # /UPDATE=1 tells our installer to reopen the app when it's done
        subprocess.Popen([dest, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1"],
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0x8))
        return True, "Updating: the app closes and reopens in a minute."
    except Exception as e:
        UPDATE.update(state="idle", error=f"Update failed: {e}")
        return False, UPDATE["error"]


# ---------------------------------------------------------------- Telegram (phone.py)
WORTH = {"uncommon": 4000, "epic": 6000, "legendary": 8000}  # $ a bag, as on the page


def table_worth():
    """$ an average harvest brings, from the bushes on the Farm page: the same sum as "This session" on the page."""
    import farmsetup
    each = []
    for path in [None] + ([farmsetup.PATH2] if load_settings()["two_farms"] else []):
        f = farmsetup.load(path)
        for t in f["tables"].values():
            if any(t["pots"]):
                each.append(sum(WORTH.get(k, 0) for k in t["pots"]) * (3 + (0.75 if f["reservoir"] else 0)))
    return sum(each) / len(each) if each else 72000


def snapshot(path):
    """A picture of the game window as it is now, into `path` (runs in its own process, like capture_storage_spot)."""
    import capture
    import cv2
    import win32gui
    h = win32gui.FindWindow(None, "ROB RUN")
    if not h:
        return "ROB RUN isn't open."
    if win32gui.IsIconic(h):
        return "ROB RUN is minimized, so there's no picture."
    got = capture.WindowCapture(h).grab_detection_frame()
    if got is None:
        return "Couldn't take a picture of the game."
    cv2.imwrite(path, got[0], [cv2.IMWRITE_JPEG_QUALITY, 85])
    return ""


class PhoneApp:
    """What phone.py may ask of the app and do with it."""
    def __init__(self):
        self.at = (None, 0)  # which run's log was read, and how far

    def run(self):
        return BOT.started, BOT.running()

    def log(self):
        run, pos = self.at
        if run != BOT.started:
            run, pos = BOT.started, 0
        try:
            with open(LOG, "rb") as f:
                f.seek(pos)
                new = f.read()
        except OSError:
            new = b""
        new = new[:new.rfind(b"\n") + 1]  # whole lines
        self.at = (run, pos + len(new))
        return new.decode("utf-8", "ignore").replace("\r", "")

    def state(self):
        return run_state(read(LOG), "")[0]

    def facts(self):
        import importlib
        import learned
        importlib.reload(learned)
        log, sched = read(LOG), schedule_info() or {}
        state, error = run_state(log, read(ERR))
        n = count_harvests(log)
        return {"state": state, "error": error, "mode": BOT.mode, "harvests": n, "earned": round(n * table_worth()),
                "uptime": time.time() - BOT.started if BOT.started else 0, "storage": safe_value(storages()),
                "next_s": sched.get("next_s"), "grow_min": sched.get("grow_min")}

    def picture(self):
        path = os.path.join(RUNS, "_phone.jpg")
        try:
            r = subprocess.run([PY, "-c", "import app,sys; print(app.snapshot(sys.argv[1]))", path], cwd=HERE, capture_output=True,
                               text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            why = r.stdout.strip() if r.returncode == 0 else "Couldn't take a picture of the game."
            if why:
                return None, why
            with open(path, "rb") as f:
                return f.read(), None
        except (OSError, subprocess.TimeoutExpired):
            return None, "Couldn't take a picture of the game."
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def last_picture(self):
        return latest_frame(60)

    def cant_start(self):
        if not load_settings()["keys_set"]:
            return "Press Start once in the app on your PC first: it asks for your keys."
        if game_window() == "not open":
            return "ROB RUN isn't open on your PC, so the bot can't start."
        return None

    def start(self):
        return BOT.start()

    def pause(self):
        BOT.control("pause")

    def resume(self):
        BOT.control("run")

    def stop(self):
        threading.Thread(target=BOT.stop, daemon=True).start()


PHONE = phone.Phone(os.path.join(HERE, "telegram.json"), PhoneApp())


def qr_png(text):
    """A QR code to scan with the phone."""
    import cv2
    q = cv2.QRCodeEncoder_create().encode(text)
    q = cv2.copyMakeBorder(cv2.resize(q, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST), 24, 24, 24, 24,
                           cv2.BORDER_CONSTANT, value=255)
    return cv2.imencode(".png", q)[1].tobytes()


def phone_do(d):
    """The Telegram card's buttons. (ok, message)."""
    do = d.get("do")
    if do == "connect":
        return PHONE.connect(d.get("code", ""))
    if do == "disconnect":
        PHONE.disconnect()
        return True, "Telegram disconnected"
    if do == "test":
        return PHONE.test()
    if do == "open":
        import webbrowser
        webbrowser.open(PHONE.link(d.get("what")))
        return True, ""
    if do == "set":
        PHONE.change(d)
        return True, "Saved"
    return False, "?"


# ---------------------------------------------------------------- web server
last_poll = [time.time()]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", keep=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "max-age=3600" if keep else "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def local_only(self):
        """Refuse requests not addressed to this PC (blocks DNS-rebinding pages from reading the token)
        and POSTs sent by other web pages."""
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def ok_token(self):
        return self.headers.get("X-App-Token") == TOKEN or f"t={TOKEN}" in self.path

    def do_GET(self):
        if not self.local_only():
            return self.send(403, {"error": "forbidden"})
        p = self.path.split("?")[0]
        if p.startswith("/fonts/") and re.fullmatch(r"/fonts/[\w.-]+\.woff2", p):
            try:
                return self.send(200, open(os.path.join(HERE, "ui", "fonts", p[7:]), "rb").read(), "font/woff2")
            except OSError:
                return self.send(404, {})
        if p.startswith("/room/") and re.fullmatch(r"/room/\w+\.webp", p):
            try:
                return self.send(200, open(os.path.join(HERE, "ui", "room", p[6:]), "rb").read(), "image/webp", keep=True)
            except OSError:
                return self.send(404, {})
        if p == "/icon.png":
            try:
                return self.send(200, open(os.path.join(HERE, "ui", "icon.png"), "rb").read(), "image/png")
            except OSError:
                return self.send(404, {})
        if p == "/":
            html = read(UI).replace("__TOKEN__", TOKEN)
            return self.send(200, html, "text/html; charset=utf-8")
        if not self.ok_token():
            return self.send(403, {"error": "forbidden"})
        last_poll[0] = time.time()
        if p == "/api/status":
            return self.send(200, status())
        if p == "/api/frame.jpg":
            b = latest_frame()
            return self.send(200, b, "image/jpeg") if b else self.send(404, {})
        if p == "/api/safe.png":
            b = safe_crop()
            return self.send(200, b, "image/png") if b else self.send(404, {})
        if p == "/api/qr.png":
            try:
                return self.send(200, qr_png(PHONE.link("bot" if "what=bot" in self.path else "botfather")), "image/png")
            except Exception:  # a copy without the picture modules: the button next to it does the same
                return self.send(404, {})
        if p == "/api/log":
            return self.send(200, {"log": read(LOG)[-20000:], "err": read(ERR)[-4000:]})
        self.send(404, {})

    def do_POST(self):
        if not self.local_only() or not self.ok_token():
            return self.send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            data = {}
        p = self.path.split("?")[0]
        if p in ("/api/start", "/api/walk", "/api/deposit", "/api/route_try") \
                and not load_settings()["keys_set"]:
            # first Start: the page asks for the player's keybinds, then starts
            return self.send(200, {"ok": False, "need_keys": True, "msg": "Set your keybinds first."})
        if p == "/api/start":
            ok, msg = BOT.start()
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/walk":  # to the grow room from anywhere in the base, and stop there
            ok, msg = BOT.start(["--walk-home"], mode="walk")
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/deposit":
            ok, msg = BOT.start(["--bank-now"], mode="deposit")
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/route_try":  # one real trip now with what's in the bag (the main safe needn't be full)
            if not load_settings()["house_safes"]:
                return self.send(200, {"ok": False, "msg": "Turn on House safes first."})
            if BOT.running():
                return self.send(200, {"ok": False, "msg": "Stop the bot first."})
            import importlib
            import learned
            importlib.reload(learned)  # the newest learned.json: this writes all of it back
            learned.forget_slots()     # look at every place again: there may be new safes
            ok, msg = BOT.start(["--storage-now"], mode="storage")
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/overlay_move":
            OVERLAY_MOVE["on"] = bool(data.get("on"))
            OVERLAY.sync()
            return self.send(200, {"ok": True})
        if p == "/api/overlay_pos":  # sent by the strip when it's dropped
            saved = save_settings({"overlay_pos": "custom", "overlay_x": data.get("x", 500),
                                   "overlay_y": data.get("y", 60)})
            return self.send(200, {"ok": True, "settings": saved})
        if p == "/api/pause":
            BOT.control("pause")
            return self.send(200, {"ok": True})
        if p == "/api/resume":
            BOT.control("run")
            return self.send(200, {"ok": True})
        if p == "/api/stop":
            threading.Thread(target=BOT.stop, daemon=True).start()
            return self.send(200, {"ok": True})
        if p == "/api/settings":
            saved = save_settings(data)
            OVERLAY.sync()
            return self.send(200, {"ok": True, "settings": saved})
        if p == "/api/farm":  # the bushes and upgrades on the Farm page; a running bot picks it up by itself
            import farmsetup
            n = 2 if data.get("no") == 2 else 1
            try:
                farmsetup.save(data, farmsetup.PATH2 if n == 2 else None)
            except OSError as e:
                return self.send(200, {"ok": False, "msg": f"Couldn't save your tables: {e}"})
            return self.send(200, {"ok": True, "farm": farm_info(n)})
        if p == "/api/reset_settings":  # timing/behaviour back to defaults; the keybinds stay the player's
            cur = load_settings()
            json.dump({**DEFAULTS, **{k: v for k, v in cur.items() if k.startswith("key")}},
                      open(SETTINGS, "w", encoding="utf-8"), indent=2)
            OVERLAY.sync()
            return self.send(200, {"ok": True, "settings": load_settings()})
        if p == "/api/check_update":
            check_update()
            return self.send(200, {"ok": UPDATE["error"] is None, "msg": UPDATE["error"] or (
                f"Version {UPDATE['latest']} is available." if UPDATE["available"] else "You're up to date.")})
        if p == "/api/update":
            ok, msg = install_update()
            if ok:  # let the reply reach the page, then close so the installer can replace our files
                threading.Timer(1.5, lambda: os._exit(0)).start()
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/open_page":
            import webbrowser
            if UPDATE["page"] and UPDATE["page"].startswith("https://github.com/"):
                webbrowser.open(UPDATE["page"])
            return self.send(200, {"ok": True})
        if p == "/api/teach_safe":
            if BOT.running():
                return self.send(200, {"ok": False, "msg": "Stop the bot first, then stand at your safe."})
            try:
                ok, msg = teach_safe()
            except Exception as e:
                ok, msg = False, f"Couldn't save the safe: {e}"
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/bug_report":
            try:
                ok, msg = bug_report(data.get("note", ""), data.get("from", ""))
            except Exception as e:
                ok, msg = False, f"Couldn't make the report: {e}"
            return self.send(200, {"ok": ok, "msg": msg})
        if p == "/api/phone":
            ok, msg = phone_do(data)
            return self.send(200, {"ok": ok, "msg": msg, "phone": PHONE.public()})
        if p == "/api/forget_base":
            if BOT.running():
                return self.send(200, {"ok": False, "msg": "Stop the bot first."})
            try:
                forget_base()
            except OSError as e:
                return self.send(200, {"ok": False, "msg": f"Couldn't forget it: {e}"})
            return self.send(200, {"ok": True})
        self.send(404, {})


def find_edge():
    for p in (os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
              os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe")):
        if os.path.exists(p):
            return p
    return shutil.which("msedge")


class WindowApi:
    """Called from the page's own title bar (the window has no Windows frame)."""
    def __init__(self):
        self._window = None  # private: pywebview skips it when exposing the API to the page

    def minimize(self):
        self._window.minimize()

    def close(self):
        self._window.destroy()


def set_window_icon(title, ico):
    """Give our window the RR icon (title bar, Alt+Tab, taskbar) instead of Python's, and tell
    WindowPilot not to bring it back on top after each game input."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.FindWindowW.restype = wintypes.HWND
    u.LoadImageW.restype = wintypes.HANDLE
    u.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SendMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
    for _ in range(50):
        hwnd = None
        pid = wintypes.DWORD()
        u.FindWindowExW.restype = wintypes.HWND
        u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
        while (hwnd := u.FindWindowExW(None, hwnd, None, title)):
            u.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            if pid.value == os.getpid():
                break
        if hwnd:
            break
        time.sleep(0.1)
    else:
        return
    # When the bot briefly focuses the game, WindowPilot puts the previously active window back on top.
    # Not this one: if you pressed Start here, the game should stay in front while it farms.
    u.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
    u.SetPropW(hwnd, "WindowPilot.NoRestore", 1)
    big = u.LoadImageW(None, ico, 1, 48, 48, 0x10)    # IMAGE_ICON, LR_LOADFROMFILE
    small = u.LoadImageW(None, ico, 1, 16, 16, 0x10)
    if big:
        u.SendMessageW(hwnd, 0x80, 1, big)            # WM_SETICON, ICON_BIG
    if small:
        u.SendMessageW(hwnd, 0x80, 0, small)          # WM_SETICON, ICON_SMALL


def focus_existing(title):
    """If the app is already open, bring it to the front and return True. Only real app windows count:
    after the app was ended in Task Manager, Explorer can keep a taskbar tab proxy with the same title
    (class Windows.Internal.Shell.TabProxyWindow), which made the app refuse to start again."""
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    u.FindWindowExW.restype = wintypes.HWND
    u.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    buf = ctypes.create_unicode_buffer(256)
    hwnd = None
    while True:
        hwnd = u.FindWindowExW(None, hwnd, None, title)
        if not hwnd:
            return False
        u.GetClassNameW(hwnd, buf, 256)
        if "TabProxy" in buf.value:
            continue
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
        u.SetForegroundWindow(hwnd)
        return True


def main():
    if focus_existing("Rob Run Farm Bot"):
        return  # already open: one app at a time (two would fight over the bot)
    keep_house_safes()
    try:  # our own taskbar entry (not grouped under Python), so it shows our icon
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RobRun.FarmBot")
    except Exception:
        pass
    # On Windows a stale app can otherwise serve requests from the same port.
    ThreadingHTTPServer.allow_reuse_address = False
    ThreadingHTTPServer.request_queue_size = 64  # the Farm page asks for a few dozen pictures at once
    srv = None
    for port in (47840, 47841, 47842, 0):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), H)
            break
        except OSError:
            continue
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("ROB RUN Farm Bot app:", url)
    OVERLAY.url = url.rstrip("/")
    OVERLAY.sync()
    threading.Thread(target=update_loop, daemon=True).start()
    PHONE.begin()
    try:
        import webview  # pywebview: a borderless window with our own title bar
    except ImportError:
        webview = None
    if webview is not None and "--browser" not in sys.argv:
        api = WindowApi()
        api._window = webview.create_window("Rob Run Farm Bot", url, js_api=api, width=1280, height=720,
                                           min_size=(1024, 576), frameless=True, easy_drag=False,
                                           background_color="#16141b")
        ico = os.path.join(HERE, "ui", "icon.ico")
        api._window.events.shown += lambda: threading.Thread(
            target=set_window_icon, args=("Rob Run Farm Bot", ico), daemon=True).start()
        webview.start(icon=ico)  # private mode: a fresh browser profile each run, so a stuck old one can't block it
    else:  # no pywebview: Edge app window (with the normal Windows title bar)
        edge = find_edge()
        if edge:
            profile = os.path.join(os.environ.get("LOCALAPPDATA", HERE), "RobRunFarmBot", "window")
            win = subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1280,752",
                                    "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"])
            win.wait()
            time.sleep(1.0)
            while time.time() - last_poll[0] < 4:
                time.sleep(2)
        else:
            import webbrowser
            webbrowser.open(url)
            while time.time() - last_poll[0] < 30:
                time.sleep(5)
    OVERLAY.stop()
    was_running = BOT.running()
    BOT.stop()
    if was_running:  # the last word on the phone: nobody watches the farm any more
        PHONE.look()
        PHONE.flush()
    srv.shutdown()


if __name__ == "__main__":
    main()
