"""ROB RUN farm bot v2: find a ready grow table, turn to it, walk to it, harvest, repeat.

  .venv/Scripts/python.exe farm.py                     # farm: harvest ready tables, walking between them
  .venv/Scripts/python.exe farm.py --goto growing      # test walking: go to the nearest *growing* table, no E
  .venv/Scripts/python.exe farm.py --max-harvests 5

Stop: F8 (anywhere, even in game); pause/resume: Pause/Break; Ctrl+C here, or Ctrl+Alt+End (WindowPilot pause refuses every key/mouse action).
"""
import argparse
import asyncio
import os
import time

import cv2
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import hotkey
import inventory
import learned
import minimap
from farm_bot import TOKEN, WP_URL, compass_heading, decode, detect, find_lamps, fmt

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_W, BASE_H = 1430, 804  # detection frame size (16:9); see normalize()
CENTER_X = 715          # crosshair x in the 1430x804 screenshot
AIM_TOL = 45            # px: icon this close to center counts as "facing it"
COUNTS_PER_PX = 1.6     # mouse counts per screenshot pixel (measured 1.7 far .. 3.9 near; undershoot, loop corrects)
SCAN_STEP = 700         # counts per turn while searching (~20 degrees)
WALK_STEP = 0.45        # seconds of W per step
COUNTS_PER_DEG = 19.4   # mouse counts per degree of camera turn (measured: 700 counts = 36 deg on the minimap/compass)
FULL_TURN = int(360 * COUNTS_PER_DEG)
TOUR_TURNS = 12         # views per look-around in the tour (30 degrees each)
TOUR_PX_COUNTS = 1.6    # counts per screen px when aiming at far lamps
TOUR_TILT = 500         # mouse counts to tilt the camera up while touring (~14 degrees)
HARVEST_GRACE = 1.5     # s to stay after Harvest greys out, until the reward lands
LEVEL_UP = 1400         # counts up from straight down = the normal view (slightly down, tables + icons)
SAFE_TILT = 350         # tilt up while searching for the safe (walls visible, not just floor)
SAFE_HEADING = -45      # compass heading (deg east of north) toward the safe room


class Bot:
    def __init__(self, s, log_dir):
        self.s = s
        self.log_dir = log_dir
        self.n = 0
        self.times = {}  # name -> [ms, ...] for the timing report
        self.gain = COUNTS_PER_PX  # mouse counts per px of icon offset, learned while turning
        self.sens = 1.0  # this player's mouse sensitivity vs the reference (set by calibrate_sensitivity)
        self.yaw = 0  # camera heading in mouse counts since start
        self.fx = 1.0  # screenshot px per 1430-wide detection px (1.0 unless the window is small)
        self.h_ref, self.yaw_ref = None, 0  # last known compass heading and the yaw it was read at
        self.trail = []  # recent minimap positions (for learning the route to the safe)
        self.last_pos = None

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
        r = await self.s.call_tool(name, args)
        self._t(f"wp.{name}", t0)
        txt = " ".join(c.text for c in r.content if c.type == "text")
        if r.is_error:
            raise RuntimeError(f"{name}: {txt}")
        return r, txt

    async def see(self, tag=""):
        r, _ = await self.call("screenshot")
        t0 = time.perf_counter()
        img = self.normalize(decode(next(c.data for c in r.content if c.type == "image")))
        self._t("decode", t0)
        t0 = time.perf_counter()
        d = detect(img)
        self._t("detect", t0)
        self.n += 1
        t0 = time.perf_counter()
        cv2.imwrite(os.path.join(self.log_dir, f"{self.n:05d}{tag}.jpg"), img)
        self._t("save_frame", t0)
        t0 = time.perf_counter()
        p = self.position_quick(img)
        if p is not None:
            self.trail.append(p)
            del self.trail[:-40]
            self.last_pos = p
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
            d = duration if duration is not None else max(0.15, max(abs(sx), abs(sy)) / 2000)
            await self.call("look", dx=sx, dy=sy, duration=d)
            rx, ry = rx - sx, ry - sy

    async def look(self, dx):
        dx = int(max(-1500, min(1500, dx)))
        await self._send_look(dx, 0)
        self.yaw += dx  # camera heading in reference counts (only look() turns the camera)

    async def tilt(self, dy, duration=0.3):
        """Camera up (negative) / down (positive), in reference counts."""
        await self._send_look(0, dy, duration)

    async def calibrate_sensitivity(self):
        """Measure this player's mouse sensitivity with the HUD compass: turn a known amount and read how
        many degrees it turned. Everything the bot does with the camera is then scaled to match (the
        reference is the sensitivity it was tuned at: 19.4 counts per degree). Takes a few seconds."""
        import statistics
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

    async def walk(self, secs=WALK_STEP):
        await self.call("hold_key", keys="w", seconds=secs)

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
            await asyncio.sleep(0.25)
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
        await self.tilt(-TOUR_TILT, 0.3)
        try:
            found = await self._tour(legs, steps_per_leg)
        finally:
            await self.tilt(TOUR_TILT, 0.3)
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
                await asyncio.sleep(0.15)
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
                await self.walk(WALK_STEP)
            visited.append(self.yaw)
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
                await asyncio.sleep(0.3)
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
                await asyncio.sleep(0.25)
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

    async def wait_harvest(self, cap: float, min_wait: float = 5.0, early_exit: bool = False) -> float:
        """Wait for a harvest. Candidate 'done' signal: this table's menu is back with Harvest greyed out.
        early_exit=False (default until verified live): still wait the full cap, but save a frame each
        second and log when the signal first fired, so we can check it never fires mid-harvest."""
        t0 = time.perf_counter()
        fired = None
        await asyncio.sleep(min_wait if early_exit else 1.0)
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
        await self.call("press_key", keys="e", mode="foreground")

    async def check_bag(self) -> dict | None:
        """Open the bag with Tab, read it, close it with Esc. Returns bag_summary or None."""
        await self.call("press_key", keys="tab", mode="foreground")
        await asyncio.sleep(0.6)
        img, _ = await self.see("_bag")
        summary = inventory.bag_summary(img) if inventory.bag_open(img) else None
        if inventory.bag_open(img):
            await self.call("press_key", keys="esc", mode="foreground")
            await asyncio.sleep(0.4)
        return summary

    async def deposit(self) -> int:
        """Safe screen must be open. Ctrl+click every weed stack in the bag into the safe, then Esc."""
        moved = 0
        for attempt in range(4):  # a few passes, re-reading the bag each time
            img, _ = await self.see("_safe")
            if not inventory.safe_open(img):
                print("  safe screen not open")
                return moved
            weed = inventory.bag_summary(img)["weed"]
            if not weed:
                break
            if attempt < 2:
                print(f"  depositing {len(weed)} weed stacks (ctrl+click)")
                for x, y in weed:
                    await self.click_at(x, y, mode="foreground", modifiers="ctrl")
                    moved += 1
                    await asyncio.sleep(0.25)
            else:
                # ctrl+click didn't take (seen with a single bag): drag it onto an empty safe slot
                target = inventory.safe_empty_slot(img)
                if not target:
                    print("  safe has no empty slot visible")
                    break
                x, y = weed[0]
                print(f"  dragging leftover stack at ({x},{y}) to safe slot {target}")
                await self.drag_to(x, y, target[0], target[1], mode="foreground")
                moved += 1
                await asyncio.sleep(0.4)
        img, _ = await self.see("_safe_done")
        left = inventory.bag_summary(img)["weed"] if inventory.safe_open(img) else []
        print(f"  weed stacks still in bag: {len(left)}")
        await self.call("press_key", keys="esc", mode="foreground")
        await asyncio.sleep(0.5)
        return moved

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
            home = learned.home()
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

    async def locate(self, tag="_nav"):
        """(img, heading, (east, north)) from one screenshot; turns 90 deg at a time until the heading is known."""
        for _ in range(4):
            img, d = await self.see(tag)
            h = self.heading_now(img)
            if h is not None:
                return img, d, h, minimap.position(img, h)
            await self.turn(int(90 * COUNTS_PER_DEG))
        return img, d, None, None

    async def face(self, bearing):
        for _ in range(5):
            img, d, h, p = await self.locate()
            if h is None:
                return img, d, h, p
            err = ((bearing - h) + 180) % 360 - 180
            if abs(err) < 10:
                return img, d, h, p
            await self.turn(int(err * COUNTS_PER_DEG))
        return img, d, h, p

    async def walk_to(self, target, tol=1.2, max_steps=30, to_safe=False) -> bool:
        """Walk to a minimap point (east, north), re-aiming every step; sidestep when the position stops changing."""
        import math
        hist = []
        side = 0
        for step in range(max_steps):
            img, d, h, p = await self.locate()
            if p is None:
                print("  nav: can't read the minimap")
                return False
            de, dn = target[0] - p[0], target[1] - p[1]
            dist = math.hypot(de, dn)
            if dist <= tol:
                return True
            if to_safe and inventory.safe_prompt(img):
                return True  # only counts as arrived on a trip TO the safe
            hist.append(p)
            if len(hist) >= 4 and math.hypot(hist[-1][0] - hist[-4][0], hist[-1][1] - hist[-4][1]) < 0.6:
                # go around: back off, sidestep clearly to one side, then push forward past the obstacle;
                # same side twice (bigger each time) before trying the other side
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
            bearing = math.degrees(math.atan2(de, dn))
            err = ((bearing - h) + 180) % 360 - 180
            if abs(err) > 12:
                await self.turn(int(err * COUNTS_PER_DEG))
            await self.walk(WALK_STEP if dist > 3 else 0.25)
        return False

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
            await self.tilt(1500, 0.3)
        await self.tilt(-LEVEL_UP, 0.4)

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
            await self.walk_to(nxt, tol=1.2, max_steps=15)
            if await self.scan_around():
                return True
            img, d, h, p2 = await self.locate()
            p = p2 or nxt
        return False

    async def scan_around(self) -> bool:
        """Turn a full circle in steps; True as soon as a ready icon is in view."""
        _, d = await self.see("_scan")
        if d["ready"]:
            return True
        for _ in range(-(-FULL_TURN // SCAN_STEP)):
            await self.look(SCAN_STEP)
            await asyncio.sleep(0.3)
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
        ok = await self.walk_to(home, tol=1.5, max_steps=40)
        print("  home: back in the grow room" if ok else "  home: couldn't get back")
        return ok

    async def goto_safe_map(self) -> bool:
        """Walk to the safe using the minimap: via the doorway point, then the safe spot, then face west
        until the LARGE SAFE prompt shows. Points measured from successful trips (minimap px)."""
        sf = learned.safe()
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
        if math.hypot(p[0] - safe_pos[0], p[1] - safe_pos[1]) > 3:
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
        """The LARGE SAFE prompt was just seen: press E right away (it flickers while the character
        settles), then confirm the safe screen opened. A few tries, standing still."""
        for _ in range(4):
            img, _ = await self.see("_open_safe")
            if inventory.safe_open(img):
                return True
            if inventory.safe_prompt(img):
                print("  nav: LARGE SAFE prompt: pressing E")
                await self.press_e()
                await asyncio.sleep(0.8)
            else:
                await asyncio.sleep(0.4)
        img, _ = await self.see("_open_safe")
        return inventory.safe_open(img)

    async def goto_safe(self, max_steps=120) -> bool:
        """Walk to the safe and open it. The farming camera looks down at the floor, which hides the safe
        and the blueprint poster on the walls, so tilt up while searching (restored afterwards)."""
        if await self.goto_safe_map():
            return True  # safe screen is open
        print("  nav: map route didn't reach the safe, falling back to searching")
        await self.tilt(-SAFE_TILT, 0.3)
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
            await self.tilt(SAFE_TILT, 0.3)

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
            await asyncio.sleep(0.25)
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
                print(f"  [{step}] LARGE SAFE prompt showing: pressing E")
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

    async def bank(self) -> bool:
        print("  bag nearly full: going to the safe")
        if not await self.goto_safe():
            return False
        # remember where the safe is (and the way here) so next trips can use the minimap
        p = self.trail[-1] if self.trail else None
        learned.add_safe(p, self.h_ref, list(self.trail[:-1]))
        n = await self.deposit()
        print(f"  deposited ({n} clicks)")
        if getattr(self, "tilt_owed", False):
            self.tilt_owed = False
            await self.tilt(SAFE_TILT, 0.3)
        return True


BOT = None  # set in main so the timing report prints however the run ends


async def main(a):
    hotkey.start(lambda: BOT and BOT.times and BOT.timing_report())
    log_dir = os.path.join(HERE, "runs", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(log_dir, exist_ok=True)
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}, timeout=60) as hc:
        async with streamable_http_client(WP_URL, http_client=hc) as st:
            async with ClientSession(st[0], st[1]) as s:
                await s.initialize()
                bot = Bot(s, log_dir)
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

                if a.goto:
                    ok = await bot.goto(a.goto, pick=a.pick)
                    _, d = await bot.see("_end")
                    print("result:", "arrived" if ok else "failed", "|", fmt(d))
                    return

                if a.deposit_only:  # test: safe screen already open -> move the weed, close
                    print("deposited clicks:", await bot.deposit())
                    return
                if a.bank_now:      # test: walk to the safe, open it, deposit
                    print("bank:", await bot.bank())
                    return
                if a.patrol:
                    print("tour found ready:", await bot.tour())
                    return
                if a.check_bag:
                    print("bag:", await bot.check_bag())
                    return

                await bot.calibrate_sensitivity()  # every player's mouse sensitivity is different
                await bot.level_camera()  # a stopped run can leave the camera tilted
                harvests = 0
                since_check, last_free = 0, None  # bag reading state
                carrying = True  # may have weed in the bag (unknown at start)
                goto_fails = 0
                last_tour = 0.0  # tours are slow; plants take ~43 min, so tour at most every --tour-every s
                while harvests < a.max_harvests:
                    _, d = await bot.see("_check")
                    print(f"[{time.strftime('%H:%M:%S')}] {fmt(d)}")
                    if d["harvest_menu"]:  # active (white) Harvest only shows on a ready table
                        learned.add_table(bot.last_pos)  # this base's table spots -> grow room + home
                        await bot.press_e()
                        harvests += 1
                        carrying = True
                        print(f"  >>> harvest {harvests}/{a.max_harvests}")
                        await bot.wait_harvest(a.harvest_wait, early_exit=a.fast_harvest)
                        since_check += 1
                        # Bag check every --bag-every harvests, or earlier if the bag could be close to full
                        # (assumes the worst seen so far: 2 stacks per harvest).
                        worst_free = None if last_free is None else last_free - 2 * since_check
                        if since_check >= a.bag_every or worst_free is None or worst_free < a.min_free:
                            bag = await bot.check_bag()
                            print(f"  bag: {bag}")
                            since_check = 0
                            last_free = bag["free"] if bag else None
                            if bag and bag["free"] < a.min_free:
                                if not await bot.bank():
                                    print("  couldn't reach the safe; stopping so nothing gets wasted")
                                    return
                                last_free = None  # re-read after banking
                                carrying = False
                        else:
                            print(f"  bag check skipped ({since_check}/{a.bag_every}, at least {worst_free} slots free)")
                        continue
                    if d["ready"]:
                        print("  walking to a ready table")
                        if await bot.goto("ready"):
                            goto_fails = 0
                        else:
                            # usually blocked by a table and wandered off: go back into the room and try
                            # again from there; only wait after several failures in a row
                            goto_fails += 1
                            await bot.return_home()
                            if goto_fails >= 3:
                                print(f"  couldn't reach the ready table {goto_fails}x, waiting {a.idle_wait}s")
                                goto_fails = 0
                                await asyncio.sleep(a.idle_wait)
                        continue
                    # nothing ready in view: look around once, else wait for plants to grow
                    print("  nothing ready in view, scanning")
                    await bot.return_home()  # scan from inside the grow room, not the stairs/doorway
                    found = await bot.scan_around()
                    if not found and not a.no_patrol and time.time() - last_tour >= a.tour_every:
                        last_tour = time.time()
                        if learned.table_spots():
                            print("  no ready icon in range: visiting every table")
                            found = await bot.visit_tables()
                        else:  # new base, table spots not learned yet
                            print("  no ready icon in range: touring the tables")
                            found = await bot.tour()
                    banked_now = False
                    if not found and carrying and not a.no_idle_bank:
                        # downtime: nothing to harvest, so empty the bag into the safe now
                        bag = await bot.check_bag()
                        print(f"  downtime bag: {bag}")
                        if bag and bag["weed"]:
                            print("  downtime: depositing into the safe")
                            if await bot.bank():
                                banked_now = True
                                carrying, last_free, since_check = False, None, 0
                            else:
                                print("  couldn't reach the safe during downtime; will retry next idle")
                        elif bag:
                            carrying = False
                    if not found:
                        await bot.return_home()
                        if banked_now and await bot.scan_around():
                            continue  # something got ready (or was missed) while we were at the safe
                        print(f"  nothing ready anywhere, waiting {a.idle_wait}s")
                        await asyncio.sleep(a.idle_wait)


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
    ap.add_argument("--fast-harvest", action="store_true", help="move on as soon as the harvest is done (not yet verified)")
    ap.add_argument("--tour-every", type=float, default=300, help="seconds between table tours when idle")
    ap.add_argument("--no-idle-bank", action="store_true", help="don't deposit into the safe during downtime")
    ap.add_argument("--no-patrol", action="store_true", help="don't walk between tables when no ready icon is in range")
    ap.add_argument("--patrol", action="store_true", help="test: run one patrol (walks!) and stop")
    try:
        asyncio.run(main(ap.parse_args()))
    except KeyboardInterrupt:
        print("stopped")
    finally:
        if BOT and BOT.times:
            BOT.timing_report()
