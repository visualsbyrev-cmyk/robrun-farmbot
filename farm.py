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
from farm_bot import TOKEN, WP_URL, decode, detect, find_lamps, fmt

HERE = os.path.dirname(os.path.abspath(__file__))
BASE_W, BASE_H = 1430, 804  # detection frame size (16:9); see normalize()
CENTER_X = 715          # crosshair x in the 1430x804 screenshot
AIM_TOL = 45            # px: icon this close to center counts as "facing it"
COUNTS_PER_PX = 1.6     # mouse counts per screenshot pixel (measured 1.7 far .. 3.9 near; undershoot, loop corrects)
SCAN_STEP = 700         # counts per turn while searching (~20 degrees)
WALK_STEP = 0.45        # seconds of W per step
COUNTS_PER_DEG = 36     # mouse counts per degree of camera turn (measured earlier)
TOUR_TURNS = 12         # views per look-around in the tour (30 degrees each)
TOUR_PX_COUNTS = 1.6    # counts per screen px when aiming at far lamps
TOUR_TILT = 500         # mouse counts to tilt the camera up while touring (~14 degrees)


class Bot:
    def __init__(self, s, log_dir):
        self.s = s
        self.log_dir = log_dir
        self.n = 0
        self.times = {}  # name -> [ms, ...] for the timing report
        self.gain = COUNTS_PER_PX  # mouse counts per px of icon offset, learned while turning
        self.yaw = 0  # camera heading in mouse counts since start
        self.fx = 1.0  # screenshot px per 1430-wide detection px (1.0 unless the window is small)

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
        cv2.imwrite(os.path.join(self.log_dir, f"{self.n:03d}{tag}.jpg"), img)
        self._t("save_frame", t0)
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

    async def look(self, dx):
        dx = int(max(-1500, min(1500, dx)))
        await self.call("look", dx=dx, duration=max(0.15, abs(dx) / 2000))
        self.yaw += dx  # camera heading in mouse counts (only look() turns the camera)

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
        prev = None            # (cx, w) after the last walk, for stuck detection
        stuck = 0
        for step in range(max_steps):
            await asyncio.sleep(0.25)
            _, d = await self.see(f"_goto_{kind}")
            icons = d[kind]
            if not icons and last_turn:
                # Turning toward it hid it: something (pillar, wall) is between camera and table.
                side = "a" if last_turn < 0 else "d"
                print(f"  [{step}] icon hidden after turning, obstacle: undo turn, walk w+{side}")
                await self.look(-last_turn)
                await self.call("hold_key", keys=f"w+{side}", seconds=0.6)
                last_turn = 0
                continue
            if not icons:
                if scans * SCAN_STEP >= 13000:  # ~360 degrees searched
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
            if abs(off) > AIM_TOL:
                last_turn = int(max(-600, min(600, off * self.gain)))
                aim_off = off
                print(f"      turn {last_turn:+d} (gain {self.gain:.2f})")
                await self.look(last_turn)
                continue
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
        await self.call("look", dx=0, dy=-TOUR_TILT, duration=0.3)
        try:
            return await self._tour(legs, steps_per_leg)
        finally:
            await self.call("look", dx=0, dy=TOUR_TILT, duration=0.3)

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

    async def goto_safe(self, max_steps=45) -> bool:
        """Find the safe door, walk to it, press E until the safe screen opens."""
        scans = 0
        e_tries = 0
        last_turn = 0
        last_w = 0
        close_steps = 0
        bp_turns = 0
        last_qwen = -99
        regroups = 0
        for step in range(max_steps):
            await asyncio.sleep(0.25)
            img, _ = await self.see("_goto_safe")
            if inventory.safe_open(img):
                return True
            if inventory.safe_prompt(img):
                if e_tries >= 3:
                    print("  E didn't open the safe")
                    return False
                e_tries += 1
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
                    if abs(off) > AIM_TOL:
                        await self.look(int(max(-600, min(600, off * COUNTS_PER_PX))))
                    else:
                        await self.walk(WALK_STEP)
                    continue
                if scans * SCAN_STEP >= 13000:
                    lamps = find_lamps(img)
                    if regroups < 2 and lamps:
                        # probably outside the grow room (e.g. by the stairs): walk toward the grow lamps
                        # to get back in, then search again
                        regroups += 1
                        x, y, w, h = max(lamps, key=lambda b: b[2])
                        print(f"  [{step}] safe not visible from here: heading back toward the grow lamps")
                        await self.turn(int((x + w // 2 - CENTER_X) * TOUR_PX_COUNTS))
                        for _ in range(4):
                            await self.walk(WALK_STEP)
                        scans = 0
                        continue
                    if scans * SCAN_STEP >= 13000 + 2 * SCAN_STEP:
                        print("  safe not found anywhere around")
                        return False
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
        n = await self.deposit()
        print(f"  deposited ({n} clicks)")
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
                _, txt = await bot.call("select_window", process="ROB RUN.exe")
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

                harvests = 0
                since_check, last_free = 0, None  # bag reading state
                carrying = True  # may have weed in the bag (unknown at start)
                while harvests < a.max_harvests:
                    _, d = await bot.see("_check")
                    print(f"[{time.strftime('%H:%M:%S')}] {fmt(d)}")
                    if d["harvest_menu"] and d["ready"]:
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
                        if not await bot.goto("ready"):
                            await asyncio.sleep(a.idle_wait)
                        continue
                    # nothing ready in view: look around once, else wait for plants to grow
                    print("  nothing ready in view, scanning")
                    found = False
                    for _ in range(19):
                        await bot.look(SCAN_STEP)
                        await asyncio.sleep(0.3)
                        _, d = await bot.see("_scan")
                        if d["ready"]:
                            found = True
                            break
                    if not found and not a.no_patrol:
                        print("  no ready icon in range: touring the tables")
                        found = await bot.tour()
                    if not found and carrying and not a.no_idle_bank:
                        # downtime: nothing to harvest, so empty the bag into the safe now
                        bag = await bot.check_bag()
                        print(f"  downtime bag: {bag}")
                        if bag and bag["weed"]:
                            print("  downtime: depositing into the safe")
                            if await bot.bank():
                                carrying, last_free, since_check = False, None, 0
                            else:
                                print("  couldn't reach the safe during downtime; will retry next idle")
                        elif bag:
                            carrying = False
                    if not found:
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
