"""ROB RUN farm bot v2: find a ready grow table, turn to it, walk to it, harvest, repeat.

  .venv/Scripts/python.exe farm.py                     # farm: harvest ready tables, walking between them
  .venv/Scripts/python.exe farm.py --goto growing      # test walking: go to the nearest *growing* table, no E
  .venv/Scripts/python.exe farm.py --max-harvests 5

Stop: F8 (anywhere, even in game); pause/resume: Pause/Break; Ctrl+C here, or Ctrl+Alt+End (WindowPilot pause refuses every key/mouse action).
"""
import argparse
import asyncio
import json
import math
import os
import statistics
import threading
import time

import cv2
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import hotkey
import inventory
import learned
import minimap
import prompt
import runfiles
import basemap
import farmsetup
import roomtimes
import schedule
import spots
from farm_bot import TOKEN, WP_URL, compass_heading, decode, detect, find_lamps, fmt, harvest_bar, HARVEST_BAR_MIN

HERE = os.path.dirname(os.path.abspath(__file__))
SCHED_PATH = os.path.join(HERE, "schedule.json")  # harvest spots + grow times (user data, never shipped)
SCHED_PATH2 = os.path.join(HERE, "schedule2.json")  # the same for the second grow farm
BASE_W, BASE_H = 1430, 804  # detection frame size (16:9); see normalize()
CENTER_X = 715          # crosshair x in the 1430x804 screenshot
AIM_TOL = 45            # px: icon this close to center counts as "facing it"
COUNTS_PER_PX = 1.6     # mouse counts per screenshot pixel (measured 1.7 far .. 3.9 near; undershoot, loop corrects)
SCAN_STEP = 700         # counts per turn while searching (~20 degrees)
WALK_STEP = 0.45        # seconds of W per step
MAX_HOLD = 1.5          # s: longest W hold before looking again (once the walking speed is learned)
MAX_STRIDE = 3.0        # s: longest W hold while steering along the way (the next one follows on without a stop)
WALK_SPEED = 3.9        # px a second with W down, until it's learned (300 steps on 2026-12-21: 0.25 s = 1.2, 0.45 s = 2.0)
STRIDE = os.environ.get("ROBRUN_STRIDE", "1") != "0"  # walk in one go; 0 = step, stop and look, step (as up to 1.9.1)
RUN = os.environ.get("ROBRUN_RUN", "1") != "0"  # hold the run key as well on straight stretches (never through doors)
RUN_SPEED = 6.0         # px a second running (measured 2026-12-23: 6.1, against 4.1 walking)
RUN_OUT = 1.6           # px before a corner or the end: back to walking, so it gets there as exactly as ever
RUN_MIN = 1.8           # px: a shorter stretch isn't worth running
MAIN_RECHECK = 2 * 3600 # s: once the main safe was full, go straight to the other safes for this long
STORAGE_DOWN = (220, 180)  # tilts (one after the other) that bring a nightstand's prompt into view
GROW_ROOM_DOWN = (*STORAGE_DOWN, 160)  # in the grow room one more, for a small nightstand
STORAGE_MIN_FREE = 3    # the house trip only with the bag full: fewer free slots than this (player's rule)
FARM_TRIP = 35          # s before a table in the other farm is ready: set off (31 to 41 s on the first night)
FARM_STAY = 100         # s: a table in this farm that's ready within this time comes first
FARM_RETRY = 20 * 60    # s: the other farm couldn't be reached: try again after this
RAID_STAY = 20 * 60     # s after the game last said "your base is under attack": no door is opened to go outside
STAND_STILL = 8 * 60    # s: take a step after this long. The game puts a player out of the server 30 min after the last one
LOOKAHEAD = 3.0         # px: follow_path aims at the path this far ahead instead of stopping at each point
COUNTS_PER_DEG = 19.4   # mouse counts per degree of camera turn (measured: 700 counts = 36 deg on the minimap/compass)
FULL_TURN = int(360 * COUNTS_PER_DEG)
TOUR_TURNS = 12         # views per look-around in the tour (30 degrees each)
TOUR_PX_COUNTS = 1.6    # counts per screen px when aiming at far lamps
TOUR_TILT = 500         # mouse counts to tilt the camera up while touring (~14 degrees)
HARVEST_GRACE = 1.5     # s to stay after Harvest greys out, until the reward lands
LEVEL_UP = 1400         # counts up from straight down = the normal view (slightly down, tables + icons)
SAFE_TILT = 350         # tilt up while searching for the safe (walls visible, not just floor)
SAFE_HEADING = -45      # compass heading (deg east of north) toward the safe room

# The player's own keybinds (the app asks for them before the first Start). The code says "w", "a", "s",
# "d", "interact", "inventory", "transfer", "run"; Bot.call() turns those into the player's keys, so a game set
# up with F to interact (seen on a friend's PC: E did nothing) works the same as the default E.
KEYMAP = {"w": "w", "a": "a", "s": "s", "d": "d", "interact": "e", "inventory": "tab", "transfer": "ctrl",
          "run": "shift"}


class DoorError(Exception):
    """A door on the storage route couldn't be opened or passed. Raised only when nothing is left open."""


def player_keys(combo: str) -> str:
    """'w+a' -> the player's forward+left keys; names not in KEYMAP (esc) pass through."""
    return "+".join(KEYMAP.get(part, part) for part in combo.split("+"))


class Bot:
    def __init__(self, s, log_dir):
        self.s = s
        self.log_dir = log_dir
        self.frames = runfiles.FrameKeeper()  # keeps only the newest everyday frames
        self.n = 0
        self.times = {}  # name -> [ms, ...] for the timing report
        self.gain = COUNTS_PER_PX  # mouse counts per px of icon offset, learned while turning
        self.sens = 1.0  # this player's mouse sensitivity vs the reference (set by calibrate_sensitivity)
        self.yaw = 0  # camera heading in mouse counts since start
        self.fx = 1.0  # screenshot px per 1430-wide detection px (1.0 unless the window is small)
        self.h_ref, self.yaw_ref = None, 0  # last known compass heading and the yaw it was read at
        self.trail = []  # recent minimap positions (for learning the route to the safe)
        self.last_pos = None
        self.last_heading = None
        self.pos_frame = -1      # frame number last_pos was read from
        self.walked = False      # a W step since the last screenshot
        self.safe_full = False   # the last deposit left weed behind with no empty safe slot in view
        self.bag_after = None    # bag as seen in the safe screen after the last deposit
        self.min_free = 3        # set from --min-free: go to the safe below this many free slots
        self.bag_fails = 0       # bag checks in a row where the inventory key didn't open the bag
        self.walk_stuck = 0      # W steps in a row that didn't change the view
        self.trip_ref = None     # on a storage trip: last position (picks the right side of the minimap)
        self.prompt_pose = (None, None)  # where the last door/safe prompt showed (position, heading)
        self.main_full_since = None  # when the main safe was last found full (skip it for a while)
        self.storage_full = set()  # storage route steps whose safe had no room (this run)
        self.unsticks = 0
        self._thumb = None       # small grey copy of the last frame's upper part (stuck detection)
        self.cap = None  # capture.WindowCapture for the game window (set in main), else WindowPilot screenshots
        self.hands = None  # hands.Hands for the game window: steering while W is held (set in main with cap)

    def _t(self, name, t0):
        self.times.setdefault(name, []).append((time.perf_counter() - t0) * 1000)

    def timing_report(self):
        lines = ["timing (ms):  step                     n   median     max    total s"]
        for k, v in sorted(self.times.items(), key=lambda kv: -sum(kv[1])):
            v2 = sorted(v)
            lines.append(f"  {k:<30} {len(v):>4} {v2[len(v2) // 2]:8.0f} {v2[-1]:8.0f} {sum(v) / 1000:9.1f}")
        txt = "\n".join(lines)
        print(txt)
        with open(os.path.join(self.log_dir, "timing.txt"), "w", encoding="utf-8") as f:
            f.write(txt + "\n")

    async def call(self, name, **args):
        while hotkey.paused.is_set():  # Pause key: hold every action (input and screenshots) until resumed
            await asyncio.sleep(0.2)
        t0 = time.perf_counter()
        if name == "hold_key":
            self.stepped = time.time()
        if name in ("hold_key", "press_key"):
            args["keys"] = player_keys(args["keys"])
        if args.get("modifiers"):
            args["modifiers"] = player_keys(args["modifiers"])
        if name in ("click", "scroll", "drag") and args.get("mode") == "foreground" and self.hands is not None and self.hands.on_top():
            print("  another window was lying over the game: the game is on top again")
            await asyncio.sleep(0.05)
        r = await self.s.call_tool(name, args)
        self._t(f"wp.{name}", t0)
        txt = " ".join(c.text for c in r.content if c.type == "text")
        if r.is_error:
            raise RuntimeError(f"{name}: {txt}")
        return r, txt

    AT_MENU = ("The game isn't in your server any more (it went back to its start menu), so the bot stopped. Join your server "
               "again, walk to your grow room, then press Start farming again.")
    no_map = (0, 0.0)  # pictures in a row without a minimap reading, and when the last good one was
    attacked = -math.inf   # when the game last said that the base is under attack

    def raid_notice(self, img):
        """Write it down when the game says that the base is under attack: the app shows it, and rings the player's phone."""
        if inventory.under_attack(img):
            if time.time() - self.attacked > 30:  # (one notice is in several pictures)
                print("\n*** YOUR BASE IS UNDER ATTACK ***", flush=True)
            self.attacked = time.time()

    # An open door is the way in for raiders. So while a raid is on the bot stays in the farm it's in, harvests there, and
    # leaves the other farm and the house alone. If it's outside when the notice comes, it goes on in through the next door.
    sheltering = False

    def raid_left(self) -> float:
        """How long the bot still stays inside because of a raid (0: there's none)."""
        return max(0.0, self.attacked + RAID_STAY - time.time())

    def raid_news(self):
        left = self.raid_left()
        if left and not self.sheltering:
            print(f"  raid: staying inside with the doors shut until {time.strftime('%H:%M', time.localtime(time.time() + left))}")
        elif self.sheltering and not left:
            print(f"  raid: no new attack for {RAID_STAY // 60} min, going on as usual")
        self.sheltering = left > 0

    async def wait_out_raid(self):
        """Nothing left to do in here (or the way leads outside): wait until it's over."""
        self.raid_news()
        while (left := self.raid_left()) > 0:
            await self.rest(min(10.0, left))
            await self.stretch()
            await self.see("_watch")
        self.raid_news()

    async def rest(self, secs):
        """Stand still for `secs`, with an eye on that notice: it's gone again after a few seconds."""
        t_end, took = time.time() + secs, 0.0
        while (left := t_end - time.time()) > 0:
            await asyncio.sleep(min(left, max(2.0, 8 * took)))
            if self.cap is not None and not hotkey.paused.is_set() and time.time() < t_end:
                t0 = time.time()
                got = await asyncio.to_thread(self.cap.grab_detection_frame, (BASE_W, BASE_H))
                took = time.time() - t0
                if got is not None:
                    self.raid_notice(got[0])

    async def see(self, tag="", plants=True, walking=False):
        """One screenshot: (picture, icons and menus in it). plants=False: don't look for those (takes longer than the
        rest of a look together). walking: W is down, so the picture is taken without holding anything else up."""
        got = None
        if self.cap is not None and not hotkey.paused.is_set():
            t0 = time.perf_counter()
            # direct: ~120 ms vs ~180 via WindowPilot
            got = await asyncio.to_thread(self.cap.grab_detection_frame, (BASE_W, BASE_H)) if walking else \
                self.cap.grab_detection_frame((BASE_W, BASE_H))
            self._t("capture", t0)
        if got is not None:
            img, self.fx = got
            h, w = img.shape[:2]
            cw, ch = self.cap.client_size()
            if abs(cw / max(1, ch) - BASE_W / BASE_H) > 0.02:
                raise SystemExit(f"Game window is {cw}x{ch} in screenshots, not 16:9. Set the game to a 16:9 "
                                 "resolution, or recalibrate for this aspect ratio: see AGENTS.md.")
        else:
            r, _ = await self.call("screenshot")
            t0 = time.perf_counter()
            img = self.normalize(decode(next(c.data for c in r.content if c.type == "image")))
            self._t("decode", t0)
        t0 = time.perf_counter()
        # away from the grow room there's no plant to find, and looking for one took a third of every look
        d = {"ready": [], "growing": [], "harvest_menu": [], "table_menu": []} if self.outside or not plants else detect(img)
        self._t("detect", t0)
        # stuck detection: did the last W step change the scene? (upper part only: the character's own
        # walking animation fills the lower middle of the screen)
        thumb = cv2.resize(cv2.cvtColor(img[90:430], cv2.COLOR_BGR2GRAY), (96, 34), interpolation=cv2.INTER_AREA)
        if self.walked and self._thumb is not None:
            change = float(cv2.absdiff(thumb, self._thumb).mean())
            self.walk_stuck = self.walk_stuck + 1 if change < 3.0 else 0  # measured: stuck 0.5-1.4, walking 13-41
        self.walked = False
        self._thumb = thumb
        self.n += 1
        t0 = time.perf_counter()
        path = os.path.join(self.log_dir, f"{self.n:05d}{tag}.jpg")
        cv2.imwrite(path, img)
        self.shot = path
        self.frames.saved(path)
        self._t("save_frame", t0)
        self.raid_notice(img)
        if inventory.error_screen(img):
            raise SystemExit("The game lost its connection to the server and shows an error screen, so the bot stopped. "
                             "Restart ROB RUN, walk to your grow room, then press Start farming again.")
        if inventory.start_menu(img):
            raise SystemExit(self.AT_MENU)
        if inventory.knocked_out(img):  # no key does anything now, and coming back out would open the doors to whoever it was
            raise SystemExit("Another player knocked your character out, so the bot stopped. "
                             + ("It was at a door just then: check that it's shut. " if hotkey.door_open.is_set() else
                                "Every door it used is shut. ")
                             + "Look around your base before you respawn, then press Start farming again in your grow room.")
        t0 = time.perf_counter()
        p = self.position_quick(img)
        self.pos_frame = self.n if p is not None else self.pos_frame  # which frame last_pos is from
        if p is not None:
            self.trail.append(p)
            del self.trail[:-40]
            self.last_pos = p
        self.no_map = (0, time.time()) if p is not None else (self.no_map[0] + 1, self.no_map[1])
        # no minimap for a long time, though it was there before: the menu without its welcome, or something over the game
        if self.no_map[0] >= 150 and time.time() - self.no_map[1] > 180 and len(self.trail) >= 20:
            raise SystemExit(self.AT_MENU)
        self._t("minimap", t0)
        return img, d

    def normalize(self, img):
        """All detection works in a 1430x804 frame (what WindowPilot sends for any 16:9 window from about
        1440x810 up). Smaller 16:9 windows are scaled up here; clicks are scaled back in click_at().
        Other aspect ratios move the HUD: stop with a pointer to the recalibration guide."""
        h, w = img.shape[:2]
        if (w, h) == (BASE_W, BASE_H):
            self.fx = 1.0
            return img
        if abs(w / h - BASE_W / BASE_H) > 0.02:
            raise SystemExit(f"Game window is {w}x{h} in screenshots, not 16:9. Set the game to a 16:9 "
                             "resolution, or recalibrate for this aspect ratio: see AGENTS.md.")
        self.fx = w / BASE_W
        return cv2.resize(img, (BASE_W, BASE_H), interpolation=cv2.INTER_LINEAR)

    async def click_at(self, x, y, **kw):
        await self.call("click", x=round(x * self.fx), y=round(y * self.fx), **kw)

    async def drag_to(self, x0, y0, x1, y1, **kw):
        s = self.fx
        await self.call("drag", x0=round(x0 * s), y0=round(y0 * s), x1=round(x1 * s), y1=round(y1 * s), **kw)

    def timed(self, name, fn, *a):
        t0 = time.perf_counter()
        try:
            return fn(*a)
        finally:
            self._t(name, t0)

    async def _send_look(self, dx, dy, duration=None):
        """Mouse movement in REFERENCE counts (the sensitivity the bot was tuned at), scaled to this
        player's sensitivity (self.sens) and split into WindowPilot's 1500-count steps."""
        rx, ry = round(dx * self.sens), round(dy * self.sens)
        while rx or ry:
            sx, sy = max(-1500, min(1500, rx)), max(-1500, min(1500, ry))
            d = duration if duration is not None else 0.0  # instant: measured exact, settled at once
            await self.call("look", dx=sx, dy=sy, duration=d)
            rx, ry = rx - sx, ry - sy

    async def look(self, dx):
        dx = int(max(-1500, min(1500, dx)))
        await self._send_look(dx, 0)
        self.walk_stuck, self._thumb = 0, None  # a turn changes the view: stuck counting starts over
        self.yaw += dx  # camera heading in reference counts (only look() turns the camera)

    async def tilt(self, dy, duration=0.0):
        """Camera up (negative) / down (positive), in reference counts."""
        await self._send_look(0, dy, duration)

    async def calibrate_sensitivity(self):
        """Measure this player's mouse sensitivity with the HUD compass: turn a known amount and read how
        many degrees it turned. Everything the bot does with the camera is then scaled to match (the
        reference is the sensitivity it was tuned at: 19.4 counts per degree). Takes a few seconds."""
        self.sens = 1.0
        h0 = None
        for _ in range(6):  # find the "N" on the compass
            img, _ = await self.see("_cal")
            h0 = compass_heading(img)
            if h0 is not None:
                break
            await self.call("look", dx=900, dy=0, duration=0.4)  # raw counts: some heading change at any sensitivity
            await asyncio.sleep(0.25)
        if h0 is None:
            print("  sensitivity: compass N not found, keeping the default")
            return
        ratios = []
        for raw in (300, 300, 150):
            step = -raw if h0 > 0 else raw  # turn toward the middle of the compass so N stays on it
            await self.call("look", dx=step, dy=0, duration=0.3)
            await asyncio.sleep(0.35)
            img, _ = await self.see("_cal")
            h1 = compass_heading(img)
            if h1 is None:
                continue
            deg = ((h1 - h0 + 180) % 360) - 180
            if abs(deg) >= 2 and (deg > 0) == (step > 0):
                ratios.append((abs(step) / abs(deg)) / COUNTS_PER_DEG)  # player's counts/deg vs reference
            h0 = h1
        if ratios:
            self.sens = max(0.1, min(10.0, statistics.median(ratios)))
            print(f"  sensitivity: {self.sens:.2f}x the reference ({COUNTS_PER_DEG * self.sens:.1f} counts per degree)")
        else:
            print("  sensitivity: couldn't measure, keeping the default")

    async def turn(self, dx):
        """Turn by any amount (look() is capped at 1500 counts per call)."""
        dx = int(dx)
        while dx:
            step = max(-1500, min(1500, dx))
            await self.look(step)
            dx -= step

    async def walk(self, secs=WALK_STEP, stuck_check=False):
        """W for `secs`. stuck_check=True (explore/tour: routines with no blocked-handling of their own):
        3 full steps in a row that don't change the view -> unstick() first. walk_to/goto/the safe trip
        have their own detours, so they leave it off (both reacting would undo each other)."""
        if stuck_check and self.walk_stuck >= 3:
            await self.unstick()
        await self.call("hold_key", keys="w", seconds=secs)
        self.walked = stuck_check and secs >= WALK_STEP * 0.9  # short steps barely move the view

    async def unstick(self):
        """Walking hasn't changed the view for 3 steps: we're pushing into something. Back off, sidestep
        (alternating sides each time) and turn a little, then carry on with whatever we were doing."""
        self.unsticks += 1
        side = "a" if self.unsticks % 2 else "d"
        print(f"  stuck (view unchanged for 3 steps): backing up and stepping {'left' if side == 'a' else 'right'}")
        await self.call("hold_key", keys="s", seconds=0.5)
        await self.call("hold_key", keys=side, seconds=0.7 + 0.2 * (self.unsticks % 3))
        await self.turn(int((30 if side == "d" else -30) * COUNTS_PER_DEG))
        self.walk_stuck = 0

    async def goto(self, kind: str, max_steps=40, pick="nearest") -> bool:
        """Turn toward the nearest `kind` icon ('ready' or 'growing') and walk until its table menu shows."""
        scans = 0
        walked = False
        locked = False
        last_turn = 0          # turn we just made toward the icon (0 = last action wasn't an aim turn)
        aim_off = None         # icon offset when that turn was made (for learning the gain)
        target_cx = CENTER_X   # screen x of the table we're heading for
        widths = []            # icon width after each walk step (should grow as we get closer)
        detours = 0
        prev = None            # (cx, w) after the last walk, for stuck detection
        stuck = 0
        hidden = 0             # times turning toward the icon hid it behind something
        aim_streak = 0         # turns in a row without walking
        for step in range(max_steps):
            await asyncio.sleep(0.08)  # after a turn the picture is already settled; after a step, let it stop
            _, d = await self.see(f"_goto_{kind}")
            icons = d[kind]
            if kind == "ready" and d["harvest_menu"] and pick == "nearest":
                # an active (white) Harvest = the table right in front of us is ready, even when the icon
                # we steered by is off-screen or hidden behind a pillar
                print(f"  [{step}] at a ready table (Harvest active)")
                return True
            if not icons and last_turn:
                # Turning toward it hid it: something (pillar, wall) is between camera and table.
                hidden += 1
                side = "a" if last_turn < 0 else "d"
                await self.look(-last_turn)
                if hidden >= 2:
                    # the diagonal step didn't get us past it (wedged between a pillar and a table):
                    # back off and go around on the OTHER side, a bit further each time
                    other = "d" if (side == "a") == (hidden % 2 == 0) else "a"
                    print(f"  [{step}] still blocked ({hidden}x): back up, go around on the {other} side")
                    await self.call("hold_key", keys="s", seconds=0.8)
                    await self.call("hold_key", keys=other, seconds=0.8 + 0.3 * (hidden // 2))
                    await self.call("hold_key", keys="w", seconds=0.6)
                else:
                    print(f"  [{step}] icon hidden after turning, obstacle: undo turn, walk w+{side}")
                    await self.call("hold_key", keys=f"w+{side}", seconds=0.6)
                last_turn = 0
                continue
            if not icons:
                if scans * SCAN_STEP >= FULL_TURN:  # ~360 degrees searched
                    print("  no target icon anywhere around")
                    return False
                print(f"  [{step}] no {kind} icon in view, turning to search")
                await self.look(SCAN_STEP)
                scans += 1
                continue
            # nearest = biggest icon on screen
            # nearest = biggest icon on screen; "farthest" = smallest (walking test away from current table)
            jumped = False
            if locked:
                # Track the SAME table: after a turn, predict where its icon moved to and take the icon
                # nearest that spot. (Picking "nearest the crosshair" hopped between two ready tables.)
                ref = target_cx - last_turn / self.gain if last_turn else target_cx
                s_, x, y, w, h = min(icons, key=lambda t: abs(t[1] + t[3] // 2 - ref))
                jumped = abs(x + w // 2 - ref) > 300  # nothing near the prediction: probably a different icon
            else:
                s_, x, y, w, h = (max if pick == "nearest" else min)(icons, key=lambda t: t[3])
                locked = True
            cx = x + w // 2
            target_cx = cx
            off = cx - CENTER_X
            # for a ready table, only its active (white) Harvest option counts as arrived,
            # so we don't stop at a growing table's menu on the way
            near_menu = bool(d["harvest_menu"] if kind == "ready" else d["table_menu"])
            if kind == "ready" and d["harvest_menu"] and pick == "nearest":
                # an active (white) Harvest means the table right in front of us is ready: done, even if
                # the icon we were steering by belongs to another ready table
                print(f"  [{step}] at a ready table (Harvest active)")
                return True
            print(f"  [{step}] {kind} icon at x={cx} (off {off:+d}) size {w}px | arrived-menu: {near_menu}")
            if near_menu and abs(off) < 200 and (pick == "nearest" or walked):
                print("  arrived")
                return True
            if last_turn and aim_off is not None and not jumped:
                # learn the turn gain from how far the icon actually moved (it depends on distance and
                # the game's sensitivity); a fixed 1.6 made far icons swing +-322 px forever
                moved = aim_off - off
                if abs(moved) > 20 and (moved > 0) == (last_turn > 0):
                    measured = last_turn / moved
                    self.gain = max(0.4, min(4.0, 0.5 * self.gain + 0.5 * measured))
                elif (off > 0) != (aim_off > 0) and abs(off) > AIM_TOL:
                    self.gain *= 0.6  # overshot past the icon: turn less next time
            if abs(off) > AIM_TOL and aim_streak < 5:
                aim_streak += 1
                last_turn = int(max(-600, min(600, off * self.gain)))
                aim_off = off
                print(f"      turn {last_turn:+d} (gain {self.gain:.2f})")
                await self.look(last_turn)
                continue
            if aim_streak >= 5:
                # 5 turns without a step: flipping between two ready tables (or chasing a jittery icon).
                # Step toward whatever is ahead; getting closer settles which table we're going to.
                print(f"  [{step}] aiming isn't settling: stepping forward anyway")
            aim_streak = 0
            last_turn = 0
            aim_off = None
            if prev and abs(prev[0] - cx) < 6 and abs(prev[1] - w) < 2:
                stuck += 1
            else:
                stuck = 0
            if stuck >= 2:
                side = "a" if step % 2 else "d"
                print(f"  stuck: back up and sidestep {side}")
                await self.call("hold_key", keys="s", seconds=0.4)
                await self.call("hold_key", keys=f"w+{side}", seconds=0.6)
                stuck = 0
                prev = None
                continue
            # blocked check: walking toward a table makes its icon grow; if the icon hasn't grown over the
            # last few steps we're sliding along an obstacle (another table), so go around it
            widths.append(w)
            if len(widths) >= 5 and max(widths[-4:]) <= widths[-5]:
                side = "a" if detours % 2 == 0 else "d"
                if detours >= 2:
                    print(f"  [{step}] still not getting closer: back up, then go around on the {side} side")
                    await self.call("hold_key", keys="s", seconds=0.8)
                else:
                    print(f"  [{step}] not getting closer (icon stays {w}px): sidestep {side} around the obstacle")
                await self.call("hold_key", keys=side, seconds=1.0 + 0.4 * detours)
                detours += 1
                widths.clear()
                prev = None
                continue
            await self.walk(WALK_STEP if w < 60 else 0.25)
            walked = True
            prev = (cx, w)
        print("  gave up: too many steps")
        return False

    async def tour(self, legs=5, steps_per_leg=10) -> bool:
        """Visit every grow table: icons only show near a table, but each table's purple grow lamps show
        from across the room. Look around, head for the farthest lamps in a direction not toured yet,
        walk under them checking for a ready icon each step. Returns True once a ready icon is in view."""
        # the farming camera looks down at the floor; lamps hang from the ceiling, so tilt up while touring
        await self.return_home()
        await self.tilt(-TOUR_TILT)
        try:
            found = await self._tour(legs, steps_per_leg)
        finally:
            await self.tilt(TOUR_TILT)
        if not found:
            await self.return_home()
        return found

    async def _tour(self, legs, steps_per_leg) -> bool:
        visited = []  # yaw (counts) of directions already toured
        full = int(360 * COUNTS_PER_DEG)
        for leg in range(legs):
            best = None  # (lamp width, yaw of that view + offset)
            for turn in range(TOUR_TURNS):
                img, d = await self.see("_tour")
                if d["ready"]:
                    return True
                for x, y, w, h in find_lamps(img):
                    yaw = self.yaw + int((x + w // 2 - CENTER_X) * TOUR_PX_COUNTS)
                    if any(abs(((yaw - v + full // 2) % full) - full // 2) < full * 35 // 360 for v in visited):
                        continue  # that direction was toured already
                    if best is None or w < best[0]:
                        best = (w, yaw)
                await self.look(full // TOUR_TURNS)
                await asyncio.sleep(0.03)
            if best is None:
                print("  tour: every direction toured")
                return False
            target = best[1]
            visited.append(target)
            turn = ((target - self.yaw + full // 2) % full) - full // 2
            print(f"  tour {leg + 1}/{legs}: farthest lamps {best[0]}px wide, turning {turn:+d}")
            await self.turn(turn)
            no_lamps = 0
            for step in range(steps_per_leg):
                img, d = await self.see("_tour_walk")
                if d["ready"]:
                    print("  tour: ready icon came into view")
                    return True
                p_now = self.position_quick(img)
                if p_now is not None and not self.in_room(p_now):
                    print(f"  tour: left the grow room at ({p_now[0]:.0f},{p_now[1]:.0f}), ending this leg")
                    break
                lamps = find_lamps(img)
                no_lamps = 0 if lamps else no_lamps + 1
                if no_lamps >= 2:
                    print("  tour: lost sight of the lamps, ending this leg (don't wander out of the room)")
                    break
                if lamps:  # keep heading for the lamps nearest straight ahead
                    x, y, w, h = min(lamps, key=lambda b: abs(b[0] + b[2] // 2 - CENTER_X))
                    off = x + w // 2 - CENTER_X
                    if abs(off) > 120:
                        await self.look(int(off * TOUR_PX_COUNTS))
                    if w > 220 and y < 40:
                        break  # right under these lamps
                await self.walk(WALK_STEP, stuck_check=True)
            visited.append(self.yaw)
        return False

    async def explore(self, directions=6, steps=4) -> bool:
        """New base, nothing learned and the lamp tour found nothing (e.g. grow lamps of another colour):
        walk a few steps out in `directions` compass directions from here, looking all the way round after
        each, and come back. True as soon as a ready icon is in view."""
        img, d, h, start = await self.locate()
        if h is None:
            print("  explore: can't tell which way we face (no compass/minimap)")
            return await self.scan_around()
        for k in range(directions):
            bearing = (k * 360 / directions + 180) % 360 - 180
            print(f"  explore {k + 1}/{directions}: heading {bearing:+.0f} deg")
            await self.face(bearing)
            for _ in range(steps):
                _, d = await self.see("_explore")
                if d["ready"] or d["harvest_menu"]:
                    return True
                await self.walk(WALK_STEP, stuck_check=True)
            if await self.scan_around():
                return True
            if start is not None:
                await self.walk_to(start, tol=1.2, max_steps=12)
        return False

    async def patrol_qwen(self, max_tables=5, steps_per_table=8) -> bool:
        """Fallback when a 360 scan shows no ready icon: icons only draw within some radius, so walk
        toward tables that show no icon (Qwen finds the tables) until a ready icon appears.
        Returns True as soon as a ready icon is in view (caller then runs goto('ready'))."""
        for t in range(max_tables):
            target = None
            for turn in range(19):  # look around for a table without an icon over it
                img, d = await self.see("_patrol")
                if d["ready"]:
                    return True
                icons = d["ready"] + d["growing"]
                tables = self.timed("qwen.find_tables", inventory.qwen_find_tables, img)

                def has_icon(b):
                    x, y, w, h = b
                    return any(x - 20 <= ix + iw // 2 <= x + w + 20 and iy < y + h for _, ix, iy, iw, _ in icons)

                # skip the table we're standing at (touches the bottom of the screen and is huge)
                cand = [b for b in tables if not has_icon(b) and not (b[1] + b[3] > 780 and b[2] > 500)]
                if cand:
                    target = max(cand, key=lambda b: b[2] * b[3])
                    break
                await self.look(SCAN_STEP)
                await asyncio.sleep(0.03)
            if not target:
                print("  patrol: no unchecked table found")
                return False
            print(f"  patrol {t + 1}/{max_tables}: walking toward table box {target}")
            for step in range(steps_per_table):
                x, y, w, h = target
                off = x + w // 2 - CENTER_X
                if abs(off) > AIM_TOL:
                    await self.look(int(max(-600, min(600, off * COUNTS_PER_PX))))
                else:
                    await self.walk(WALK_STEP)
                await asyncio.sleep(0.1)
                img, d = await self.see("_patrol_walk")
                if d["ready"]:
                    print("  patrol: ready icon came into view")
                    return True
                if d["table_menu"] or (d["growing"] and step >= 2):
                    break  # at this table, or its icon showed (growing): next table
                if step % 3 == 2:  # re-aim on the table every few steps
                    boxes = self.timed("qwen.find_tables", inventory.qwen_find_tables, img)
                    if not boxes:
                        break
                    target = min(boxes, key=lambda b: abs(b[0] + b[2] // 2 - CENTER_X))
            await self.look(SCAN_STEP * 4)  # face away from the table we just checked
        return False

    async def press_harvest(self, now):
        """Press the interact key on a ready table: when that was, (perf_counter, time). 2026-12-24 13:30: the PC was out of
        memory and stood still for 22 s between the look before the key and the key. Counted from that look the harvest was
        over before it had begun, and walking away then would have cut it off."""
        t0 = time.perf_counter()
        await self.press_e()
        return max(t0, time.perf_counter() - 1.0), max(now, time.time() - 1.0)

    async def harvest_started(self, t0: float, window: float = 3.0) -> bool:
        """Right after pressing the interact key on a ready table: did a harvest really start?
        Yes as soon as the game's HARVEST progress bar shows (it did within ~2 s on every real harvest).
        If it never shows, the menu decides: Harvest still white = the key did nothing (wrong interact
        key: a friend's game uses F); greyed or gone = it started and we just missed the bar."""
        d = None
        while time.perf_counter() - t0 < window:
            await asyncio.sleep(0.35)
            img, d = await self.see("_harvesting")
            if harvest_bar(img) >= HARVEST_BAR_MIN:
                return True
        return not (d and d["harvest_menu"])

    async def wait_harvest(self, cap: float, min_wait: float = 5.0, early_exit: bool = False,
                           t0: float | None = None) -> float:
        """Wait for a harvest. Candidate 'done' signal: this table's menu is back with Harvest greyed out.
        early_exit=False (default until verified live): still wait the full cap, but save a frame each
        second and log when the signal first fired, so we can check it never fires mid-harvest.
        t0 = when the key was pressed (harvest_started() may already have used part of the wait)."""
        t0 = time.perf_counter() if t0 is None else t0
        fired = None
        await asyncio.sleep(max(0.0, (min_wait if early_exit else 1.0) - (time.perf_counter() - t0)))
        while time.perf_counter() - t0 < cap:
            _, d = await self.see("_harvesting")
            if fired is None and d["table_menu"] and not d["harvest_menu"]:
                fired = time.perf_counter() - t0
                if early_exit and fired >= min_wait:
                    # Harvest greys out ~1-2 s before the "+N Harvest Bag" reward lands (seen live):
                    # stay put a moment so walking away can't cut the harvest short
                    await asyncio.sleep(HARVEST_GRACE)
                    break
            await asyncio.sleep(0.7)
        took = time.perf_counter() - t0
        self._t("harvest_wait", t0)
        print(f"  harvest wait {took:.1f}s; done-signal first at {fired if fired is None else round(fired, 1)}s")
        return took

    # ------------------------------------------------------------------ bag & safe
    async def press_e(self):
        """E, but never while the safe is open (E there is TAKE ALL: empties the safe into the bag)."""
        img, _ = await self.see("_pre_e")
        if inventory.safe_open(img):
            raise RuntimeError("refusing to press E: safe screen is open (E = Take All)")
        await self.call("press_key", keys="interact", mode="foreground")

    async def check_bag(self) -> dict | None:
        """Open the bag with the inventory key, read it, close it with Esc. Returns bag_summary or None."""
        await self.call("press_key", keys="inventory", mode="foreground")
        await asyncio.sleep(0.6)
        img, _ = await self.see("_bag")
        if not inventory.bag_open(img):  # slow to open sometimes: one more look before giving up
            await asyncio.sleep(0.6)
            img, _ = await self.see("_bag")
        for _ in range(10):  # one of the game's notices slides over the top row, where the weed is: it's gone in 5 s
            if not (inventory.bag_open(img) and inventory.banner(img)):
                break
            await asyncio.sleep(0.6)
            img, _ = await self.see("_bag")
        summary = inventory.bag_summary(img) if inventory.bag_open(img) else None
        if inventory.bag_open(img):
            await self.call("press_key", keys="esc", mode="foreground")
            await asyncio.sleep(0.4)
            self.bag_fails = 0
        else:
            # without reading the bag the bot never knows when to empty it, and a full bag can't harvest
            self.bag_fails += 1
            if self.bag_fails >= 3:
                key = KEYMAP["inventory"].upper()
                raise SystemExit(f"Pressing {key} doesn't open your bag in the game, so the bot can't tell when "
                                 "to empty it. In the app, open Settings > Keybinds and set Inventory to the key "
                                 "that opens your bag.")
        return summary

    async def deposit(self) -> int:
        """Safe screen must be open. Moves ONLY weed from the bag into the safe, one stack at a time, checking
        the bag after every click, then Esc. When a safe has no free slot, the game's ctrl+click swaps: it
        pushes one of the safe's own items into the bag to make room (seen 2026-12-16 at a full safe: a 2x2 safe
        box came out). So anything other than weed turning up in the bag gets undone (our stack back out,
        their item back in) and the safe counts as full; so does a stack that just won't go in. Returns the
        number of stacks moved; self.safe_full says whether weed was left over."""
        moved, full, stop = 0, False, False
        img = await self.settled_safe()
        if img is None:
            print("  safe screen not open")
            return 0
        img = await self._show_room(img)
        swaps, drag = 0, False
        for _ in range(6):  # passes: a stack the first read missed still goes in (2026-12-16 03:10)
            weed = inventory.bag_summary(img)["weed"] if inventory.safe_open(img) else []
            if not weed:
                break
            print(f"  depositing {len(weed)} weed stacks (ctrl+click, checking each)")
            for x, y in weed:
                if moved and not inventory.safe_empty_slot(img):  # that was the last slot in view
                    img = await self._show_room(img)
                    if not inventory.safe_open(img):  # never click with the safe closed: that fires the gun
                        break
                r, img = await self._deposit_one(img, x, y, drag)
                if r == "swapped":  # nothing went in: our stack changed places with one of the safe's own
                    swaps += 1
                    img = await self._show_room(img, further=swaps == 1)
                    if not inventory.safe_open(img):
                        break
                    if not inventory.safe_empty_slot(img):
                        print("  the game only swaps the stacks, and there's no empty slot further down: this safe is full")
                        full = True
                        break
                    if swaps < 4:
                        drag = swaps > 1  # further down didn't help: put each stack into an empty slot by hand
                        break  # the stacks are in other slots of the bag now: read it again
                    print("  the stacks don't go in, although there's an empty slot")
                    stop = True
                    break
                if r == "ok":
                    swaps = 0
                else:
                    full = True
                    break
                moved += 1
            if full or stop:
                break
        room = inventory.safe_open(img) and inventory.safe_empty_slot(img) is not None
        try:  # the mouse off the items, into the bottom-left corner: the info box an item brings up covers bag slots
            for _ in range(2):  # (they then read as free). The game reads the real mouse, so a raw movement
                await self.call("look", dx=-1500, dy=1500, duration=0.05)
            await asyncio.sleep(0.25)
        except RuntimeError:
            pass
        img = await self._see_safe()
        img, _ = await self.see("_safe_done")
        bag = inventory.bag_summary(img) if inventory.safe_open(img) else None
        self.safe_shot = self.shot if bag else None
        left = bag["weed"] if bag else []
        print(f"  weed stacks still in bag: {len(left)}")
        self.safe_full = full or bool(left) and not room  # with an empty slot in view it isn't full, whatever went wrong
        if self.safe_full:
            print("  no room left in this safe for the rest of the weed")
        self.bag_after = bag
        if bag is None and not inventory.safe_open(await self._see_safe()):
            print("  the safe closed on the way")
            return moved  # Esc would open the game's menu
        await self.call("press_key", keys="esc", mode="foreground")
        await asyncio.sleep(0.5)
        return moved

    async def _show_room(self, img, further=False):
        """Bring an empty slot of the open safe into view and put the game's mouse on it. Latest screenshot.
        The game's ctrl+click only looks for room in the part that shows: with that full, it swaps our stack for one of the
        safe's own, whatever room there is below (2026-12-21: called full at 4.0M with 9 free rows). And it does the same
        when the last slot of the safe the mouse was on holds something, even with empty slots right there: the mouse is in
        the middle of the screen when the safe opens, on row 5, column 5 (2026-12-22: called full with 34 stacks in it).
        further: go on until that middle slot is empty too."""
        if not inventory.safe_open(img):
            return img
        stacks = len(inventory.bag_summary(img)["weed"])
        if not stacks:
            return img
        mid = inventory.safe_cell(4, 4)
        x, y = inventory.safe_cell(4, 2)
        stuck = scrolled = 0
        for _ in range(16):  # ten notches are 5 of the 9 rows in view, a large nightstand has 27
            free = inventory.safe_empty_slots(img)
            if free and (mid in free if further else len(free) >= stacks or free[0][1] < inventory.safe_cell(5, 0)[1]):
                break
            scrolled, before, bar = 1, img, inventory.scroll_bar(img)
            await self.call("scroll", x=round(x * self.fx), y=round(y * self.fx), down=10, mode="foreground")
            await asyncio.sleep(0.4)
            img = await self._see_safe()
            now = inventory.scroll_bar(img)
            if abs(now[0] - bar[0]) > 0.01 if bar and now else len(inventory.safe_changed_cells(before, img)) > 5:
                continue
            stuck += 1
            if now and now[1] > 0.97 or free and not further or stuck > 2:
                break  # that's its end, or there's nothing to scroll
            # after a click in the bag the game scrolls the bag, wherever the mouse is now (14:56: 8 times in a row)
            if stuck == 1:
                await self.click_at(*(free[0] if free else (x, y)), mode="foreground")
                await asyncio.sleep(0.25)
            elif not await self._reopen_safe():  # opened afresh, the mouse is on the safe
                return await self._see_safe()
            else:
                img = await self._see_safe()
        free = inventory.safe_empty_slots(img)
        if further and not free:  # went past it: the room is higher up
            for _ in range(8):
                await self.call("scroll", x=round(x * self.fx), y=round(y * self.fx), down=-10, mode="foreground")
            await asyncio.sleep(0.4)
            return await self._show_room(await self._see_safe())
        if free and (scrolled or mid not in free):
            await self.click_at(*free[0], mode="foreground")
            await asyncio.sleep(0.25)
            img = await self._see_safe()
        return img

    async def _reopen_safe(self) -> bool:
        """Close the safe and open it again, standing in front of it. Interact is only pressed once it's seen closed: with the
        safe open, that key takes everything out."""
        print("  the safe doesn't scroll: closing it and opening it again")
        await self.call("press_key", keys="esc", mode="foreground")
        for _ in range(8):
            await asyncio.sleep(0.4)
            if not inventory.safe_open(await self._see_safe()):
                break
        else:
            return True  # still open
        return await self.open_safe_here() and await self.settled_safe() is not None

    shot = safe_shot = None  # file of the last picture; of the last one with the storage open after a deposit

    def note_storage(self, place):
        """For the app: this picture shows how much is in that storage."""
        if self.safe_shot:
            learned.add_stored(place, "/".join(self.safe_shot.replace("\\", "/").split("/")[-2:]))
            self.safe_shot = None

    async def _see_safe(self):
        """A screenshot of the safe screen without one of the game's notices sliding over its top row."""
        for _ in range(20):
            img, _ = await self.see("_safe")
            if not inventory.banner(img):
                break
            await asyncio.sleep(0.5)
        return img

    async def settled_safe(self):
        """Screenshot of the open safe once its screen has finished drawing (None if it isn't open). The
        screen fades in: a read during the fade saw 4 of 5 weed stacks and 6 items that weren't there,
        so read until two looks in a row agree."""
        prev = None
        for _ in range(6):
            img = await self._see_safe()
            if not inventory.safe_open(img):
                await asyncio.sleep(0.3)
                continue
            now = inventory.bag_summary(img)
            if prev is not None and now == prev:
                return img
            prev = now
            await asyncio.sleep(0.3)
        img, _ = await self.see("_safe")
        return img if inventory.safe_open(img) else None

    async def _deposit_one(self, before, x, y, drag=False):
        """One weed stack from bag slot (x, y) into the open safe. ("ok" | "swapped" | "full", latest screenshot).
        swapped: the slot is empty, but the bag holds as many stacks as before. drag: no ctrl+click, straight into an
        empty slot with the mouse."""
        others0 = inventory.other_items(before)
        img = before
        for attempt in range(0 if drag else 2):
            await self.click_at(x, y, mode="foreground", modifiers="transfer")
            await asyncio.sleep(0.4)
            img = await self._see_safe()
            if not inventory.safe_open(img):
                return "full", img
            if inventory.cannot_perform(img):  # the game itself says it didn't fit
                print("  the game says \"Cannot perform action\": this safe is full")
                return "full", img
            came_out = {k: v for k, v in inventory.other_items(img).items() if k not in others0}
            if came_out:  # a real item stays put; a tooltip or a passing glitch doesn't: look again
                await asyncio.sleep(0.5)
                img = await self._see_safe()
                came_out = {k: v for k, v in inventory.other_items(img).items() if k not in others0}
            if came_out:
                print(f"  the safe is full: the game pushed one of its items into the bag ({len(came_out)} slots) "
                      "to make room. Putting it back")
                img = await self._undo_swap(before, img, came_out, others0)
                return "full", img
            if not inventory.weed_at(img, x, y):
                return ("ok" if inventory.stack_left(before, img) else "swapped"), img
            before = img  # the click didn't take: once more, then see whether there's room at all
        target = inventory.safe_empty_slot(img)
        if target is None:
            print("  the stack didn't go in and the safe has no empty slot in view")
            return "full", img
        print(f"  ctrl+click doesn't work: dragging the stack to safe slot {target}")
        await self.drag_to(x, y, target[0], target[1], mode="foreground")
        await asyncio.sleep(0.4)
        img = await self._see_safe()
        return ("ok" if not inventory.weed_at(img, x, y) else "swapped"), img

    async def _undo_swap(self, before, after, came_out, others0):
        """Undo a swap: take our weed back out of the safe (it sits where their item was), then put their
        item back into the space that frees. Returns the latest screenshot."""
        ours = [p for p in inventory.safe_changed_cells(before, after) if inventory.weed_at(after, *p)]
        img = after
        if ours:
            await self.click_at(ours[0][0], ours[0][1], mode="foreground", modifiers="transfer")
            await asyncio.sleep(0.4)
            img, _ = await self.see("_safe")
        for _ in range(2):
            now = {k: v for k, v in inventory.other_items(img).items() if k not in others0}
            if not now:
                print("  put the safe's item back")
                return img
            x, y = now[min(now)]  # top-left cell of the item
            await self.click_at(x, y, mode="foreground", modifiers="transfer")
            await asyncio.sleep(0.4)
            img, _ = await self.see("_safe")
        now = {k: v for k, v in inventory.other_items(img).items() if k not in others0}
        if now:
            r, c = min(now)
            print(f"  WARNING: couldn't put the safe's item back: it's in your bag (row {r + 1}, column {c + 1})")
        else:
            print("  put the safe's item back")
        return img

    async def face_heading(self, target_deg: float, tries: int = 8) -> bool:
        """Turn until the HUD compass says we face target_deg (degrees east of north), closed loop."""
        for _ in range(tries):
            img, _ = await self.see("_compass")
            h = compass_heading(img)
            if h is None:  # N is more than ~95 degrees away: quarter turn toward it and look again
                await self.turn(int(-90 * COUNTS_PER_DEG) if target_deg <= 0 else int(90 * COUNTS_PER_DEG))
                continue
            err = target_deg - h
            if abs(err) < 8:
                return True
            await self.turn(int(err * COUNTS_PER_DEG))
        return False

    # ------------------------------------------------------------------ minimap navigation
    def position_quick(self, img):
        """Minimap position from one frame without turning (None if the heading is unknown)."""
        h = self.heading_now(img)
        self.last_heading = h
        return None if h is None else minimap.position(img, h)

    def heading_now(self, img):
        """Camera heading (deg east of north): compass if N is visible, else the minimap outline angle
        (180-deg ambiguous) resolved with the heading tracked from our own turns."""
        h = compass_heading(img)
        est = None if self.h_ref is None else self.h_ref + (self.yaw - self.yaw_ref) / COUNTS_PER_DEG
        o = minimap.outline(img)
        if h is not None:
            if o is not None:
                learned.add_angle_sample(o[2], h, o[3], o[4])  # learns this base's minimap rotation
        else:
            if o is None or est is None:
                return None
            h = minimap.heading_from_outline(o[2], est)
            if h is None:
                return None
            # The outline only gives the heading up to 180 deg, and `est` drifts over many turns. The two
            # choices put us at mirrored spots on the map: pick the one nearer the grow room (we're
            # almost always in it or next to it), so a drifted estimate can't send us the wrong way.
            home = self.trip_ref if self.trip_ref is not None else learned.home()
            if home is not None:
                import math
                def far(hh):
                    q = minimap.position(img, hh)
                    return 1e9 if q is None else math.hypot(q[0] - home[0], q[1] - home[1])
                h2 = (h + 180) % 360
                h2 = h2 - 360 if h2 > 180 else h2
                if far(h2) < far(h):
                    h = h2
        self.h_ref, self.yaw_ref = h, self.yaw
        return h

    outside = False     # on the way to the house: no plants in view, positions are where the player really stands
    exactly = False     # positions are where the player really stands (walking up to a table)

    async def locate(self, tag="_nav"):
        """(img, icons, heading, (east, north)) from one screenshot. On the way to the house the position is where the
        player really stands (doors and nightstands need that), everywhere else it's the raw reading."""
        img, d, h, p = await self.read_position(tag)
        return img, d, h, (learned.body(p, h) if (self.outside or self.exactly) and p is not None else p)

    async def read_position(self, tag="_nav"):
        """One screenshot and the minimap reading in it; turns 90 deg at a time until the heading is known."""
        for _ in range(4):
            img, d = await self.see(tag, plants=False)
            h = self.heading_now(img)
            if h is not None:
                p = minimap.position(img, h)
                if self.trip_ref is not None and p is not None:
                    self.trip_ref = p  # away from the grow room: our own last spot is the better reference
                return img, d, h, p
            await self.turn(int(90 * COUNTS_PER_DEG))
        return img, d, None, None

    async def face(self, bearing, tol=10):
        for _ in range(5):
            img, d, h, p = await self.locate()
            if h is None:
                return img, d, h, p
            err = ((bearing - h) + 180) % 360 - 180
            if abs(err) < tol:
                return img, d, h, p
            await self.turn(int(err * COUNTS_PER_DEG))
        return img, d, h, p

    async def nudge(self, to, p, h, more=None):
        """A short step from p toward `to` without turning (looking along h): sideways, forward or back.
        more: at a grow table. There a tap under 0.15 s did nothing at all and one of 0.25 s moved 1.2 px (190 taps on
        2026-12-21), so it's held for longer, and for `more` s on top when the one before didn't move us."""
        import math
        a = math.radians(h)
        e, n = to[0] - p[0], to[1] - p[1]
        right, ahead = e * math.cos(a) - n * math.sin(a), e * math.sin(a) + n * math.cos(a)
        key, dist = (("d" if right > 0 else "a"), abs(right)) if abs(right) > abs(ahead) else (("w" if ahead > 0 else "s"), abs(ahead))
        # a tap moves about half a pixel however short it is, then 3 px a second (nights of 2026-12-18 and 19)
        secs = min(0.4, max(0.04, (dist - 0.45) / 3)) if more is None else min(0.35, 0.15 + dist * 0.085 + more)
        await self.call("hold_key", keys=key, seconds=round(secs, 3))
        await asyncio.sleep(0.15)

    async def prompt_at(self, heads, stand, at, tag, looks=8, out=(0, 0)):
        """Stand at `stand`, aim at `at` and read its prompt: (header, button), or None. Places are known to about a
        quarter of a pixel, so this doesn't search around: it corrects where it stands, and looks straight at it.
        (Looking to the side would find the neighbour in a row of nightstands: from the outside in, see basemap.)"""
        import math
        for k in range(looks):
            _, _, h, p = await self.locate()
            if p is None or h is None:
                return None
            if math.dist(p, stand) > 1.6:
                await self.walk_to(stand, tol=0.6, max_steps=8, fine=True)
                _, _, h, p = await self.locate()
                if p is None:
                    return None
            for _ in range(4):  # in a row, a prompt only counts from in front of the right one
                if "door" in heads or p is None or h is None or math.dist(p, stand) <= 0.6:
                    break
                await self.nudge(stand, p, h)
                _, _, h, p = await self.locate()
            if p is None or h is None:
                return None
            side = 1 - min(k, 4) / 2  # from the outer side of the place to its inner side
            way = math.degrees(math.atan2(at[0] + side * out[0] - p[0], at[1] + side * out[1] - p[1]))
            img, _, h, p = await self.face(way + ((0, 0, 0, 14, -14)[k % 5] if "door" in heads else 0), tol=6)
            for _ in range(2):  # the prompt can take a frame to show once we stop turning
                head, btn = prompt.read(img)
                if head in heads and btn:
                    self.prompt_pose = (p, h)
                    return head, btn
                await asyncio.sleep(self.PROMPT_SETTLE)
                img, _ = await self.see(tag)
            if p is None or h is None:
                return None
            if math.dist(p, stand) > 0.35:
                await self.nudge(stand, p, h)
            elif k % 2 and math.dist(stand, at) > 0.75:  # stands right and sees nothing: a little closer, and stay there
                far = math.dist(stand, at)
                stand = (stand[0] + (at[0] - stand[0]) * 0.3 / far, stand[1] + (at[1] - stand[1]) * 0.3 / far)
                await self.nudge(at, p, h)
        return None

    cap = hands = None

    def strides(self) -> bool:
        """Can the bot steer while it walks? Needs its own screenshots and the game's window; else it steps and stops."""
        return STRIDE and self.cap is not None and self.hands is not None

    async def let_go(self, hold):
        """W up now, and wait until WindowPilot is done with its hold (nothing else gets through before that)."""
        while not hold.done():
            self.hands.let_go(KEYMAP["w"])
            self.hands.let_go(KEYMAP["run"])
            await asyncio.sleep(0.03)
        await hold

    async def stride(self, ways, me, h, to_safe=False):
        """Walk along `ways` (map points, where the player really stands) in one go: W stays down the whole way, and the
        bot looks and steers while walking, like a player does. From `me`, looking along h. Returns how it ended ("there",
        "blocked", or "look": stop and see where we are) and the points still ahead.

        Two things keep it from swerving (first real run, 2026-12-22: it spun round at every corner). A turn only shows up
        a picture or two later, so turns no picture has shown yet are remembered instead of made again. And it heads for
        a spot on the way a little further on, not for the next corner, which can be anywhere once it's near.

        Straight stretches are run: the run key is down as well, and let go of a little before the next corner or the end."""
        import math
        path = [tuple(me)] + [tuple(q) for q in ways]
        at = [0.0]   # how far along the way each point is
        for a, b in zip(path, path[1:]):
            at.append(at[-1] + math.dist(a, b))
        far, done, start = at[-1], 0.0, me
        ahead = 1.6 if self.outside else 1.2
        model = learned.walk_model()
        pace = v = self.pace or (model[0] if model else WALK_SPEED)

        def wrap(x):
            return (x + 180) % 360 - 180

        def spot(s):
            """The point s px along the way; past its end straight on."""
            k = next((k for k in range(1, len(at) - 1) if s < at[k]), len(at) - 1)
            while k > 1 and at[k] - at[k - 1] < 0.05:
                k -= 1
            n = (at[k] - at[k - 1]) or 1e-6
            f = (s - at[k - 1]) / n
            return path[k - 1][0] + f * (path[k][0] - path[k - 1][0]), path[k - 1][1] + f * (path[k][1] - path[k - 1][1])

        def come(q, most):
            """How far along the way q is: the nearest spot from where we were up to `most` px further."""
            n = max(1, int(most / 0.05))
            return min((done + most * k / n for k in range(n + 1)), key=lambda s: math.dist(q, spot(min(s, far))))

        def off(q, facing):
            x, y = spot(done + ahead)
            return wrap(math.degrees(math.atan2(x - q[0], y - q[1])) - facing)

        def bend(s):
            """How sharp the way turns s px along it, in degrees."""
            (ax, ay), (bx, by), (cx, cy) = spot(s - 1), spot(s), spot(s + 1)
            return abs(wrap(math.degrees(math.atan2(cx - bx, cy - by) - math.atan2(bx - ax, by - ay))))
        slow = [s for s in at[1:-1] if s > 0.05 and bend(s) > 35] + [far]

        def run_to(s):
            """Up to how far along the way to run from s, or None: it's too short, or there's a corner."""
            end = next((c for c in slow if c > s), far) - RUN_OUT
            return end if RUN and end - s >= RUN_MIN else None

        def hold_for(px):
            quick = max(0.0, fast - (far - px)) if fast else 0.0
            return round(max(0.12, min(MAX_STRIDE, quick / RUN_SPEED + (px - quick - self.coast) / (pace if ran else v) + 0.15)), 2)
        looks = []
        shown, sent = h, []   # heading in the last picture; turns sent since that no picture has shown yet: (time, degrees)
        e = off(me, h)
        if abs(e) > 3:
            await self.turn(int(e * COUNTS_PER_DEG))
            sent.append((time.time(), e))
        if far < 1.0:  # over before the first picture is in
            await self.walk(max(0.17, 0.15 + far * 0.085))
            return "look", ways

        async def hold_on(first, secs):
            """Hold on for longer once the hold before is over, unless we're there by then."""
            await first
            if not over:
                await self.call("hold_key", keys="run+w" if fast and fast - done > 0.5 else "w", seconds=secs)
        over = False
        fast = run_to(0.0)
        ran, since = fast is not None, 0.0   # since: when it last went from running to walking or back
        if ran:
            v = RUN_SPEED
        secs = hold_for(far)
        t0 = time.time()
        until = t0 + secs
        hold = asyncio.create_task(self.call("hold_key", keys="run+w" if ran else "w", seconds=secs))
        seen, how = [(t0, me)], "look"
        try:
            await asyncio.sleep(0)
            while not hold.done():
                if hotkey.paused.is_set():
                    break
                t = time.time()
                got = await self.glance()
                if got is None or math.dist(got[2], seen[-1][1]) > 1.0 + (8.5 if ran else 7) * (t - seen[-1][0]):
                    if time.time() - max(seen[-1][0], t0 + 0.2) > 0.6:
                        break  # no reading, or places we can't have got to: never walk on blind
                    continue
                img, h, me = got
                # which of the turns does this picture show? The first ones, as many as fit its heading best
                fits, n, turned = abs(wrap(h - shown)), 0, 0.0
                for k, (_, deg) in enumerate(sent, 1):
                    turned += deg
                    if abs(wrap(h - shown - turned)) < fits - 1:
                        fits, n = abs(wrap(h - shown - turned)), k
                sent = [x for x in sent[n:] if t - x[0] < 0.4]
                shown, more = h, sum(deg for _, deg in sent)
                self.yaw_ref = self.yaw - round(more * COUNTS_PER_DEG)  # the picture's heading is from before those
                old = next((x for x in reversed(seen) if t - x[0] >= 0.45), None)
                seen.append((t, me))
                if old and t - t0 > 0.7:
                    moved = math.dist(old[1], me)
                    if moved < 0.2:
                        how = "blocked"
                        break
                    if done < at[1] and old[0] > max(since, t0) + 0.2 * ran:
                        v = 0.6 * v + 0.4 * max(1.5, min(7.0, moved / (t - old[0])))
                lag = min(0.4, time.time() - t)   # the picture is this old: where we are by now
                a = math.radians(h)
                now = (me[0] + v * lag * math.sin(a), me[1] + v * lag * math.cos(a))
                done = min(far, come(now, 0.8 + 1.5 * v * (t - seen[-2][0])))
                px = far - done
                looks.append((round(t - t0, 2), round(h), round(more), *(round(c, 2) for c in (*me, done))))
                if (to_safe and px < 2 and inventory.safe_prompt(img)) or px <= self.coast:
                    how = "there" if math.dist(now, path[-1]) < 1.0 else "look"
                    self.stopped = (now, h, len(path) == 2 and not ran and (time.time() - t0, start))
                    break
                if fast and done + 0.12 * v >= fast:  # by the next look it'd be too late
                    self.hands.let_go(KEYMAP["run"])
                    fast, v, since = None, pace, time.time()
                e = max(-75.0, min(75.0, off(now, h + more)))
                if abs(e) > 4:
                    counts = int(e * COUNTS_PER_DEG)
                    if self.hands.turn(round(counts * self.sens)):
                        self.yaw += counts
                        sent.append((time.time(), e))
                if until - time.time() < 0.25 and px > self.coast + 0.6:  # not there when the time is up: straight on
                    if not fast:
                        fast = run_to(done)
                        if fast:
                            ran, v, since = True, RUN_SPEED, time.time()
                    first, secs = hold, hold_for(px)
                    until = max(until, time.time()) + secs
                    hold = asyncio.create_task(hold_on(first, secs))
        finally:
            over = True
            await self.let_go(hold)
            self.walk_stuck, self._thumb = 0, None
            on = [x for x in looks if x[0] > 0.4]   # at full speed by then
            if not ran and how != "blocked" and on and on[-1][0] - on[0][0] >= 0.4:
                p = max(1.5, min(7.0, (on[-1][-1] - on[0][-1]) / (on[-1][0] - on[0][0])))
                self.pace = 0.7 * (self.pace or p) + 0.3 * p
            self.note_walk(t0, path, how, looks, ran)
        k = next((k for k in range(1, len(at) - 1) if at[k] > done + 0.3), len(at) - 1)
        return how, path[k:]

    log_dir = None

    def note_walk(self, t0, path, how, looks, ran=False):
        """One line per walk in the run's folder (walks.jsonl), to see afterwards how straight it went."""
        if self.log_dir:
            try:
                with open(os.path.join(self.log_dir, "walks.jsonl"), "a") as f:
                    f.write(json.dumps({"t": round(t0, 1), "way": [[round(c, 2) for c in p] for p in path], "how": how, "ran": ran, "looks": looks}) + "\n")
            except OSError:
                pass

    pace = None       # px a second along the way, walking: from this session's own walks. The learned steps say 3.4 where
                      # it's 4.1 (2026-12-23), and W was held that much too long: half a second of waiting at the end of a walk
    coast = 0.4       # px the player still moves after W is let go; corrected after every walk
    stopped = None    # (where, heading) W was let go of at the end of the last walk

    async def glance(self):
        """A look while walking: (picture, heading, where the player really stands), or None. Never stops or turns."""
        img, _ = await self.see("_nav", plants=False, walking=True)
        h, p = self.last_heading, self.last_pos
        if h is None or p is None or self.pos_frame != self.n:
            return None
        if self.trip_ref is not None:
            self.trip_ref = p
        return img, h, learned.body(p, h)

    async def walk_to(self, target, tol=1.2, max_steps=30, to_safe=False, fine=False, line=None, via=()) -> bool:
        """Walk to a minimap point (east, north), round the points in `via`; sidestep when the position stops changing.
        In one go where the bot can steer while walking (stride), else a step at a time, looking after each.
        line (a, b): through a doorway along this line. Then it aims tighter, and after touching the frame it
        steps back and sideways onto the line: the usual wide detour would leave the doorway."""
        import math
        hist = []
        side = 0
        spot = None       # the trouble spot being stepped round: (spot, facing, key, where)
        last_walk = None  # (seconds held, position before): learns the walking speed
        go, via, stuck, again = self.strides() and not fine and not line, list(via), False, False
        for step in range(max_steps):
            img, d, h, p = await self.locate()
            if p is None:
                print("  nav: can't read the minimap")
                return False
            me = p if self.outside or self.exactly else learned.body(p, h)
            if self.stopped:
                (x, y), a = self.stopped[0], math.radians(self.stopped[1])
                on = (me[0] - x) * math.sin(a) + (me[1] - y) * math.cos(a)  # how far it went on after letting go
                self.coast = max(0.0, min(1.2, 0.7 * self.coast + 0.3 * on))
                if self.stopped[2]:
                    learned.add_walk_sample(self.stopped[2][0], math.dist(self.stopped[2][1], me))
                self.stopped = None
            if spot and (math.dist(p, spot[3]) > 1.5 or math.dist(p, target) <= tol):
                spots.side_worked(*spot[:3], True)
                spot = None
            if last_walk:
                learned.add_walk_sample(last_walk[0], math.hypot(p[0] - last_walk[1][0], p[1] - last_walk[1][1]))
                last_walk = None
            de, dn = target[0] - p[0], target[1] - p[1]
            dist = math.hypot(de, dn)
            if dist <= tol and not via:
                return True
            if to_safe and inventory.safe_prompt(img):
                return True  # only counts as arrived on a trip TO the safe
            hist.append(p)
            if line and len(hist) >= 3 and math.hypot(hist[-1][0] - hist[-3][0], hist[-1][1] - hist[-3][1]) < 0.5:
                (ax, ay), (bx, by) = line
                right = ((p[0] - ax) * (by - ay) - (p[1] - ay) * (bx - ax)) / (math.hypot(bx - ax, by - ay) or 1)
                if abs(right) < 0.15:  # on the line and still stuck: try either side in turn
                    right = 0.3 if side % 2 else -0.3
                print(f"  door: touched the frame, {abs(right):.1f} px {'right' if right > 0 else 'left'} of the middle: lining up again")
                await self.face(math.degrees(math.atan2(bx - ax, by - ay)))
                await self.call("hold_key", keys="s", seconds=0.3)
                await self.call("hold_key", keys="a" if right > 0 else "d", seconds=max(0.1, min(0.5, abs(right) * 0.3)))
                side += 1
                hist.clear()
                if side >= 8:
                    return False
                continue
            if stuck or len(hist) >= 4 and math.hypot(hist[-1][0] - hist[-4][0], hist[-1][1] - hist[-4][1]) < 0.6:
                stuck = False
                if await self.was_moved(p):
                    return False
                # go around: back off, sidestep clearly to one side, then push forward past the obstacle;
                # same side twice (bigger each time) before trying the other side
                k = "a" if (side // 2) % 2 == 0 else "d"
                if self.learns():  # in the grow room: first the side that worked at this spot before
                    if spot:
                        spots.side_worked(*spot[:3], False)
                    at, way = learned.in_building(p if self.exactly else learned.body(p, h), math.degrees(math.atan2(de, dn)))
                    t = spots.stuck(at, way, time.time())
                    self.hit = self.hit or t
                    if spots.side(t, way, "a") == "d":
                        k = "d" if k == "a" else "a"
                    spot = (t, way, k, p)
                print(f"  nav: blocked at ({p[0]:.0f},{p[1]:.0f}), going around on the {k} side")
                await self.call("hold_key", keys="s", seconds=0.5)
                await self.call("hold_key", keys=k, seconds=1.0 + 0.5 * (side % 2) + 0.3 * (side // 2))
                await self.call("hold_key", keys="w", seconds=0.8)
                side += 1
                hist.clear()
                if side >= 6:
                    return False
                again = self.learns()
                continue
            if again:  # stepped aside in the grow room: from here the straight way may lead through a table
                again, via = False, [tuple(q) for q in learned.room_path(me, target, spots.costly(time.time()))[:-1]]
            if go:
                end = target
                if not (self.outside or self.exactly):  # `target` is a reading, which stays behind the player
                    x, y = via[-1] if via else me
                    n, ahead = math.dist((x, y), target) or 1.0, max(0.0, basemap.BEHIND - 0.5 * tol)
                    end = (target[0] + ahead * (target[0] - x) / n, target[1] + ahead * (target[1] - y) / n)
                how, ways = await self.stride([*via, end], me, h, to_safe)
                via, stuck = ways[:-1], how == "blocked"
                continue
            bearing = math.degrees(math.atan2(de, dn))
            err = ((bearing - h) + 180) % 360 - 180
            if abs(err) > (5 if line else 12):
                await self.turn(int(err * COUNTS_PER_DEG))
            # long learned holds only out in the open: the grow room and doorways get short careful steps
            # (first live trip: 1 s holds in the front doorway walked into the frame 9 times)
            secs = self.walk_secs(dist, tol) if not fine and not self.in_room(p) else (WALK_STEP if dist > 3 else 0.25)
            await self.walk(secs)
            last_walk = (secs, p)
        return False

    async def walk_in_room(self, target, tol=1.2, **kw) -> bool:
        """walk_to inside the grow room: round the table rows and the stair wall instead of into them."""
        import math
        _, _, h, p = await self.locate()
        learns = p is not None and self.learns() and bool(learned.in_grow_room(p))
        go = self.strides() and p is not None and not kw.get("fine") and not kw.get("line")
        here = learned.body(p, h) if go and not (self.outside or self.exactly) else p
        way = learned.room_path(here, target, spots.costly(time.time()) if learns else ())
        self.hit, t0, farm = None, time.time(), learned.farm()
        if go:
            kw["via"] = way[:-1]
        else:
            for q in way[:-1]:
                await self.walk_to(q, tol=1.0, max_steps=12)
                if learned.farm() != farm:  # the player ran to the other farm: `target` is in this one
                    return False
        ok = await self.walk_to(target, tol=tol, **kw)
        if learned.farm() != farm:
            return False
        if learns:
            pts = [p if self.exactly else learned.body(p, h), *way]
            far = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
            d = learned.base_dir()
            spots.walked([learned.to_building(q, d) for q in pts], self.hit, time.time() - t0 - far / spots.PACE)
        return ok

    hit = None  # the first trouble spot of this walk

    def learns(self) -> bool:
        """Learning best spots and trouble spots: in the grow room only, never on the way to the house and its doors."""
        return spots.ON and not self.outside and self.trip_ref is None and learned.base_dir() is not None

    def learned_from(self, *a, **kw):
        said = spots.result(*a, **kw) if self.learns() else None
        if said:
            print(f"  learned: {said}")

    async def follow_path(self, pts, tol=1.2, max_steps=60) -> bool:
        """Walk along a recorded polyline without stopping at its points (the yard route has one every 2 px:
        stopping at each made the yard walk take 50 s). Aims at the path LOOKAHEAD px ahead, holds W for the
        learned time to cover what's left (at most MAX_HOLD), looks again. Blocked: same detours as walk_to."""
        import math
        if not pts:
            return True
        pts = [tuple(q) for q in pts]
        if self.strides():
            _, _, _, p = await self.locate()
            i = 0
            while p is not None and i < len(pts) - 1 and (math.dist(p, pts[i]) < 1.0 or math.dist(p, pts[i + 1]) < math.dist(p, pts[i])):
                i += 1  # already past that one
            return await self.walk_to(pts[-1], tol=tol, max_steps=max_steps, via=pts[i:-1])
        i, hist, side, last_walk = 0, [], 0, None
        for step in range(max_steps):
            img, d, h, p = await self.locate()
            if p is None:
                print("  nav: can't read the minimap")
                return False
            if last_walk:
                learned.add_walk_sample(last_walk[0], math.hypot(p[0] - last_walk[1][0], p[1] - last_walk[1][1]))
                last_walk = None
            # skip points we're already close to (or past: the next one is nearer)
            while i < len(pts) - 1 and (math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]) < LOOKAHEAD or
                                        math.hypot(p[0] - pts[i + 1][0], p[1] - pts[i + 1][1]) <
                                        math.hypot(p[0] - pts[i][0], p[1] - pts[i][1])):
                i += 1
            tx, ty = pts[i]
            to_t = math.hypot(tx - p[0], ty - p[1])
            if i == len(pts) - 1 and to_t <= tol:
                return True
            left = to_t + sum(math.hypot(pts[j + 1][0] - pts[j][0], pts[j + 1][1] - pts[j][1]) for j in range(i, len(pts) - 1))
            hist.append(p)
            if len(hist) >= 4 and math.hypot(hist[-1][0] - hist[-4][0], hist[-1][1] - hist[-4][1]) < 0.6:
                k = "a" if (side // 2) % 2 == 0 else "d"
                print(f"  nav: blocked at ({p[0]:.0f},{p[1]:.0f}), going around on the {k} side")
                await self.call("hold_key", keys="s", seconds=0.5)
                await self.call("hold_key", keys=k, seconds=1.0 + 0.5 * (side % 2) + 0.3 * (side // 2))
                await self.call("hold_key", keys="w", seconds=0.8)
                side += 1
                hist.clear()
                if side >= 6:
                    return False
                continue
            err = ((math.degrees(math.atan2(tx - p[0], ty - p[1])) - h) + 180) % 360 - 180
            if abs(err) > 12:
                await self.turn(int(err * COUNTS_PER_DEG))
            secs = self.walk_secs(left, tol) if not self.in_room(p) else (WALK_STEP if left > 3 else 0.25)
            await self.walk(secs)
            last_walk = (secs, p)
        return False

    def walk_secs(self, dist, tol=1.0):
        """How long to hold W to cover `dist` minimap px: from the walking speed the bot learned from its own
        steps (stops a little short rather than overshoot; looks again at least every MAX_HOLD s). Until
        it's learned: the old fixed steps."""
        m = learned.walk_model()
        if m is None:
            return WALK_STEP if dist > 3 else 0.25
        v, slide = m
        return max(0.12, min(MAX_HOLD, (dist - 0.5 * tol - slide) / v))

    async def check_base(self) -> str:
        """First thing at Start, standing in the grow room: which way does this base face? The building is the
        same for everyone, so that tells where the tables and the safe are, and whether the saved map belongs to
        this base at all (2026-12-18: a clanmate's bot stood at the ready tables, took them for "outside the grow
        room" and ran up the stairs to where its saved map had them)."""
        reads = []
        for _ in range(9):
            img, _d = await self.see("_base")
            h, o = compass_heading(img), minimap.outline(img, any_size=True)
            if h is not None and o is not None:
                reads.append((o[2], o[3], o[4], h, minimap.position(img, h, o, exact=False)))
                if len(reads) >= 4:
                    break
                await self.turn(int((-20 if h > 0 else 20) * COUNTS_PER_DEG))  # N stays on the compass
            else:
                await self.turn(int(90 * COUNTS_PER_DEG))
        what, text = learned.check_base(reads)
        at = [r[4] for r in reads if r[4] is not None]
        self.start_pos = (statistics.median(p[0] for p in at), statistics.median(p[1] for p in at)) if at else None
        if what == "new":
            try:
                for old in (SCHED_PATH, SCHED_PATH2):  # the old tables' spots and times
                    if os.path.exists(old):
                        os.replace(old, old + ".bak")
            except OSError:
                pass
            print(f"  base: NEW BASE: {text}")
        else:
            print(f"  base: {text}")
        return what

    def in_room(self, p) -> bool:
        box = learned.room_box()
        if box is None or p is None:
            return True  # room not learned yet: can't tell, don't intervene
        x0, x1, y0, y1 = box
        return x0 <= p[0] <= x1 and y0 <= p[1] <= y1

    async def level_camera(self):
        """Reset the camera's up/down tilt to the normal view: tilt all the way down (the game stops at the
        limit), then back up a fixed amount. Undoes any tilt left over from a stopped tour or safe trip."""
        for _ in range(2):
            await self.tilt(1500)
        await self.tilt(-LEVEL_UP)

    async def visit_tables(self) -> bool:
        """Walk to every learned table spot (minimap) and look around there, so tables too far away for
        their icon to show still get checked. True as soon as a ready icon is in view."""
        import math
        spots = learned.table_spots()
        if not spots:
            return False
        await self.level_camera()
        img, d, h, p = await self.locate()
        if p is None:
            return False
        left = list(spots)
        n = 0
        while left:
            nxt = min(left, key=lambda s_: math.hypot(s_[0] - p[0], s_[1] - p[1]))  # nearest first
            left.remove(nxt)
            n += 1
            print(f"  tables: checking spot {n}/{len(spots)} at ({nxt[0]:.1f},{nxt[1]:.1f})")
            await self.walk_in_room(nxt, tol=1.2, max_steps=15)
            if await self.scan_around():
                return True
            img, d, h, p2 = await self.locate()
            p = p2 or nxt
        return False

    def menu_table(self):
        """Which table (1-6) the menu in the last screenshot belongs to, or None when that isn't clear."""
        if self.pos_frame != self.n or self.last_pos is None:
            return None
        at = learned.in_building(self.last_pos, self.last_heading)
        if at is None:
            return None
        (far, i), (second, _) = basemap.looked_at(*at)[:2]
        return i + 1 if far < 1.4 and second - far > 0.3 else None

    async def stand_by(self, i, stand, here, exact=False):
        """Go and stand right next to table i (at `stand`, in the building), closer to it than to any other.
        exact: a learned place, so stand right there."""
        import math
        d = learned.base_dir()
        self.exactly = True
        try:
            if math.dist(here, stand) > (0.8 if exact else 1.2):
                await self.walk_in_room(learned.to_map(stand, d), tol=0.8, max_steps=20)
            was, more = None, 0.0
            for _ in range(4):
                _, _, h, me = await self.locate()
                if me is None or h is None:
                    return
                if was is not None and math.dist(me, was) < 0.12:
                    more += 0.06
                    if more > 0.13:
                        return  # two longer taps didn't move us either: right against the table
                was = me
                (far, k), (second, _) = basemap.nearest(learned.to_building(me, d))[:2]
                if k == i - 1 and far < basemap.CLOSE + 0.05 and second - far > 0.45 \
                        and not (exact and math.dist(learned.to_building(me, d), stand) > 0.5):
                    return
                await self.nudge(learned.to_map(stand, d), me, h, more)
        finally:
            self.exactly = False

    async def visit_room_table(self, i, pose=None, other=False) -> str:
        """Go to table i (1-6) of the grow room and look at it. Like visit_table, but the places are known: stand in
        the walkway next to it and face its middle. `pose` (x, y, facing in the building): where its prompt worked last
        time. `other`: it couldn't be seen last time, come from the other walkway. self.at_table: we got there."""
        import math
        d = learned.base_dir()
        table = learned.to_map(basemap.TABLES[i - 1], d)
        _, _, h, p = await self.locate()
        self.at_table = False
        if p is None:
            return "unknown"
        here = learned.to_building(learned.body(p, h), d)
        stand = (max if other else min)(basemap.stands(i - 1), key=lambda q: basemap.way_length(here, q))
        if pose and not other:  # where it worked last time, if that's clearly at this table
            (far, k), (second, _) = basemap.nearest(pose[:2])[:2]
            if k == i - 1 and far > 0.3 and second - far > 0.6 and basemap.way_length(here, pose[:2]) < basemap.way_length(here, stand) + 1:
                stand = pose[:2]
        own = None if other else spots.choose(i, here, stand)
        far, t0, first = basemap.way_length(here, own or stand), time.time(), True

        def saw(ok=True):
            if not other:
                at = learned.in_building(self.last_pos, self.last_heading) if ok and self.pos_frame == self.n else None
                self.learned_from(i, bool(own), time.time() - t0 if ok else None, far, at=at and basemap.body(*at), first=first)
        await self.stand_by(i, own or stand, here, exact=bool(own))
        if self.moved:
            self.at_table = False
            return "unknown"
        grey = icon = False
        for step in range(3):
            _, _, h, p = await self.locate()
            if p is None:
                return "unknown"
            me = learned.body(p, h)
            self.at_table = math.dist(me, table) < 2.6
            facing = math.degrees(math.atan2(table[0] - me[0], table[1] - me[1]))
            await self.face(facing)
            for turn in (0, -18, 36, -54, 72):  # straight at it, then 18 and 36 degrees to either side
                if turn:
                    await self.turn(int(turn * COUNTS_PER_DEG))
                _, d_ = await self.see("_visit")
                if d_["harvest_menu"]:
                    if self.menu_table() == i:
                        saw()
                    return "menu"
                if d_["table_menu"]:
                    if self.menu_table() == i:  # its own menu, Harvest greyed: still growing. Stay there, looking at it
                        saw()
                        return "not_ready"
                    grey = True  # a neighbour's
                first = False
                icon = icon or bool(d_["ready"])
            if icon:
                saw(False)  # it's ripe, but its menu doesn't show from here: that's a bad place all the same. (Not counted
                return "icon"  # until 2026-12-24, so a place on trial that failed was tried again every round)
            await self.face(facing)
            await self.walk(0.2)  # the prompt only shows close by
        saw(False)
        return "not_ready" if grey else "unknown"

    async def read_growth(self, i):
        """Standing at growing table i with its menu up: open its own screen ("Open", the line under Harvest), read how
        far each bush has grown (0-1) and close it again. None if that didn't work. Nothing in there gets clicked."""
        img, d = await self.see("_grow")
        if not d["table_menu"] or d["harvest_menu"] or self.menu_table() != i:
            return None
        x, y = round(715 * self.fx), round(402 * self.fx)
        if inventory.menu_choice(img) != 1:
            await self.call("scroll", x=x, y=y, down=1, mode="foreground")
            await asyncio.sleep(0.25)
            img, _ = await self.see("_grow")
        f = None
        if inventory.menu_choice(img) == 1 and self.menu_table() == i:  # (two pictures must agree on whose menu it is)
            await self.call("press_key", keys="interact", mode="foreground")
            for _ in range(6):
                await asyncio.sleep(0.2)
                img, _ = await self.see("_grow")
                f = inventory.plants(img)
                if f is not None:
                    break
            for _ in range(3):
                if inventory.growth(img) is None and not inventory.bag_open(img):
                    break
                await self.call("press_key", keys="esc", mode="foreground")
                await asyncio.sleep(0.4)
                img, _ = await self.see("_grow")
        if inventory.menu_choice(img) in (1, 2):  # back to Harvest: that's what the interact key must do here
            await self.call("scroll", x=x, y=y, down=-inventory.menu_choice(img), mode="foreground")
            await asyncio.sleep(0.15)
        return f

    async def wait_at(self, i, exact=False):
        """Wait next to the table that's ready next, instead of wandering about. exact: we know when it's ready, so look
        at it with its menu up (Harvest lights up the moment it's ready). Otherwise look over the room, so a table that's
        ready sooner than expected is seen (2026-12-20: five of them were, behind the bot's back)."""
        import math
        d = learned.base_dir()
        if exact:
            _, seen = await self.see("_nav")
            if (seen["table_menu"] or seen["harvest_menu"]) and self.menu_table() == i:
                return  # it's up already
        _, _, h, p = await self.locate()
        if p is None:
            return
        here = learned.to_building(learned.body(p, h), d)
        (far, k), (second, _) = basemap.nearest(here)[:2]
        own, t0, way_px = None, None, 0.0
        if k != i - 1 or far > basemap.CLOSE + 0.05 or second - far < 0.45:
            stand = min(basemap.stands(i - 1), key=lambda q: basemap.way_length(here, q))
            own = spots.choose(i, here, stand) if exact else None
            t0, way_px = time.time(), basemap.way_length(here, own or stand)
            await self.stand_by(i, own or stand, here, exact=bool(own))
            _, _, h, p = await self.locate()
            if p is None:
                return
            here = learned.to_building(learned.body(p, h), d)
        if exact:
            x, y = basemap.TABLES[i - 1]
            for side in range(2):  # its menu didn't show from this side (17:22: a table was 50 s late): from the other one
                if side:
                    other = max(basemap.stands(i - 1), key=lambda q: math.dist(here, q))
                    await self.stand_by(i, other, here)
                    _, _, h, p = await self.locate()
                    if p is None:
                        return
                    here = learned.to_building(learned.body(p, h), d)
                way = math.degrees(math.atan2(x - here[0], y - here[1]))
                for off in (0, -18, 18, 36, -36):
                    await self.face(way + d + off)
                    _, seen = await self.see("_nav")
                    if (seen["table_menu"] or seen["harvest_menu"]) and self.menu_table() == i:
                        if t0 is not None:
                            at = learned.in_building(self.last_pos, self.last_heading)
                            self.learned_from(i, bool(own), time.time() - t0, way_px, at=basemap.body(*at), first=not side and not off)
                        return
            if t0 is not None:
                self.learned_from(i, bool(own), None, way_px)
            return await self.face(way + d)
        way = basemap.best_view(here)
        if way is not None:
            await self.face(way + d)

    async def wait_ripe(self, secs) -> bool:
        """Standing at a table with its menu up, any moment ready: True as soon as Harvest lights up."""
        t_end, gone = time.time() + secs, 0
        while time.time() < t_end:
            _, d = await self.see("_ripe")
            if d["harvest_menu"]:
                return True
            gone = 0 if d["table_menu"] else gone + 1  # (a moth or a leaf in front of it hides it for a moment)
            if gone >= 4:
                return False
            await asyncio.sleep(0.35)
        return False

    async def visit_table(self, sched, tid) -> str:
        """Walk to a scheduled harvest spot (minimap) and face its table the way we did when we harvested it.
          'menu'      this table's Harvest is active in front of us (harvest it as this spot)
          'icon'      not here, but a ready icon is in view (walk to it; may be another table)
          'not_ready' we're at the table and its Harvest is greyed (still growing)
          'unknown'   couldn't check (blocked on the way, table not in view): says nothing about growth"""
        pos, hd = sched.table_pos(tid), sched.table_heading(tid)
        arrived = await self.walk_in_room(pos, tol=0.8, max_steps=20)
        if hd is not None:
            await self.face(hd)
        saw_icon = False
        for deg in (0, -20, 40, -20):  # straight ahead, then a little either side
            if deg:
                await self.turn(int(deg * COUNTS_PER_DEG))
            _, d = await self.see("_visit")
            if d["harvest_menu"]:
                return "menu"
            if d["table_menu"]:  # standing at a table and its Harvest is greyed: still growing
                return "not_ready" if arrived else "unknown"
            saw_icon = saw_icon or bool(d["ready"])
        if saw_icon:
            return "icon"
        # Table not in view from here (a pillar between camera and table, or we stopped a bit off): look
        # all the way round before giving up - if it's ready, its icon shows from close by.
        return "icon" if await self.scan_around() else "unknown"

    saw_menu = False

    stepped = 0.0  # when the player last took a step

    async def stretch(self):
        """A step back and forth when we've been standing still for a while. All tables ripen together after a few rounds, so
        there are 40 minutes between two of them, and the game drops a player who doesn't move for 30 (2026-12-23, at 10:08
        and 17:10: both 30 min and 15 s after the last step)."""
        if time.time() - self.stepped > STAND_STILL:
            for key in ("s", "w"):
                await self.call("hold_key", keys=key, seconds=0.3)

    async def watch(self, seconds, sched=None, icons=True) -> bool:
        """Wait up to `seconds` in one place, taking a screenshot every ~10 s. True as soon as something
        ready shows up; False when the time is up or a scheduled table falls due."""
        t_end = time.time() + seconds
        while time.time() < t_end:
            left = t_end - time.time()
            await self.rest(min(10.0 if left > 22 else 2.0, max(0.0, left)))
            if time.time() >= t_end:
                break
            if t_end - time.time() > 20:
                await self.stretch()
            _, d = await self.see("_watch")
            if d["harvest_menu"] or (icons and d["ready"] and await self.still_ready()):
                self.saw_menu = bool(d["harvest_menu"])  # right in front of us: the main loop takes it from here
                return True
            if sched is not None and sched.due_tables(time.time(), slack_s=30):
                return False
        return False

    async def still_ready(self) -> bool:
        """Is the ready sign in the last picture real? The green sparks that float about the room look like its tick when one
        drifts over a table's clock (2026-12-22 08:43). They move on; the sign stays."""
        await asyncio.sleep(0.4)
        _, d = await self.see("_watch")
        self.signs = [x + w // 2 for _, x, _, w, _ in d["ready"]]  # where they hang in the picture
        return bool(self.signs)

    async def whose_sign(self, sched):
        """still_ready() just saw a ready sign while nothing is due: the table to go to, or None. Also says so in the log."""
        _, _, h, p = await self.locate()
        at = learned.in_building(p, h) or learned.in_building(self.last_pos, self.last_heading)
        if not at:
            return None
        found = sched.planted_after_all(*at, self.signs, time.time())
        if found:
            print(f"  table {found} has ripe plants, although it's empty on the Farm page: going there")
            return found
        early = sched.saw_icon(*at, time.time())
        if early:
            print(f"  table {early} shows its ready sign: going there")
        return early

    async def scan_around(self) -> bool:
        """Turn a full circle in steps; True as soon as a ready icon is in view."""
        _, d = await self.see("_scan")
        if d["ready"]:
            return True
        for _ in range(-(-FULL_TURN // SCAN_STEP)):
            await self.look(SCAN_STEP)
            await asyncio.sleep(0.03)
            _, d = await self.see("_scan")
            if d["ready"]:
                return True
        return False

    async def return_home(self) -> bool:
        """If we've wandered out of the grow room (stairs, warehouse), walk back to its middle using the
        minimap. The room and its middle are learned from where harvests happen (learned.py)."""
        home = learned.home()
        if home is None:
            return True  # grow room not learned yet (needs a few harvests)
        img, d, h, p = await self.locate()
        if p is None or self.in_room(p):
            return True
        print(f"  home: outside the grow room at ({p[0]:.1f},{p[1]:.1f}), walking back")
        ok = await self.walk_in_room(home, tol=1.5, max_steps=40)
        print("  home: back in the grow room" if ok else "  home: couldn't get back")
        return ok

    async def align_nightstand(self, target, facing):
        """Compare positions at the taught yaw. Turning alone shifts the minimap reading."""
        import math
        angle = math.radians(facing)
        nudged = False
        for step in range(7):
            img, _, h, p = await self.face(facing)
            if inventory.safe_open(img):
                return True
            if inventory.safe_prompt(img):
                return await self.open_safe_here()
            if p is None or h is None or abs((h-facing+180)%360-180) > 12:
                return False
            east, north = target[0]-p[0], target[1]-p[1]
            right = east*math.cos(angle) - north*math.sin(angle)
            ahead = east*math.sin(angle) + north*math.cos(angle)
            print(f"  nightstand: right {right:.1f}, forward {ahead:.1f}")
            if math.hypot(east, north) > 4:
                return False
            if max(abs(right), abs(ahead)) < 0.65 or step == 6:
                # The Open radius is smaller than the minimap arrival tolerance.
                # Make one short correction only when still short and aligned.
                if step < 6 and not nudged and abs(right) <= 0.35 and ahead >= 0.24:
                    nudged = True
                    print("  nightstand: one short approach step")
                    await self.call("hold_key", keys="w", seconds=0.12)
                    await asyncio.sleep(0.25)
                    continue
                # At the right depth the cabinet can still be just to the right
                # of the crosshair. Move once, then scan from there without
                # letting the normal position controller undo the correction.
                if step < 6 and (
                    (0.10 <= right < 0.65 and abs(ahead) < 0.24)
                    or (abs(right) <= 0.35 and abs(ahead) <= 0.45
                        and prompt.cabinet_right_of_aim(img))
                ):
                    print("  nightstand: small right correction at cabinet depth")
                    await self.call("hold_key", keys="d", seconds=0.17)
                    await asyncio.sleep(0.25)
                break
            if abs(right) > 0.55:
                key, dist = ("d" if right > 0 else "a"), abs(right)
            else:
                key, dist = ("w" if ahead > 0 else "s"), abs(ahead)
            await self.call("hold_key", keys=key, seconds=min(0.32, dist*0.19))
            await asyncio.sleep(0.22)
        # Look across the shorter cabinet without stepping past it into the workbench.
        for dy in (0, *GROW_ROOM_DOWN):
            if dy:
                self.nightstand_tilted = True
                await self.tilt(dy)
            for offset in (0, 16, -16, 32, -32):
                img, _, _, _ = await self.face(facing + offset)
                if inventory.safe_open(img):
                    return True
                if inventory.safe_prompt(img):
                    return await self.open_safe_here()
        return False

    async def find_storage(self) -> bool:
        """Open the grow room's safe or nightstand without having been shown it: it stands in the same corner of every
        base. Looks at it from two sides, level and then lower (a nightstand is short). Once found it's remembered."""
        import math
        for stand, at in learned.storage_spots():
            await self.walk_in_room(stand, tol=0.7, max_steps=20)
            if self.moved:
                return False
            for dy in (0, *GROW_ROOM_DOWN):
                if dy:
                    self.nightstand_tilted = True
                    await self.tilt(dy)
                for step in range(2):
                    _, _, h, p = await self.locate()
                    if p is None:
                        break
                    me = learned.body(p, h)
                    facing = math.degrees(math.atan2(at[0] - me[0], at[1] - me[1]))
                    for off in (0, 14, -14, 28, -28):
                        img, _, h, p = await self.face(facing + off)
                        for _ in range(2):  # the prompt can take a frame to show
                            if inventory.safe_open(img):
                                return True
                            kind, btn = prompt.read(img)
                            if kind in prompt.SAFES and btn == "open" and p is not None and h is not None:
                                print(f"  storage: found the {kind.replace('_', ' ')} by itself")
                                learned.teach_storage(p, h, kind)
                                return await self.open_safe_here()
                            await asyncio.sleep(self.PROMPT_SETTLE)
                            img, _ = await self.see("_nav")
                    if math.dist(me, at) < 1.6:
                        break
                    await self.face(facing)
                    await self.walk(0.2)
            await self.level_camera()
            self.nightstand_tilted = False
        print("  storage: no safe or nightstand in its usual corner")
        return False

    async def storage_in_front(self) -> bool:
        """Open the grow room's storage from right in front of it, where every grow room has it. False if it isn't
        there (or the player has shown it another place): then the older ways have a go."""
        import math
        d, sf = learned.base_dir(), learned.safe()
        if d is None or (sf is not None and math.dist(learned.to_building(sf[:2], d), basemap.STORAGE) > 4):
            return False
        front, at = basemap.STORAGE_FRONT, learned.to_map(basemap.STORAGE, d)
        self.exactly = True
        try:
            _, _, _, p = await self.locate()
            here = learned.to_building(p, d) if p is not None else front
            own = spots.choose("storage", here, front)
            t0, far = time.time(), basemap.way_length(here, own or front)
            stand = learned.to_map(own or front, d)
            await self.walk_in_room(stand, tol=0.9, max_steps=20)
            if self.moved:
                return False
            down, looked = 0, 0
            # a safe level, a nightstand sometimes only looking down a little. What worked last times comes first
            for dy in (*((spots.tilt(), None) if spots.tilt() else ()), 0, *GROW_ROOM_DOWN):
                if dy is None:
                    await self.level_camera()
                    self.nightstand_tilted, down = False, 0
                    continue
                if dy:
                    self.nightstand_tilted = True
                    await self.tilt(dy)
                    down += dy
                looked += 1
                seen = await self.prompt_at(prompt.SAFES, stand, at, "_nav", looks=3)
                if seen and seen[1] == "open":
                    spots.tilt_worked(down)
                    if self.prompt_pose[0] is not None:
                        self.learned_from("storage", bool(own), time.time() - t0, far,
                                          at=learned.to_building(self.prompt_pose[0], d), first=looked == 1)
                    if sf is None and self.last_pos is not None:
                        print(f"  storage: found the {seen[0].replace('_', ' ')} by itself")
                        learned.teach_storage(self.last_pos, self.last_heading, seen[0])
                    return await self.open_safe_here()
        finally:
            self.exactly = False
        if self.nightstand_tilted:
            await self.level_camera()
            self.nightstand_tilted = False
        return False

    nightstand_tilted = False

    async def goto_safe_map(self) -> bool:
        """Walk to the safe using the minimap: via the doorway point, then the safe spot, then face west
        until the storage prompt shows. Points measured from successful trips (minimap px)."""
        if await self.storage_in_front():
            return True
        if self.moved:
            return False
        sf = learned.safe()
        if sf is None and learned.storage_spots():
            print("  nav: looking for the safe or nightstand where every grow room has it")
            return await self.find_storage()
        if sf is None:
            print("  nav: safe spot not learned yet, searching for it by sight")
            return False
        safe_pos, safe_facing = (sf[0], sf[1]), sf[2]
        img, d, h, p = await self.locate()
        if p is None:
            print("  nav: no minimap position")
            return False
        import math
        print(f"  nav: at ({p[0]:.1f},{p[1]:.1f}), heading {h:.0f}")
        if learned.nightstand():
            if math.dist(p, safe_pos) > 2.6:
                await self.walk_in_room(safe_pos, tol=2.6, max_steps=14, to_safe=True)
            if self.moved:
                return False
            return await self.align_nightstand(safe_pos, safe_facing)
        if math.hypot(p[0] - safe_pos[0], p[1] - safe_pos[1]) > 3:
            # straight there first (obstacles are handled on the way); the recorded route is only a
            # fallback: it's just where the last trip happened to walk, often a detour
            if not await self.walk_in_room(safe_pos, tol=1.0, max_steps=18, to_safe=True):
                if self.moved:
                    return False
                print("  nav: no straight way to the safe, following the last route")
                for door in learned.safe_route():
                    if await self.walk_to(door, to_safe=True):
                        break
                    print(f"  nav: couldn't reach doorway point {door}, trying the next")
        if not await self.walk_to(safe_pos, tol=1.0, to_safe=True):
            print("  nav: couldn't reach the safe spot")
        for bearing in (safe_facing, safe_facing + 15, safe_facing - 15, safe_facing + 30, safe_facing - 30):
            img, d, h, p = await self.face(bearing)
            if inventory.safe_prompt(img) or inventory.safe_open(img):
                return await self.open_safe_here()
            await self.walk(0.2)
            img, _ = await self.see("_nav")
            if inventory.safe_prompt(img) or inventory.safe_open(img):
                return await self.open_safe_here()
        return False

    async def open_safe_here(self) -> bool:
        """The storage prompt was just seen: press E right away (it flickers while the character
        settles), then confirm the safe screen opened. A few tries, standing still."""
        for _ in range(4):
            img, _ = await self.see("_open_safe")
            if inventory.safe_open(img):
                return True
            if inventory.safe_prompt(img):
                print(f"  nav: storage prompt: pressing {KEYMAP['interact'].upper()}")
                await self.press_e()
                await asyncio.sleep(0.8)
            else:
                await asyncio.sleep(0.4)
        img, _ = await self.see("_open_safe")
        return inventory.safe_open(img)

    async def goto_safe(self, max_steps=120) -> bool:
        """Walk to the safe and open it. The farming camera looks down at the floor, which hides the safe
        and the blueprint poster on the walls, so tilt up while searching (restored afterwards)."""
        self.moved = False
        if await self.goto_safe_map():
            return True  # safe screen is open
        if self.moved:
            return False
        if learned.safe() is not None and learned.storage_spots() and await self.find_storage():
            return True  # not at the remembered spot any more, or we stood badly: from its usual places
        if self.no_rush:
            return False
        if learned.nightstand():
            raise SystemExit("Couldn't open your nightstand. Check that nothing stands in front of it. If it isn't in "
                             "its usual corner, stand in front of it and press Teach on the Base tab.")
        print("  nav: map route didn't reach the safe, falling back to searching")
        await self.tilt(-SAFE_TILT)
        self.safe_tilted = True
        try:
            return await self._goto_safe(max_steps)
        finally:
            await self.untilt_safe()

    async def untilt_safe(self):
        """Undo the search tilt. Must happen BEFORE the safe screen opens: with a UI open, mouse moves
        only move the cursor, so the camera would stay tilted."""
        if getattr(self, "safe_tilted", False):
            self.safe_tilted = False
            await self.tilt(SAFE_TILT)

    async def _goto_safe(self, max_steps) -> bool:
        """Find the safe door, walk to it, press E until the safe screen opens."""
        scans = 0
        e_tries = 0
        last_turn = 0
        last_w = 0
        close_steps = 0
        bp_turns = 0
        last_qwen = -99
        regroups = 0
        nw_walks = 0
        lamp_seen, lamp_w = None, 0  # yaw of the nearest grow lamps seen while searching
        bp_yaw, bp_lost = None, 0     # yaw where the blueprint poster was last seen
        for step in range(max_steps):
            await asyncio.sleep(0.1)
            img, _ = await self.see("_goto_safe")
            if inventory.safe_open(img):
                if self.safe_tilted:  # can't untilt with the safe UI open: do it after the deposit
                    self.safe_tilted = False
                    self.tilt_owed = True
                return True
            if inventory.safe_prompt(img):
                if e_tries >= 3:
                    print("  E didn't open the safe")
                    return False
                e_tries += 1
                await self.untilt_safe()
                print(f"  [{step}] storage prompt showing: pressing E")
                await self.press_e()
                await asyncio.sleep(0.8)
                continue
            door = self.timed("find_safe_door", inventory.find_safe_door, img)
            if not door and step - last_qwen >= 3:
                # Qwen is slow when the game loads the GPU (~90 s seen): ask it at most every 3rd step
                last_qwen = step
                door = self.timed("qwen.find_safe", inventory.qwen_find_safe, img)
                if door and abs(door[1] + door[3] // 2 - CENTER_X) <= AIM_TOL:
                    print(f"  [{step}] qwen: safe straight ahead, walking toward it")
                    await self.walk(WALK_STEP)
                    await self.walk(WALK_STEP)
                    continue
            if not door and last_turn:
                side = "a" if last_turn < 0 else "d"
                print(f"  [{step}] safe hidden after turning: undo, walk w+{side}")
                await self.look(-last_turn)
                await self.call("hold_key", keys=f"w+{side}", seconds=0.6)
                last_turn = 0
                continue
            if not door and last_w >= 110 and close_steps < 4:
                # very close: the character/hat covers the door; keep walking straight in
                close_steps += 1
                print(f"  [{step}] safe close (door covered), stepping in")
                await self.walk(0.25)
                continue
            if not door:
                bp = inventory.find_blueprint(img)
                if bp:  # safe hidden, but its room's blueprint poster is visible: head there
                    bx = bp[0] + bp[2] // 2
                    off = bx - CENTER_X
                    if bp[2] >= 250 and bp_turns < 3:
                        # at the poster: the safe is on the same wall, ~30 degrees to the left
                        bp_turns += 1
                        print(f"  [{step}] at the blueprint: back up and turn left toward the safe")
                        await self.call("hold_key", keys="s", seconds=0.5)
                        await self.look(-1100)
                        continue
                    print(f"  [{step}] safe hidden, blueprint at x={bx} (off {off:+d}): heading there")
                    last_turn = 0  # obstacle-undo logic is only for the safe door itself
                    bp_yaw = self.yaw + int(off * TOUR_PX_COUNTS)  # remember where the poster is
                    if abs(off) > AIM_TOL:
                        # full turn (look() alone is capped at 600 here and undershot far posters, losing them)
                        await self.turn(int(off * TOUR_PX_COUNTS))
                    else:
                        await self.walk(WALK_STEP)
                    continue
                if bp_yaw is not None and bp_lost < 3:
                    # lost the poster after turning toward it: turn back to where it was and walk that way
                    bp_lost += 1
                    print(f"  [{step}] lost the blueprint: turning back to where it was")
                    await self.turn(bp_yaw - self.yaw)
                    await self.walk(WALK_STEP)
                    continue
                if scans * SCAN_STEP >= FULL_TURN:
                    # 1st: probably outside the grow room (stairs / warehouse): walk toward the grow lamps to
                    # get back in, the safe search works from inside the room
                    if regroups < 2 and lamp_seen is not None:
                        regroups += 1
                        print(f"  [{step}] safe not in sight: walking back toward the grow lamps first")
                        await self.turn(lamp_seen - self.yaw)
                        for _ in range(5):
                            await self.walk(WALK_STEP)
                            img2, _ = await self.see("_goto_safe_lamps")
                            if inventory.find_safe_door(img2) or inventory.find_blueprint(img2) or inventory.safe_prompt(img2):
                                break
                        scans, lamp_seen, lamp_w = 0, None, 0
                        continue
                    # 2nd: the safe room is north-west in the grow room (safe seen at compass -37..-53 deg)
                    if nw_walks < 2:
                        nw_walks += 1
                        print(f"  [{step}] safe not in sight anywhere: heading north-west by the compass")
                        await self.face_heading(SAFE_HEADING)
                        for _ in range(6):
                            await self.walk(WALK_STEP)
                            img2, _ = await self.see("_goto_safe_nw")
                            if inventory.find_safe_door(img2) or inventory.find_blueprint(img2) or inventory.safe_prompt(img2):
                                break
                        scans = 0
                        continue
                    print("  safe not found anywhere around")
                    return False
                for lx, ly, lw, lh in find_lamps(img):
                    if lw > lamp_w:
                        lamp_w, lamp_seen = lw, self.yaw + int((lx + lw // 2 - CENTER_X) * TOUR_PX_COUNTS)
                print(f"  [{step}] no safe in view, turning to search")
                await self.look(SCAN_STEP)
                scans += 1
                continue
            s_, x, y, w, h = door
            cx = x + w // 2
            off = cx - CENTER_X
            last_w = w
            print(f"  [{step}] safe at x={cx} (off {off:+d}) width {w}px score {s_:.2f}")
            if abs(off) > AIM_TOL:
                last_turn = int(max(-600, min(600, off * COUNTS_PER_PX)))
                await self.look(last_turn)
                continue
            last_turn = 0
            await self.walk(WALK_STEP if w < 120 else 0.25)
        print("  gave up walking to the safe")
        return False

    grow_room_only = False
    bedroom_walk = False   # out of the bedroom by itself: only simulated so far, so off until it was seen in the real game
    look_only = False       # --check-house: open every storage in the house, put nothing in
    no_rush = False  # a deposit in downtime: if the storage can't be opened now, farm on and try again later

    def storage_route(self):
        return [] if self.grow_room_only else learned.storage_route()

    trip_note = None  # why the last trip to the house didn't work out

    def trip_failed(self):
        if self.trip_note:
            return (f"{self.trip_note}. Your grow room storage and your bag are full, so the bot stopped. "
                    "Empty the safe, then press Start farming again.")
        return ("Your safes are all full and so is your bag, so the bot stopped. "
                "Empty a safe, then press Start farming again.")

    async def bank(self) -> bool:
        # The main safe was full a moment ago: don't poke it again (a full safe makes the game swap one of
        # its items into the bag, which then has to be put back). Only ever called with a full bag here:
        # downtime trips stop once the main safe is full, so the house is only visited with a full bag.
        if self.main_full_since and time.time() - self.main_full_since < MAIN_RECHECK:
            if self.elsewhere():
                return True
            if self.storage_route():
                print("  bag full, main safe full: taking the bag to the other safes")
                if await self.storage_trip():
                    return True
                raise SystemExit(self.trip_failed())
        print("  bag nearly full: going to the safe")
        if not await self.goto_safe():
            return False
        # remember where the safe is (and the way here) so next trips can use the minimap
        p = self.trail[-1] if self.trail else None
        if not learned.nightstand():
            learned.add_safe(p, self.h_ref, list(self.trail[:-1]))
        n = await self.deposit()
        self.note_storage(learned.farm())
        if getattr(self, "nightstand_tilted", False):
            await self.level_camera()
            self.nightstand_tilted = False
        print(f"  deposited ({n} clicks)")
        self.main_full_since = time.time() if self.safe_full else None
        if self.safe_full:
            print("  safe is full: no room for the rest of the weed")
            if self.bag_after and self.bag_after["free"] < STORAGE_MIN_FREE and self.elsewhere():
                return True
            if self.grow_room_only:
                if self.bag_after and self.bag_after["free"] >= STORAGE_MIN_FREE:
                    print(f"  farming on until the bag is full too ({self.bag_after['free']} slots free)")
                    return True
                raise SystemExit("Your grow room storage and your bag are full, so the bot stopped. Empty them and press Start "
                                 "again. Got safes in your house? Turn on House safes on the Base tab and the bot uses those too.")
            if self.storage_route():
                # the player's rule: walk to the house only with a FULL bag, not every few harvests
                if self.bag_after and self.bag_after["free"] >= STORAGE_MIN_FREE:
                    print(f"  main safe full: farming on until the bag is full ({self.bag_after['free']} slots free)")
                    return True
                if await self.storage_trip():
                    return True
                raise SystemExit(self.trip_failed())
            if self.bag_after and self.bag_after["free"] < STORAGE_MIN_FREE:
                raise SystemExit("Your safe is full and so is your bag, so the bot stopped. Empty the safe, "
                                 "then press Start farming again.")
        elif self.bag_after and self.bag_after["weed"] and self.bag_after["free"] < STORAGE_MIN_FREE:
            return False  # it has room, but the weed didn't go in: another try, a full bag can't harvest
        if getattr(self, "tilt_owed", False):
            self.tilt_owed = False
            await self.tilt(SAFE_TILT)
        return True


    # ------------------------------------------------------------------ the second grow farm
    # The same room turned half round, on the other side of the gate (learned.TURN): through this farm's door, across the
    # yard, through the other one's. The rule for doors holds here as well: each is closed behind us and seen shut.
    farms = 1
    leave_now = False      # the bag and this farm's storage are full: take the bag to the other farm's
    farm_state = {}        # what we know about the storage of the farm we're not in

    def elsewhere(self) -> bool:
        """This farm's storage and the bag are full. True: the bag goes to the other farm, because there's room in its
        storage, or because the way to the house starts there. (Own storage, the other farm's, then the house.)"""
        if self.farms != 2:
            return False
        if not self.farm_state.get(3 - learned.farm(), {}).get("safe_full"):
            print("  this farm's storage and the bag are full: taking the bag to the other farm's storage")
        elif learned.farm() == 2 and not self.grow_room_only:
            print("  both farms' storages and the bag are full: taking the bag to the house, by way of farm 1")
        else:
            return False
        self.leave_now = True
        return True

    def _switch(self, to):
        """From here on we're in farm `to` (or on its side of the yard)."""
        keep = ("safe_full", "main_full_since", "storage_full")
        self.farm_state = {**self.farm_state, learned.farm(): {k: getattr(self, k) for k in keep}}
        learned.use_farm(to)
        for k, v in self.farm_state.get(to, {"safe_full": False, "main_full_since": None, "storage_full": set()}).items():
            setattr(self, k, v)
        self.trail.clear()  # positions in the other farm say nothing about the way to this one's storage

    async def _down(self, up):
        """Inside a farm's door: down the stairs into the room."""
        await self.follow_path(up[::-1])

    async def change_farm(self) -> bool:
        """Go to the other grow farm. True: we're in it. False: it couldn't be reached, and we're back where we were."""
        me = learned.farm()
        way = learned.farm_door()
        if way is None:
            return False
        up, door = way
        t0 = time.time()
        print(f"  farm {3 - me}: going there")
        _, _, _, p = await self.locate()
        self.trip_ref = p if p is not None else learned.home()
        await self.level_camera()
        try:
            for q in up:
                await self.walk_in_room(q, tol=1.0, max_steps=20)
            self.outside = True
            try:
                await self.cross_door(door, forward=True)
            except DoorError as e:
                print(f"  farm {3 - me}: {e}: staying in farm {me}")
                await self._down(up)
                return False
            self._switch(3 - me)
            up2, door2 = learned.farm_door()
            for last in (False, True):
                try:
                    await self.cross_door(door2, forward=False)
                    await self._down(up2)
                    print(f"  farm {3 - me}: there, every door is shut ({time.time() - t0:.0f} s)")
                    return True
                except DoorError as e:
                    print(f"  farm {3 - me}: {e}" + ("" if last else ": once more"))
            print(f"  farm {3 - me}: can't get in, going back to farm {me}")
            self._switch(me)
            for last in (False, False, True):
                try:
                    await self.cross_door(door, forward=False)
                    await self._down(up)
                    return False
                except DoorError as e:
                    if last:
                        raise SystemExit(f"The bot couldn't get back into the farm ({e}). Every door it opened is shut. "
                                         "Walk your character into the grow room, then press Start farming again.")
        finally:
            self.trip_ref, self.outside = None, False
            if not hotkey.stopping.is_set():
                await self.level_camera()

    moved = False  # the character turned out to be in the other farm; what the bot was doing there is off

    async def was_moved(self, p) -> bool:
        """2026-12-24: while the bot waited in farm 2 the player ran back to farm 1. The bot went on as if it was in farm 2,
        and into a wall. p: where we are now. A misread heading also gives a place in the other farm, so look three times,
        turned a little."""
        if self.farms != 2 or self.outside or learned.farm_at(p) in (None, learned.farm()):
            return False
        for _ in range(3):
            await self.turn(int(25 * COUNTS_PER_DEG))
            _, _, _, p = await self.locate()
            if learned.farm_at(p) in (None, learned.farm()):
                return False
        print(f"  farm {3 - learned.farm()}: the character was moved there, going on from here")
        self._switch(3 - learned.farm())
        self.moved = True
        return True

    start_pos = None  # where the character stood at Start (check_base)

    async def only_farm(self):
        """At Start with one farm: it's the one the character stands in. 2026-12-24, a player: theirs is the second one, and
        with "Two grow farms" off the bot took all of it for outside the grow room and kept walking into its wall."""
        p = self.start_pos  # (nothing more to do in the first one)
        for look in range(3):  # (a misread heading gives a place somewhere else: look again, turned a little)
            if look:
                await self.turn(int(25 * COUNTS_PER_DEG))
                _, _, _, p = await self.locate()
            if learned.farm_at(p) != 2:
                return
            learned.use_farm(2)
            inside = learned.in_grow_room(p)
            learned.use_farm(1)
            if not inside:
                return
        learned.use_farm(2)
        print("  farm: your character is in the second grow room of the compound, farming that one")
        if not self.grow_room_only:
            print("  farm: the way to the house starts in the other one, so the weed stays in this room's storage")

    async def find_farm(self):
        """At Start: which farm are we in? Out in the yard (a stopped trip): in through the nearer door."""
        _, _, h, p = await self.locate()
        n = learned.farm_at(p)
        if n is None:
            return
        learned.use_farm(n)
        x, y = learned.to_building(learned.body(p, h), learned.base_dir())
        print(f"  farm {n}: starting there")
        if n == 1 and x < 9:  # over at the house
            await self.go_home()
        elif y < 7.8 and 10 < x < 37:
            print("  out in the yard: going in through the door")
            up, door = learned.farm_door()
            self.trip_ref, self.outside = p, True
            try:
                await self.cross_door(door, forward=False)
                await self._down(up)
            except DoorError as e:
                raise SystemExit(f"The bot started out in the yard and couldn't get into the farm ({e}). Walk your character "
                                 "into the grow room, then press Start farming again.")
            finally:
                self.trip_ref, self.outside = None, False

    # ------------------------------------------------------------------ storage safes behind doors
    # The player records the way once (tools/record_walk.py + tools/learn_walk.py). Hard rule from the
    # player: every door the bot opens gets closed right after it passes, because raiders can walk into
    # (and steal from) any room whose door is left open. So the interact key is only ever pressed right
    # after reading the door's state on screen, and the bot never moves on until it reads the door shut.
    DOOR_WAIT = 3.0       # s for a door's prompt to flip after pressing (it lags a frame or two)
    PROMPT_SETTLE = 0.15  # s to wait for the prompt to show after turning

    async def press_interact(self, tag):
        """The interact key for doors and safes (press_e is for harvests: its frames count harvests)."""
        img, _ = await self.see(tag)
        if inventory.safe_open(img):
            raise RuntimeError("refusing to press the interact key: a safe screen is open (it would Take All)")
        await self.call("press_key", keys="interact", mode="foreground")

    async def read_prompt(self, tag="_door"):
        img, _ = await self.see(tag)
        return img, prompt.read(img)

    async def find_prompt(self, heads, facing, tag="_door", steps=6, spot=None):
        """Face `facing` and look for the prompt of one of `heads`; if it isn't there, look a little to each
        side, then inch closer (prompts only show within about an arm's length: in the first live test the
        bot stopped just short every time and one small step forward found it). (header, button) or None."""
        # spot (x, y, facing): the built-in place to stand. What we want is about 2.5 px in front of it: look at
        # that from wherever we really stopped, and never inch away from the spot (looking the wrong way, the
        # small steps add up and led off across the yard).
        import math
        if spot is not None and len(spot) > 3:
            seen = await self.prompt_at(heads, spot[:2], spot[3:5], tag, out=spot[5:7] or (0, 0))
            if seen or steps < 6:
                return seen
        wide = (0, 12, -12, 25, -25, 40, -40, 55, -55)  # first live trip: the front door was 40 deg off
        at = None if spot is None else tuple(spot[3:5]) if len(spot) > 3 else (spot[0] + 2.5 * math.sin(math.radians(spot[2])), spot[1] + 2.5 * math.cos(math.radians(spot[2])))
        for step in range(steps):
            if spot is not None:
                _, _, _, p = await self.locate()
                if p is not None and math.dist(p, spot[:2]) > 1.5:
                    await self.walk_to(spot[:2], tol=0.5, max_steps=6, fine=True)
                    _, _, _, p = await self.locate()
                if p is not None and math.dist(p, at) > 1:
                    facing = math.degrees(math.atan2(at[0] - p[0], at[1] - p[1]))
            for off in (wide if step in (0, 3) else (0, 12, -12)):
                _, _, h, p = await self.face(facing + off)
                for _ in range(2):  # the prompt can take a frame to show once we stop turning
                    img, (head, btn) = await self.read_prompt(tag)
                    if head in heads and btn:
                        self.prompt_pose = (p, h)  # where it showed: learned for next time
                        return head, btn
                    await asyncio.sleep(self.PROMPT_SETTLE)
            await self.face(facing)
            await self.walk(0.2)
        return None

    async def wait_door(self, want_btn, secs=None):
        """Wait for the door prompt to show `want_btn` ("open" = the door is shut, "close" = it's open)."""
        t_end = time.time() + (secs or self.DOOR_WAIT)
        while time.time() < t_end:
            img, (head, btn) = await self.read_prompt()
            if head == "door" and btn == want_btn:
                return True
            await asyncio.sleep(0.2)
        return False

    async def set_door(self, want, facing, tries=4, key=None, spot=None) -> bool:
        """Get the door in front of us to `want` ("open" / "shut") and confirm it on screen. Presses the key
        only right after reading that the door is in the other state, so it can't toggle the wrong way."""
        for _ in range(tries):
            seen = await self.find_prompt(("door",), facing, spot=spot)
            if seen is None:
                continue
            if key:
                learned.add_prompt_spot(key, *self.prompt_pose)
            state = "shut" if seen[1] == "open" else "open"
            if state == want:
                return True
            if want == "open":
                hotkey.door_open.set()  # from the first press on, a stop waits until we've closed it
            print(f"  door: {'opening' if want == 'open' else 'closing'} it ({KEYMAP['interact'].upper()})")
            await self.press_interact("_door")
            self.door_presses += 1
            if await self.wait_door("close" if want == "open" else "open"):
                return True
        return False

    door_presses = 0  # since we began closing this door

    async def stays_shut(self, secs=2.0) -> bool:
        """Pressed more than once: when the server froze for longer than DOOR_WAIT it answers both presses in a row, so the
        door shuts and swings open again, and one look in between isn't enough. Watch it a little longer."""
        t_end, head, btn = time.time() + secs, None, None
        while time.time() < t_end:
            await asyncio.sleep(0.2)
            _, (head, btn) = await self.read_prompt()
            if head == "door" and btn == "close":
                print("  door: it's open again (the game was lagging)")
                return False
        return head == "door" and btn == "open"

    async def ensure_shut(self, facings, minutes=3.0, key=None, spot=None):
        """Close the door we came through and see it shut. Keeps at it for a few minutes (an open door lets
        raiders in), then stops the bot with a clear message rather than walking away."""
        t_end, n = time.time() + minutes * 60, 0
        self.door_presses = 0
        while time.time() < t_end:
            for f in facings:
                if await self.set_door("shut", f, tries=2, key=key, spot=spot) and (
                        self.door_presses < 2 or await self.stays_shut()):
                    hotkey.door_open.clear()
                    print("  door: shut (checked on screen)")
                    return
            n += 1
            print(f"  door: can't confirm it's shut yet ({n}x), trying again")
            await self.call("hold_key", keys="s", seconds=0.3)
        hotkey.door_open.clear()
        raise SystemExit("A door the bot went through might still be OPEN: it couldn't see it shut. "
                         "Go close it in the game now.")

    async def cross_door(self, door, forward=True, key=None):
        """Open the door, walk through, close it behind us and check it's shut. DoorError (nothing left
        open) if it can't be opened or passed. `key` (e.g. "door3") names it for the learned prompt spots:
        where the DOOR prompt actually showed on each side, so the bot goes straight there next time."""
        ra, rb = (door["a"], door["b"]) if forward else (door["b"], door["a"])  # where the player walked
        # the house's doors (key: their name) are in the same place for everyone: nothing to learn about them
        sa, sb = ([*ra, *door["at"]], [*rb, *door["at"]]) if "at" in door else (None, None)
        ka, kb = (None, None) if key is None or sa else ((key + "a", key + "b") if forward else (key + "b", key + "a"))
        a = (ka and learned.prompt_spot(ka)) or ra  # where the prompt showed last time
        b = (kb and learned.prompt_spot(kb)) or rb
        if hotkey.stopping.is_set():
            raise SystemExit("stopping")
        await self.walk_in_room(a[:2], tol=0.6, max_steps=25)
        await self.level_camera()  # aim level at every door, whatever moved the camera on the way
        if forward and self.raid_left():  # (forward: away from the grow room. Back in is always right)
            raise DoorError("leaves the door shut, the base is under attack")
        t0 = time.time()
        if not await self.set_door("open", a[2], key=ka, spot=sa):
            if hotkey.door_open.is_set():  # we pressed at least once: make sure it's shut before giving up
                await self.ensure_shut([a[2]], key=ka, spot=sa)
            raise DoorError(f"couldn't open the door at ({a[0]:.0f},{a[1]:.0f})")
        hotkey.door_open.set()
        t1 = time.time()
        print(f"  door: open, walking through to ({b[0]:.0f},{b[1]:.0f})")
        # through the doorway on the player's own line, in short steps (re-aiming every step)
        if tuple(a[:2]) != tuple(ra[:2]):
            await self.walk_to(ra[:2], tol=0.8, max_steps=8, fine=True)  # in front of the doorway first
        through = await self.walk_to(rb[:2], tol=0.8, max_steps=24, fine=True, line=(ra[:2], rb[:2]))
        if not through:  # not on the spot, but maybe through all the same (first live trip: 0.9 px off)
            import math
            _, _, _, p = await self.locate()
            through = p is not None and math.hypot(p[0] - rb[0], p[1] - rb[1]) < math.hypot(p[0] - ra[0], p[1] - ra[1])
        if through and tuple(b[:2]) != tuple(rb[:2]):
            await self.walk_to(b[:2], tol=0.6, max_steps=6, fine=True)
        if not through:
            print("  door: couldn't get through, closing it again from here")
            await self.ensure_shut([b[2], a[2]])
            raise DoorError(f"couldn't get through the door at ({a[0]:.0f},{a[1]:.0f})")
        t2 = time.time()
        await self.ensure_shut([b[2], a[2]], key=kb, spot=sb)
        print(f"  door timing: opened {t1 - t0:.1f}s, through {t2 - t1:.1f}s, closed+checked {time.time() - t2:.1f}s "
              f"(open for {time.time() - t1:.1f}s)")

    def where_on_route(self, route, p):
        """How far along the route we are: k = number of steps already behind us (doors among them are
        between us and the grow room). From the nearest route point: a walk point or safe at step i -> i,
        a door's open side -> i (not through it), its far side -> i + 1."""
        import math
        best = None
        for i, st in enumerate(route):
            if "walk" in st:
                cands = [(st["walk"], i)]
            elif "safe" in st:
                cands = [(st["safe"]["pos"], i)]
            else:
                cands = [(st["door"]["a"][:2], i), (st["door"]["b"][:2], i + 1)]
            for q, k in cands:
                d = math.hypot(p[0] - q[0], p[1] - q[1])
                if best is None or d < best[0]:
                    best = (d, k)
        return best[1] if best else 0

    async def go_home(self, at=None) -> bool:
        """Back to the grow room along the storage route from wherever we are on it, through every door
        between here and there (each closed behind us and checked). True when back. at: how many steps of the
        route are behind us, when we know (on a trip); otherwise the position has to tell."""
        route = self.storage_route() or learned.storage_route()  # (home from the house also with house safes off)
        if not route:
            return False
        await self.face_heading(0)  # compass N in view: the first position can't be the mirrored one
        self.outside = True
        _, _, _, p = await self.locate()
        if p is None:
            self.outside = False
            return False
        bedroom = learned.bedroom_door() if at is None and learned.in_bedroom(p) else None
        if bedroom and not self.bedroom_walk:
            self.outside = False
            raise SystemExit("Your character is in the bedroom, and the bot can't walk out of there by itself yet. Walk to your "
                             "grow room, shut the doors behind you, then press Start farming again.")
        k = self.where_on_route(route, p) if at is None else at
        self.trip_ref = p
        await self.level_camera()
        # Right by a door its two sides are only a few px apart on the minimap (2026-12-16: inside the
        # house, read as just outside). So with a door close by, first try it as if we're on its far side:
        # that only does anything if its DOOR prompt is in view from there. If it fails, we weren't.
        near = self.door_near(route, p) if at is None else None
        if bedroom:  # just joined the server: the way starts at the living room's side of that door
            print("  route: in the bedroom, out through its door first")
            k = basemap.BEDROOM_JOINS
        elif near is not None and k <= near:
            try:
                print("  route: right by a door: trying it from the far side first")
                await self.cross_door(route[near]["door"], forward=False, key=route[near].get("key", f"door{near}"))
            except DoorError:
                pass  # nothing was opened: we're on the near side
            k = near
        if not any("door" in st for st in route[:k]):
            self.trip_ref, self.outside = None, False
            return await self.return_home()  # no door in between: straight back
        print(f"  route: on the storage route (step {k}), going back through the doors")
        try:
            if bedroom:
                await self.cross_door(bedroom, forward=False)
            i = k - 1
            while i >= 0:
                st = route[i]
                if "door" in st:
                    await self.cross_door(st["door"], forward=False, key=st.get("key", f"door{i}"))
                    i -= 1
                elif "walk" in st:
                    j = i
                    while j - 1 >= 0 and "walk" in route[j - 1]:
                        j -= 1
                    await self.follow_path([route[q]["walk"] for q in range(i, j - 1, -1)])
                    i = j - 1
                else:
                    i -= 1
        except DoorError as e:
            raise SystemExit(f"The bot couldn't get back through a door ({e}). Every door it opened is shut. "
                             "Walk your character back to the grow room, then press Start farming again.")
        finally:
            self.trip_ref, self.outside = None, False
        return await self.return_home()

    @staticmethod
    def door_near(route, p, radius=4.0):
        """Index of a door step whose either side is within `radius` px of p (the nearest), or None."""
        import math
        best = None
        for i, st in enumerate(route):
            if "door" in st:
                for q in (st["door"]["a"], st["door"]["b"]):
                    d = math.hypot(p[0] - q[0], p[1] - q[1])
                    if d <= radius and (best is None or d < best[0]):
                        best = (d, i)
        return best[1] if best else None

    @staticmethod
    def skippable(route, i, eps=0.8):
        """Walk point i lies within eps px of the straight line between its neighbours."""
        import math
        (x0, y0), (x1, y1), (x2, y2) = route[i - 1]["walk"], route[i]["walk"], route[i + 1]["walk"]
        dx, dy = x2 - x0, y2 - y0
        n = math.hypot(dx, dy)
        return n > 0 and abs(dy * (x1 - x0) - dx * (y1 - y0)) / n <= eps

    async def store_at(self, sf, key=None) -> str:
        """Open one storage safe and put the weed in: "empty" (no weed left in the bag), "full" (no room
        in this safe) or "missed" (couldn't open it)."""
        spot = (*sf["pos"], sf["facing"], *sf.get("at", ()))
        await self.walk_to(spot[:2], tol=1.3 if "at" in sf else 0.6, max_steps=15, fine="at" in sf)
        await self.level_camera()
        # a place where we've never seen a safe may simply be empty: don't search it as long
        known = learned.slot_known(key)
        low = learned.slot_low(key)
        seen = None
        # A safe shows its prompt looking level, a nightstand is short: look down for that one (the same tilts that
        # find the one in the grow room). What stood here last time comes first.
        for down in (low, not low):
            for dy in (STORAGE_DOWN if down else (0,)):
                if dy:
                    await self.tilt(dy)
                seen = await self.find_prompt(prompt.SAFES, spot[2], tag="_safe_prompt", spot=spot,
                                              steps=3 if "at" in sf or key and (not known or down != low) else 6)
                if seen:
                    break
            if seen:
                break
            await self.level_camera()
        if key and (seen or not known):
            learned.house_slot(key, bool(seen), low=bool(seen) and seen[0] in prompt.NIGHTSTANDS)
        try:
            r = await self.store_in_front(sf, seen)
            self.note_storage(key or f"{sf['pos'][0]:.0f},{sf['pos'][1]:.0f}")
            return r
        finally:
            await self.level_camera()  # level again for the walk and the doors

    async def store_in_front(self, sf, seen) -> str:
        """The rest of store_at, with the storage's prompt (or None) in view."""
        if seen is None or seen[1] != "open":
            print(f"  storage: nothing to open at ({sf['pos'][0]:.0f},{sf['pos'][1]:.0f})")
            return "missed"
        await self.press_interact("_open_safe")
        for _ in range(8):
            img, _ = await self.see("_open_safe")
            if inventory.safe_open(img):
                break
            await asyncio.sleep(0.25)
        else:
            print("  storage: the safe screen didn't open")
            return "missed"
        kind = inventory.safe_kind(img).replace("_", " ")
        if self.look_only:
            print(f"  look: opened a {kind}" + ("" if inventory.safe_empty_slot(img) else " (no empty slot in view)"))
            await self.call("press_key", keys="esc", mode="foreground")
            await asyncio.sleep(0.5)
            return "seen"
        n = await self.deposit()
        left = self.bag_after["weed"] if self.bag_after else None
        print(f"  storage: {n} clicks into the {kind}, {len(left) if left is not None else '?'} weed stacks left")
        if left == []:
            return "empty"
        return "full"

    async def storage_trip(self, first_door_only=False) -> bool:
        """The main safe is full: take the bag to the house's safes (every house is built the same, so the way
        is known), then come back the same way, closing every door behind us. True if the bag's weed all went
        into a safe; trip_note says why not."""
        self.trip_note = None
        await self.wait_out_raid()
        route = self.storage_route()
        want = [i for i, st in enumerate(route) if "safe" in st and i not in self.storage_full
                and not learned.slot_empty(st.get("key"))]
        if not want:
            if route and not self.storage_full:
                self.trip_note = "There's no safe in your house"
            return False
        route = route[:want[-1] + 1]  # not through more doors than needed
        print("  storage: opening every storage in the house to check them" if self.look_only
              else "  storage: main safe full, taking the bag to the other safes")
        _, _, _, p = await self.locate()
        self.trip_ref = p if p is not None else learned.home()
        await self.level_camera()  # the player wants the aim level the whole trip (no sky, no floor)
        stored, failed, found, at = False, None, 0, 0
        t_trip = time.time()
        lap = lambda what: print(f"  trip timing: {what} at {time.time() - t_trip:.0f}s")  # noqa: E731
        try:
            for i, st in enumerate(route):
                at = i
                if "walk" in st:
                    if i > 0 and "walk" in route[i - 1]:
                        continue  # part of a path already walked below
                    j = i
                    while j + 1 < len(route) and "walk" in route[j + 1]:
                        j += 1
                    pts = [route[q]["walk"] for q in range(i, j + 1)]
                    if i == 0:  # from anywhere in the grow room up the stairs, on the right side of their wall
                        for q in pts:
                            await self.walk_in_room(q, tol=1.0, max_steps=20)
                        self.outside = True
                    else:
                        await self.follow_path(pts)
                elif "door" in st:
                    lap("at a door")
                    await self.cross_door(st["door"], forward=True, key=st.get("key", f"door{i}"))
                    at = i + 1
                    lap("through it, shut behind")
                    if first_door_only:
                        break
                elif i in want:
                    lap(f"at the place for a safe: {st.get('key', i)}")
                    r = await self.store_at(st["safe"], key=st.get("key", f"safe{i}"))
                    lap(f"done with it ({r})")
                    found += r != "missed"
                    if r == "empty":
                        stored = True
                        break
                    if r == "full":
                        self.storage_full.add(i)
        except DoorError as e:
            failed = str(e)
            print(f"  storage: {e}; going back")
            self.trip_note = f"The bot {e}"
            if "key" in st and st["key"] == "front door":
                self.trip_note = ("The bot couldn't find your house's front door. House safes only work with the house, "
                                  "not with the trailer: turn them off on the Base tab if you have the trailer")
        await self.go_home(at)  # back through every door between us and home
        await self.return_home()
        lap("back in the grow room")
        await self.level_camera()
        if self.look_only:
            return failed is None and found > 0
        if failed is not None and self.raid_left():
            return await self.storage_trip(first_door_only)  # it came back because of the raid: again when that's over
        self.safe_full = True  # the main safe is still full: no downtime trips to it
        if failed is None and not stored and not first_door_only:
            if found or self.storage_full:
                print("  storage: every safe on the route is full")
            else:
                print("  storage: no safe found in the house")
                self.trip_note = "The bot found no safe in your house"
        return stored


BOT = None  # set in main so the timing report prints however the run ends


def keep_game_focused(game_hwnd):
    """WindowPilot brings the game to the front for each action and then gives the focus back to the window
    that had it. If that's another window (a browser, the app, a stale taskbar tab), the game flips in and
    out of focus between actions and mouse turns get lost (2026-12-16: a whole start where the camera never
    turned). Marking that window "WindowPilot.NoRestore" lets the game keep the focus once the bot acts."""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
        fg = u.GetForegroundWindow()
        if fg and int(fg) != game_hwnd:
            u.SetPropW(fg, "WindowPilot.NoRestore", 1)
    except Exception as e:
        print("  couldn't keep the game focused:", e)


def clean_runs(log_dir):
    """Only the newest runfiles.KEEP_RUNS run folders stay (a 6-hour run saved 11 GB of screenshots)."""
    try:
        n, freed = runfiles.prune_runs(os.path.dirname(log_dir), current=log_dir)
        if n or freed > 50e6:
            print(f"cleaned up old screenshots: {n} old run folders deleted, {freed / 1e9:.1f} GB freed")
    except Exception as e:  # never let cleanup stop the farming
        print("couldn't clean up old runs:", e)


def how_far(parts):
    """A table's bars in words: the bushes that are ready next, then the others."""
    lots = roomtimes.RoomTimes.lots(parts)
    if len(lots) == 1:
        return f"{100 * min(parts):.0f}% grown"
    return f"{100 * lots[-1][0]:.0f}% grown ({lots[-1][1]} of its bushes, " + ", ".join(f"{n} at {100 * p:.0f}%" for p, n in lots[-2::-1]) + ")"


def tell_news(sched, tid):
    """A table that doesn't grow as fast as the upgrades picked for it in the app: say so (once a session)."""
    news = sched.news(tid)
    if news:
        print("  " + news)


def on_stop():
    """F8 or Stop: let go of W at once, instead of when WindowPilot's hold is over."""
    if BOT and BOT.hands:
        BOT.hands.let_go(KEYMAP["w"])
        BOT.hands.let_go(KEYMAP["run"])
    if BOT and BOT.times:
        BOT.timing_report()


async def main(a):
    hotkey.start(on_stop)
    log_dir = os.path.join(HERE, "runs", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(log_dir, exist_ok=True)
    threading.Thread(target=clean_runs, args=(log_dir,), daemon=True).start()
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(WP_URL, http_client=hc) as st:
            async with ClientSession(st[0], st[1]) as s:
                await s.initialize()
                bot = Bot(s, log_dir)
                bot.grow_room_only = getattr(a, "grow_room_only", False)
                bot.bedroom_walk = getattr(a, "bedroom_walk", False)
                bot.farms = getattr(a, "farms", 1)
                bot.min_free = a.min_free
                KEYMAP.update({"w": a.key_forward, "s": a.key_back, "a": a.key_left, "d": a.key_right,
                               "interact": a.key_interact, "inventory": a.key_inventory,
                               "transfer": a.key_transfer, "run": a.key_run})
                print("  keys: " + ", ".join(f"{k}={v}" for k, v in KEYMAP.items()))
                global BOT
                BOT = bot
                try:
                    _, txt = await bot.call("select_window", process="ROB RUN.exe")
                except RuntimeError as e:
                    if "No window matches" in str(e):
                        raise SystemExit("ROB RUN isn't open. Start the game, go to your grow room, then run the bot again.")
                    raise
                print(txt[:120], "\nscreens saved to", log_dir)
                if "(ROB RUN.exe)" not in txt:
                    raise SystemExit("selected the wrong window, stopping before any input")
                import re as _re
                m = _re.search(r"hwnd (\d+)", txt)
                if m:
                    keep_game_focused(int(m[1]))
                if m and not a.no_direct_capture:
                    try:
                        import capture
                        import hands
                        bot.cap = capture.WindowCapture(int(m[1]))
                        # must see the same size as WindowPilot ("client WxH"); on a scaled display without
                        # DPI awareness it would get a cropped, wrongly scaled frame with no error
                        cm = _re.search(r"client (\d+)x(\d+)", txt)
                        if cm and bot.cap.client_size() != (int(cm[1]), int(cm[2])):
                            print(f"  direct capture sees {bot.cap.client_size()}, WindowPilot {cm[1]}x{cm[2]}: not using it")
                            bot.cap = None
                        elif bot.cap.grab() is None:
                            bot.cap = None
                        bot.hands = hands.Hands(int(m[1]))
                    except Exception as e:
                        print("  direct capture unavailable:", e)
                        bot.cap = None
                print("  screenshots:", "direct" if bot.cap else "via WindowPilot")

                if a.goto:
                    ok = await bot.goto(a.goto, pick=a.pick)
                    _, d = await bot.see("_end")
                    print("result:", "arrived" if ok else "failed", "|", fmt(d))
                    return

                if a.deposit_only:  # test: safe screen already open -> move the weed, close
                    print("deposited clicks:", await bot.deposit())
                    return
                if a.bank_now:      # test: walk to the safe, open it, deposit
                    await bot.check_base()
                    print("bank:", await bot.bank())
                    return
                if a.patrol:
                    print("tour found ready:", await bot.tour())
                    return
                if a.check_bag:
                    print("bag:", await bot.check_bag())
                    return

                await bot.calibrate_sensitivity()  # every player's mouse sensitivity is different
                await bot.check_base()  # before anything uses the saved map
                await bot.level_camera()  # a stopped run can leave the camera tilted
                if learned.base_dir() is None:
                    bot.farms = 1  # the way to the other farm is only known from the base's direction
                if bot.farms == 2:
                    await bot.find_farm()
                else:
                    await bot.only_farm()
                if bot.farms == 1 and learned.storage_route():  # started in the house or the yard: home first
                    _, _, _, p0 = await bot.locate()
                    if p0 is not None and not bot.in_room(p0):
                        await bot.go_home()
                if getattr(a, "walk_home", False):     # "Walk to the grow room": that was all
                    if learned.base_dir() is None:
                        raise SystemExit("The bot couldn't tell which way your base faces, so it stayed where it is. Turn your "
                                         "character so N shows on the compass, then try again.")
                    for left in (2, 1, 0):  # to the middle of the room, not just to the foot of the stairs
                        _, _, _, p0 = await bot.locate()
                        if p0 is not None and math.dist(p0, learned.home()) < 4.5:
                            break
                        if left:
                            await bot.walk_in_room(learned.home(), tol=1.5, max_steps=40)
                    else:
                        raise SystemExit("The bot couldn't get to your grow room. Walk the rest yourself, then press Start farming.")
                    print(f"*** in the grow room{f' of farm {learned.farm()}' if bot.farms > 1 else ''}, every door is shut")
                    return
                if getattr(a, "farm_test", False):     # test: to the other farm and back
                    print("farm test:", await bot.change_farm(), await bot.change_farm())
                    return
                if a.door_test:     # test: through the first door on the storage route and back
                    print("door test:", await bot.storage_trip(first_door_only=True))
                    return
                if a.check_house:   # test: open every storage in the house, put nothing in
                    learned.forget_slots()
                    bot.look_only = True
                    print("house check:", await bot.storage_trip(), learned.slots())
                    return
                if a.storage_now:   # "Try it": one storage trip now (doesn't need the main safe to be full)
                    # 2026-12-23, a player: "it looks around, then stopped", without a word. The way to the house starts in
                    # farm 1, so from the other one it's over there first; and whatever goes wrong, say so.
                    if learned.base_dir() is None:
                        raise SystemExit("The bot couldn't tell which way your base faces, so it didn't go to your house. Stand in "
                                         "the middle of your grow room, then press Try it again.")
                    if learned.farm() == 2 and not await bot.change_farm():
                        raise SystemExit("The way to your house starts in farm 1, and the bot couldn't get there from farm 2. "
                                         "Walk your character into farm 1, then press Try it again.")
                    safes = [i for i, st in enumerate(bot.storage_route()) if "safe" in st]
                    bot.storage_full = set(safes[:a.skip_safes])  # test the farther safes
                    ok = await bot.storage_trip()
                    print("storage trip:", ok)
                    if not ok:
                        raise SystemExit(f"{bot.trip_note or 'Every safe in your house is full'}. The bot is back in your grow room.")
                    return
                room = learned.base_dir() is not None  # we know the room: its six tables, no spots to learn
                # flip_radius=0: here a misread heading also mirrors the position far away, so "same spot,
                # opposite facing" is the table across the aisle, not a misread
                scheds, picks = {}, {}  # one timetable per farm
                if room:
                    # with one farm, "Farm 1" in the app is the one we're in, whichever of the two that is
                    if learned.timers_of(1 if bot.farms == 2 else learned.farm()) and os.path.exists(SCHED_PATH):
                        os.replace(SCHED_PATH, SCHED_PATH + ".bak")  # (the times of the other farm's tables)
                    for n in (1, 2) if bot.farms == 2 else (learned.farm(),):
                        second = bot.farms == 2 and n == 2
                        path = SCHED_PATH2 if second else SCHED_PATH
                        s_ = scheds[n] = roomtimes.RoomTimes.load(path, None if second else learned.in_building)
                        s_.path = path
                        # the bushes and upgrades picked on the app's Farm page
                        picks[n] = farmsetup.Watch(farmsetup.PATH2 if second else farmsetup.PATH)
                        s_.plan(picks[n].changed())
                        if second:
                            s_.skip = farmsetup.to_skip(s_, farmsetup.PATH2)
                        known = sum(1 for t in s_.tables.values() if t.harvests)
                        print(f"  {f'farm {n}, ' if bot.farms > 1 else ''}tables: {6 - len(s_.skip)} places, harvested at {known} of them before, "
                              f"grow time ~{s_.grow_time() / 60:.0f} min")
                    sched = scheds[learned.farm()]
                else:
                    sched = schedule.Schedule.load(SCHED_PATH, prior_grow_s=35 * 60, retry_max_s=240, flip_radius=0.0)
                    sched.path = SCHED_PATH
                    print(f"  schedule: {len(sched.tables)} known harvest spots, grow time ~{sched.grow_time() / 60:.0f} min")
                harvests = 0
                no_start = 0  # presses in a row that didn't start a harvest (wrong interact key?)
                since_check, last_free = 0, None  # bag reading state
                carrying = True  # may have weed in the bag (unknown at start)
                goto_fails = 0
                no_storage = 0.0  # don't look for the storage in downtime before this time
                no_farm = 0.0     # don't try to get to the other farm before this time
                no_icons = 0.0    # don't react to ready icons while waiting before this time
                last_tour = 0.0  # discovery rounds at most every --tour-every s
                last_scan = 0.0  # last full look-around
                target = None    # schedule spot we walked to (passed to register_harvest)
                while harvests < a.max_harvests:
                    for n, s_ in scheds.items():
                        changed = picks[n].changed()
                        if changed is not None:
                            s_.plan(changed)
                            if s_.path == SCHED_PATH2:
                                s_.skip = farmsetup.to_skip(s_, farmsetup.PATH2)
                            s_.save(s_.path)
                            print(f"  the tables were changed in the app: next one due in ~{s_.seconds_until_next(time.time()) / 60:.0f} min")
                    if bot.leave_now:  # the bag and this farm's storage are full
                        bot.leave_now = False
                        await bot.wait_out_raid()
                        while not await bot.change_farm():
                            if bot.raid_left():  # one began on the way to the door
                                await bot.wait_out_raid()
                                continue
                            raise SystemExit("This farm's storage and your bag are full, and the bot couldn't get to your other "
                                             "farm, so it stopped. Empty them and press Start again.")
                        sched, target = scheds[learned.farm()], None
                        carrying, last_free, since_check = not await bot.bank(), None, 0
                        continue
                    _, d = await bot.see("_check")
                    now = time.time()
                    print(f"[{time.strftime('%H:%M:%S')}] {fmt(d)}")
                    bot.raid_news()
                    if bot.moved or bot.pos_frame == bot.n and await bot.was_moved(bot.last_pos):
                        bot.moved = False
                        await bot.find_farm()  # (in through the door, if it stands in the yard)
                        sched, target, no_storage = scheds[learned.farm()], None, 0.0
                        continue
                    if d["harvest_menu"]:  # active (white) Harvest only shows on a ready table
                        fresh = bot.pos_frame == bot.n  # position read from this very frame?
                        pos, hd = (bot.last_pos, bot.last_heading) if fresh else (None, None)
                        if pos is not None:
                            learned.add_table(pos)  # this base's table spots -> grow room + home
                        t_press, now = await bot.press_harvest(now)
                        if not await bot.harvest_started(t_press):
                            no_start += 1
                            key = KEYMAP["interact"].upper()
                            print(f"  harvest didn't start: Harvest still active after pressing {key} ({no_start}x)")
                            if no_start >= 3:
                                raise SystemExit(f"Pressing {key} doesn't start a harvest in your game. In the app, "
                                                 "open Settings > Keybinds and set Interact to the key shown next "
                                                 "to Harvest on a grow table.")
                            continue
                        no_start = 0
                        no_icons = 0.0  # that sign was right
                        harvests += 1
                        carrying = True
                        if room:
                            if pos is None:  # no position in that picture: the player stands still while harvesting, look again
                                _, _, hd, pos = await bot.read_position("_harvesting")
                            at = learned.in_building(pos, hd)
                            tid = target if at is None else sched.which(*at, now, hint=target)
                            if tid:
                                sched.harvested(tid, now, *(at or ()))
                                tell_news(sched, tid)
                        else:
                            tid = sched.register_harvest(pos, hd, now, table_id=target) if pos is not None else None
                        target = None
                        last_scan = 0.0  # neighbouring tables are often ready too: always look around after
                        sched.save(sched.path)
                        print(f"  >>> harvest {harvests}/{a.max_harvests}"
                              + (f" ({f'farm {learned.farm()}, ' if bot.farms > 1 else ''}{'table' if room else 'spot'} {tid}; due again in ~{sched.grow_time(tid) / 60:.0f} min)" if tid else ""))
                        await bot.wait_harvest(a.harvest_wait, early_exit=a.fast_harvest, t0=t_press)
                        if room and sched.check_after(tid, time.time()):  # were all its bushes ripe? The others need their own time
                            parts = await bot.read_growth(tid)
                            if not parts:
                                sched.tables[tid].sure = False  # look again soon
                                if await bot.wait_ripe(1.5):  # more of its bushes got ripe meanwhile: Harvest is lit again
                                    since_check += 1
                                    target = tid
                                    continue
                            elif sched.after_harvest(tid, time.time(), parts):
                                sched.save(sched.path)
                                if sched.tables[tid].rest:
                                    print(f"  table {tid}: some bushes weren't ripe yet, {how_far(parts)}, "
                                          f"due again in ~{max(0, sched.due_time(tid) - time.time()) / 60:.0f} min")
                        since_check += 1
                        # Bag check every --bag-every harvests, or earlier if the bag could be close to full
                        # (assumes the worst seen so far: 3 stacks per harvest).
                        worst_free = None if last_free is None else last_free - 3 * since_check
                        # main safe full: the next safe is in the house (or there's none), so wait for a FULL bag
                        need = STORAGE_MIN_FREE if bot.main_full_since else a.min_free
                        if since_check >= a.bag_every or worst_free is None or worst_free < need:
                            bag = await bot.check_bag()
                            print(f"  bag: {bag}")
                            since_check = 0
                            last_free = bag["free"] if bag else None
                            if bag and bag["free"] < need:
                                for left in (2, 1, 0) if learned.safe() is not None or learned.storage_spots() else (0,):
                                    bot.no_rush = left > 0  # stop for good only when it fails three times in a row
                                    banked = await bot.bank()
                                    bot.no_rush = False
                                    if banked or not left or bot.moved:
                                        break
                                    print("  the bag didn't get empty: trying again in a moment")
                                    await asyncio.sleep(20)
                                    await bot.return_home()
                                if not banked and not bot.moved:
                                    print("  couldn't reach the safe; stopping so nothing gets wasted")
                                    return
                                last_free = None  # re-read after banking
                                carrying = not banked
                        else:
                            print(f"  bag check skipped ({since_check}/{a.bag_every}, at least {worst_free} slots free)")
                        continue
                    if room:
                        due = sched.due_tables(now)
                        own = bot.menu_table() if d["table_menu"] else None
                        if own in due and abs(sched.due_time(own) - now) < 25:  # right in front of us: stay and wait for it
                            if await bot.wait_ripe(sched.due_time(own) + 20 - now):
                                target = own
                                continue
                        if due:
                            p, h = bot.last_pos, bot.last_heading
                            here = learned.in_building(p, h)
                            # the one that can be harvested first: a table that's ripe already doesn't wait for one that isn't
                            tid = due[0] if here is None else min(due, key=lambda i: (
                                max(sched.due_time(i) - now, min(basemap.way_length(here[0], q) for q in basemap.stands(i - 1)) / 3)))
                            late = now - sched.due_time(tid)
                            print(f"  table {tid} is due{f' ({late:.0f} s ago)' if 5 < late < 86400 else ''}: going there")
                            tb = sched.tables[tid]
                            # where it worked last time; then the nearest place for it; then from the other side
                            res = await bot.visit_room_table(tid, pose=None if tb.blind else tb.pose, other=tb.blind % 3 == 2)
                            if res == "unknown" and tb.blind >= 2 and await bot.scan_around():
                                res = "icon"  # look all the way round for any ready table instead
                            target = tid if res == "menu" else None
                            if res == "icon":  # ready, but its prompt doesn't show from here: walk up to the icon
                                res = "menu" if await bot.goto("ready", max_steps=14) else "unknown"
                                target = tid if res == "menu" else None
                            if res != "menu":
                                if res == "not_ready" and abs(sched.due_time(tid) - time.time()) < 25 and \
                                        await bot.wait_ripe(sched.due_time(tid) + 15 - time.time()):
                                    target = tid
                                    continue
                                parts = await bot.read_growth(tid) if res == "not_ready" else None
                                grown = min(parts) if parts else None
                                k = grown is not None and sched.neighbours_bar(tid, time.time(), grown)
                                if k:  # between two tables: look at it from its other side, away from that one
                                    print(f"  table {tid}: that was table {k}'s bar ({100 * grown:.0f}%), looking from the other side")
                                    res = await bot.visit_room_table(tid, other=True)
                                    if res == "menu":
                                        target = tid
                                        continue
                                    parts = await bot.read_growth(tid) if res == "not_ready" else None
                                    grown = min(parts) if parts else None
                                    other = grown is not None and sched.mixed_up(tid, time.time(), grown)
                                    if other:
                                        print(f"  table {tid} was the one harvested just before, not table {other}")
                                        sched.save(sched.path)
                                        continue
                                if parts and max(parts) == 1 and await bot.wait_ripe(5):  # ripe, only its menu wasn't read as lit
                                    target = tid
                                    continue
                                if grown is not None:
                                    sched.grown(tid, time.time(), grown, parts)
                                    tell_news(sched, tid)
                                    soon = sched.due_time(tid) - time.time()
                                    if soon < 75 and await bot.wait_ripe(soon + 15):  # nearly there: stay, menu up
                                        target = tid
                                        continue
                                elif res == "not_ready":
                                    sched.mark_not_ready(tid, time.time())
                                else:
                                    sched.postpone(tid, time.time(), arrived=bot.at_table)
                                what = (how_far(parts) if grown is not None else "still growing" if res == "not_ready" else "no table there" if sched.tables[tid].missing
                                        else "couldn't see it")
                                print(f"  table {tid}: {what}, next look in ~{max(0, sched.due_time(tid) - time.time()) / 60:.0f} min")
                                sched.save(sched.path)
                                if not bot.in_room(bot.last_pos):
                                    await bot.return_home()
                            continue
                        target = None
                        if d["ready"] and now >= no_icons and await bot.still_ready():  # a ready sign while nothing is due: believe it
                            no_icons = now + 240  # once, in case it's a false alarm
                            if await bot.whose_sign(sched):
                                continue
                        wait = sched.seconds_until_next(now)
                        # nothing to harvest for a while: empty the bag, then stand still until the next table is ready
                        if carrying and not a.no_idle_bank and not bot.safe_full and wait > 100 and now >= no_storage:
                            bag = await bot.check_bag()
                            print(f"  downtime bag: {bag}")
                            if bag and bag["weed"]:
                                print("  downtime: depositing into the safe")
                                bot.no_rush = True  # there's still room in the bag: no long search, no giving up
                                banked = await bot.bank()
                                bot.no_rush = False
                                if banked:
                                    carrying, last_free, since_check = False, None, 0
                                else:
                                    print("  couldn't reach the safe during downtime; will retry later")
                                    no_storage = time.time() + 20 * 60
                                continue
                            elif bag:
                                carrying = False
                        # the other grow farm: over there when a table there is ready, unless one here is about to be
                        away = scheds[3 - learned.farm()].seconds_until_next(now) if bot.farms == 2 and now >= no_farm else math.inf
                        if bot.raid_left():
                            away = max(away, bot.raid_left() + FARM_TRIP)
                        if away < FARM_TRIP and wait > FARM_STAY:
                            target = None
                            if await bot.change_farm():
                                sched = scheds[learned.farm()]
                                no_icons = no_storage = 0.0
                            else:
                                no_farm = time.time() + FARM_RETRY
                                print(f"  couldn't get to the other farm: trying again in {FARM_RETRY // 60} min")
                                await bot.return_home()
                            continue
                        # time to spare: read off each table once how long it really takes
                        look = sched.unread(now)
                        if look and wait > 25:
                            here = learned.in_building(bot.last_pos, bot.last_heading)
                            tid = look[0] if here is None else min(look, key=lambda i: min(basemap.way_length(here[0], q) for q in basemap.stands(i - 1)))
                            tb = sched.tables[tid]
                            res = await bot.visit_room_table(tid, pose=tb.pose)
                            if res == "menu":
                                target = tid  # ready already
                                continue
                            parts = await bot.read_growth(tid) if res == "not_ready" else None
                            grown = min(parts) if parts else None
                            if grown is not None and sched.neighbours_bar(tid, time.time(), grown):
                                grown = None  # another table's bar
                            if grown is None:
                                sched.not_read(tid)
                                print(f"  table {tid}: couldn't read how far it has grown")
                            else:
                                sched.grown(tid, time.time(), grown, parts)
                                print(f"  table {tid}: {how_far(parts)}, takes {sched.grow_time(tid) / 60:.1f} min, "
                                      f"ready in {max(0, sched.due_time(tid) - time.time()) / 60:.1f} min")
                                tell_news(sched, tid)
                                sched.save(sched.path)
                            continue
                        nxt = sched.next_table()
                        await bot.wait_at(nxt, exact=sched.tables[nxt].read == 1)
                        wait = sched.seconds_until_next(time.time())
                        ready = f"ready in {wait / 60:.1f} min"
                        away -= time.time() - now  # (getting to that table took a while)
                        if wait - away > FARM_STAY:  # the other farm comes first
                            wait = max(1.0, away - FARM_TRIP + 1)
                            ready += f"; farm {3 - learned.farm()} in {max(0, away) / 60:.1f} min"
                        if wait > 3:
                            print(f"  nothing ready: waiting {min(a.idle_wait, wait) / 60:.1f} min next to table {nxt} ({ready})")
                            now = time.time()
                            if await bot.watch(min(a.idle_wait, wait), sched, icons=now >= no_icons):
                                if bot.saw_menu:
                                    continue
                                if not await bot.whose_sign(sched):
                                    print("  something looks ready early, but no table is there")
                                no_icons = time.time() + 240  # if it was a false alarm, don't run after it again
                        continue
                    if d["ready"]:
                        print("  walking to a ready table")
                        target = None  # goto picks the nearest ready icon: may not be the planned spot
                        if await bot.goto("ready"):
                            goto_fails = 0
                        else:
                            # usually blocked by a table and wandered off: go back into the room and try
                            # again from there; only wait after several failures in a row
                            goto_fails += 1
                            target = None
                            await bot.return_home()
                            if goto_fails >= 3:
                                print(f"  couldn't reach the ready table {goto_fails}x, waiting {a.idle_wait}s")
                                goto_fails = 0
                                await bot.watch(a.idle_wait, sched)
                        continue
                    # Scheduled spots: each one is where (and which way) a table was harvested before; it is
                    # due again one grow time later. Go there right when it's due instead of waiting/touring.
                    due = sched.due_tables(now, slack_s=30)
                    if due:
                        here = bot.last_pos or learned.home()
                        tid = sched.plan_route(here, due)[0] if here is not None else due[0]
                        late = now - (sched.due_time(tid) or now)
                        print(f"  spot {tid} is due{f' ({late:.0f} s ago)' if late > 5 else ''}: going there")
                        res = await bot.visit_table(sched, tid)
                        target = tid if res == "menu" else None  # only book it here if ITS Harvest is lit
                        if res in ("not_ready", "unknown"):
                            if res == "not_ready":
                                sched.mark_not_ready(tid, time.time())
                            else:
                                sched.postpone(tid, time.time())
                            if sched.resolve(tid) is None:
                                print(f"  spot {tid} never turns ready any more: forgot it (harvested from elsewhere)")
                            else:
                                what = "not ready yet" if res == "not_ready" else "couldn't check it"
                                print(f"  spot {tid} {what}: retry in ~{max(0, sched.due_time(tid) - time.time()):.0f} s")
                            sched.save(sched.path)
                        continue
                    target = None
                    wait = sched.seconds_until_next(now)  # None until something has been harvested
                    found = False
                    if now - last_scan > 45:  # look around (cheap now that turns are instant)
                        print("  nothing ready in view, scanning")
                        await bot.return_home()  # scan from inside the grow room, not the stairs/doorway
                        found = await bot.scan_around()
                        last_scan = time.time()
                        if found:
                            continue
                    # discovery round: finds tables the schedule doesn't know yet (and anything it missed)
                    if not a.no_patrol and time.time() - last_tour >= a.tour_every and (wait is None or wait > 90):
                        last_tour = time.time()
                        if learned.table_spots():
                            print("  no ready icon in range: visiting every table")
                            found = await bot.visit_tables()
                        else:  # new base, table spots not learned yet
                            print("  no ready icon in range: touring the tables")
                            found = await bot.tour()
                            if not found:  # the lamp tour needs our lamp colour; walk around instead
                                print("  tour found nothing: exploring on foot")
                                found = await bot.explore()
                        if found:
                            continue
                    # downtime: nothing to harvest for a while, so empty the bag into the safe now
                    wait = sched.seconds_until_next(time.time())  # the scan/round above took a while
                    # only when we know where the safe is: searching for it by sight can take minutes
                    # (teach it in the app); a full bag still goes to the safe either way
                    # (not when the safe is full: nothing more would fit)
                    if carrying and not a.no_idle_bank and not bot.safe_full and learned.safe() is not None \
                            and (wait is None or wait > 100):
                        bag = await bot.check_bag()
                        print(f"  downtime bag: {bag}")
                        if bag and bag["weed"]:
                            print("  downtime: depositing into the safe")
                            if await bot.bank():
                                carrying, last_free, since_check = False, None, 0
                                last_scan = 0.0  # look around again once back
                                continue
                            print("  couldn't reach the safe during downtime; will retry next idle")
                        elif bag:
                            carrying = False
                    await bot.return_home()
                    wait = sched.seconds_until_next(time.time())
                    nap = a.idle_wait if wait is None else min(a.idle_wait, wait)
                    if not a.no_patrol:
                        nap = min(nap, max(20.0, a.tour_every - (time.time() - last_tour)))
                    if nap > 3:
                        nxt = "" if wait is None else f"; next spot due in {wait / 60:.1f} min"
                        print(f"  nothing ready anywhere{nxt}: waiting {nap:.0f} s (watching the screen)")
                        if await bot.watch(nap, sched):
                            last_scan = 0.0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--goto", choices=["ready", "growing"], help="walking test: go to a table, don't harvest")
    ap.add_argument("--pick", choices=["nearest", "farthest"], default="nearest")
    ap.add_argument("--max-harvests", type=int, default=10)
    ap.add_argument("--harvest-wait", type=float, default=12.0, help="seconds the harvest animation takes")
    ap.add_argument("--idle-wait", type=float, default=60.0)
    ap.add_argument("--bag-every", type=int, default=10, help="check the bag every N harvests (earlier if it could be full)")
    ap.add_argument("--min-free", type=int, default=3, help="go deposit when fewer free bag slots than this")
    ap.add_argument("--deposit-only", action="store_true", help="test: safe already open, deposit and close")
    ap.add_argument("--bank-now", action="store_true", help="test: walk to the safe and deposit now")
    ap.add_argument("--check-bag", action="store_true", help="test: open bag, read it, close")
    ap.add_argument("--door-test", action="store_true", help="test: through the first door of the storage route and back")
    ap.add_argument("--storage-now", action="store_true", help="test: one trip to the storage safes now")
    ap.add_argument("--check-house", action="store_true", help="test: open every storage in the house, put nothing in")
    ap.add_argument("--skip-safes", type=int, default=0, help="with --storage-now: pretend the first N safes are full")
    ap.add_argument("--fast-harvest", action="store_true", help="move on as soon as the harvest is done (not yet verified)")
    ap.add_argument("--tour-every", type=float, default=300, help="seconds between table tours when idle")
    ap.add_argument("--grow-room-only", action="store_true", help="Stop when grow room storage fills, ignoring all house routes")
    ap.add_argument("--farms", type=int, choices=(1, 2), default=1, help="2: farm the second grow farm in the compound as well")
    ap.add_argument("--bedroom-walk", action="store_true", help="walk out of the bedroom too (not tried in the real game yet)")
    ap.add_argument("--walk-home", action="store_true", help="walk to the grow room from anywhere in the base, and stop there")
    ap.add_argument("--farm-test", action="store_true", help="test: go to the other grow farm and back")
    ap.add_argument("--no-idle-bank", action="store_true", help="don't deposit into the safe during downtime")
    ap.add_argument("--no-patrol", action="store_true", help="don't walk between tables when no ready icon is in range")
    ap.add_argument("--patrol", action="store_true", help="test: run one patrol (walks!) and stop")
    ap.add_argument("--no-direct-capture", action="store_true", help="take screenshots through WindowPilot only")
    # the player's keybinds (WindowPilot key names: a letter, digit, tab, space, shift, ctrl, alt, f1..f12, ...)
    ap.add_argument("--key-interact", default="e", help="interact key (Harvest, open the safe)")
    ap.add_argument("--key-inventory", default="tab", help="opens the bag")
    ap.add_argument("--key-forward", default="w")
    ap.add_argument("--key-back", default="s")
    ap.add_argument("--key-left", default="a")
    ap.add_argument("--key-right", default="d")
    ap.add_argument("--key-transfer", default="ctrl", help="held while clicking to quick-transfer into the safe")
    ap.add_argument("--key-run", default="shift", help="held while walking to run")
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("stopped")
    finally:
        if BOT and BOT.times:
            BOT.timing_report()
