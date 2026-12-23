"""Player position on the property from the HUD minimap.

The minimap is centred on the player and rotates with the camera. The property outline (white
rectangle, ~78x49 px) is fixed in the world, so the outline's centre seen from the player, rotated by
the camera heading, gives the player's world position relative to the building centre.
Outline long-side angle + compass heading is a constant per building (55 deg for the base this was
built on); it is learned per player in learned.py.

A neighbour's building can show up at the edges of the minimap, with the same white outline (2026-12-18: a
clanmate's bot couldn't read its position any more once somebody lived next door). So this looks for a
rectangle of the size every base has, near the player, and leaves other white lines out.
"""
import itertools
import math

import cv2
import numpy as np

import learned

MM = (32, 30, 189, 164)       # minimap box in the 1430x804 frame
PLAYER = (78.0, 67.0)         # player arrow inside that box
EDGE_MARGIN = 5               # px of minimap border ignored when fitting the outline
# The lines are 2 px wide, so they blend with the ground (saturation ~125, value ~175): at 2560x1440 they
# have a saturation of 40-50, at 1920x1080 50-65. The old limit of 50 lost half of them at 1920x1080.
LINE_LO, LINE_HI = (0, 0, 195), (180, 85, 255)
# The game draws the minimap 2.6% too high: the building's long side is 74.2 px from line to line when it lies flat and 76.1
# when it stands up (3,248 pictures on 2026-12-23, the same on a clanmate's screen). Close to the middle of the building that
# hardly matters; in the second grow farm, 35 px away, it moved the reading by up to 1.3 px when turning on the spot.
STRETCH = math.sqrt(1.026)    # x times this and y divided by it is the true shape
LINES = (75.19, 48.11)        # the building from the middle of one line to the opposite one, in true px
MIN_SUPPORT = 0.55            # how much of the rectangle must really be there (door gaps and icons hide some)
MAX_AWAY = 62                 # px from the player to the middle of the own building


def _rect(pts):
    (cx, cy), (w, h), a = cv2.minAreaRect(pts)
    if w < h:
        w, h, a = h, w, a + 90
    return cx, cy, a % 180, w, h


def _support(near, r):
    """Share of the rectangle's edge (as far as the minimap shows it) that has a white line."""
    cx, cy, a, w, h = r
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    t = np.linspace(-0.5, 0.5, 40)
    k = np.linspace(-0.5, 0.5, 26)
    x = np.concatenate([t * w, t * w, np.full(26, w / 2), np.full(26, -w / 2)])
    y = np.concatenate([np.full(40, h / 2), np.full(40, -h / 2), k * h, k * h])
    px, py = np.rint(cx + x * c - y * s).astype(int), np.rint(cy + x * s + y * c).astype(int)
    m = EDGE_MARGIN
    seen = (px >= m) & (px < near.shape[1] - m) & (py >= m) & (py < near.shape[0] - m)
    if seen.sum() < 70:  # over half of it is off the minimap
        return 0.0
    return float((near[py[seen], px[seen]] > 0).mean())


def _completed(r, size, shape):
    """The rectangle at its full size: a side that's cut off by the edge of the minimap is added back."""
    cx, cy, a, w, h = r
    W, H = size
    if abs(w / W - 1) <= 0.05 and abs(h / H - 1) <= 0.07:
        return r
    if w > W * 1.05 or h > H * 1.07 or w < 0.7 * W or h < 0.7 * H:
        return None
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    for (ux, uy), have, full, other in (((c, s), w, W, h), ((-s, c), h, H, w)):
        if have >= full * 0.95:
            continue
        ends = []
        for sign in (1, -1):  # which end runs into the edge?
            ex, ey = cx + sign * ux * have / 2, cy + sign * uy * have / 2
            corner = [(ex + q * -uy * other / 2, ey + q * ux * other / 2) for q in (1, -1)]
            m = EDGE_MARGIN + 2
            ends.append(any(not (m <= x <= shape[1] - 1 - m and m <= y <= shape[0] - 1 - m) for x, y in corner))
        if ends[0] == ends[1]:
            return None
        sign = 1 if ends[0] else -1
        cx, cy = cx + sign * ux * (full - have) / 2, cy + sign * uy * (full - have) / 2
    return cx, cy, a, max(w, W * 0.97), max(h, H * 0.97)


def _settled(white, r):
    """The rectangle moved and turned onto the lines that are really there: its size is known, so each side in view tells
    where the middle is (a piece that was left out, or a cut-off side, shifts it by up to 2 px otherwise). The middle in
    minimap px, the angle in the true shape (without the minimap's stretch)."""
    cx, cy, a, w, h = r
    a = math.atan2(math.sin(math.radians(a)) / STRETCH, math.cos(math.radians(a)) * STRETCH)
    cx, cy = cx * STRETCH, cy / STRETCH
    ys, xs = np.nonzero(white)
    x, y = xs * STRETCH, ys / STRETCH
    for reach in (3.5, 1.8, 1.8):  # the grow farms' white blocks stand 2 px beside the lines: left out once it's close
        c, s = math.cos(a), math.sin(a)
        u, v = (x - cx) * c + (y - cy) * s, -(x - cx) * s + (y - cy) * c
        move, turn, sure = [], 0.0, 0.0
        for along, across, half, other, way in ((u, v, LINES[0] / 2, LINES[1] / 2, -1), (v, u, LINES[1] / 2, LINES[0] / 2, 1)):
            off = []
            for side in (1, -1):
                k = (np.abs(along - side * half) < reach) & (np.abs(across) < other - 3)
                if k.sum() < 12:
                    continue
                d, t = along[k] - side * half, across[k]
                off.append(float(np.median(d)))
                if len(d) >= 40 and np.ptp(t) > 25:  # long enough to tell the direction as well
                    n = float(((t - t.mean()) ** 2).sum())
                    turn += way * float(((t - t.mean()) * d).sum())
                    sure += n
            move.append(sum(off) / len(off) if off else 0.0)
        cx, cy = cx + move[0] * c - move[1] * s, cy + move[0] * s + move[1] * c
        if sure:
            a += math.atan(turn / sure)
    return cx / STRETCH, cy * STRETCH, math.degrees(a) % 180, w, h


def _inside(r):
    """Is the player inside the rectangle?"""
    cx, cy, a, w, h = r
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    x, y = PLAYER[0] - cx, PLAYER[1] - cy
    return abs(x * c + y * s) < w / 2 and abs(-x * s + y * c) < h / 2


def _find(white, size):
    """The rectangle of `size` near the player that the white lines fit best, or None."""
    n, lab, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    parts = sorted((i for i in range(1, n) if stats[i][4] >= 4), key=lambda i: -max(stats[i][2], stats[i][3]))[:7]
    if not parts:
        return None
    near = cv2.dilate(white, np.ones((3, 3), np.uint8))
    hulls = {}
    for i in parts:
        x, y, w, h, _a = stats[i]
        hulls[i] = cv2.convexHull(cv2.findNonZero((lab[y:y + h, x:x + w] == i).astype(np.uint8))) + (x, y)
    best, alone = None, False
    for k in range(len(parts), 0, -1):  # everything white together first: right whenever there's no neighbour
        for some in itertools.combinations(parts, k):
            pts = np.concatenate([hulls[i] for i in some]).astype(np.float32)
            if len(pts) < 3:
                continue
            r = _completed(_rect(pts), size, white.shape)
            if r is None:
                continue
            away = math.hypot(r[0] - PLAYER[0], r[1] - PLAYER[1])
            if away > MAX_AWAY:
                continue
            s = _support(near, r)
            if s < MIN_SUPPORT:
                continue
            score = s - 0.002 * away - 2 * abs(r[3] / size[0] - 1) - abs(r[4] / size[1] - 1)
            alone = k == len(parts) and score > 0.6
            score += 0.15 * _inside(r)  # a neighbour's walls can be easier to see, but we aren't in there
            if best is None or score > best[0]:
                best = (score, r)
        if alone:
            break
    return None if best is None else _settled(white, best[1])


def outline(img, any_size=False):
    """(centre x, centre y, angle, w, h) of the own building on the minimap, or None. any_size: also if it isn't
    the size of the base we know (a new base)."""
    x0, y0, x1, y1 = MM
    hsv = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    white = cv2.inRange(hsv, LINE_LO, LINE_HI)
    # ignore the minimap's own light border (it stretched the fit in 16 of 2392 frames)
    m = EDGE_MARGIN
    white[:m, :] = 0
    white[-m:, :] = 0
    white[:, :m] = 0
    white[:, -m:] = 0
    r = _find(white, learned.OUTLINE)
    if r is not None:
        return r
    size = None if any_size else learned.outline_wh()
    if not any_size and (learned.base_dir() is not None or
                         (size and all(abs(a / b - 1) < 0.1 for a, b in zip(size, learned.OUTLINE)))):
        return None  # a base like everyone's: better no position than a wrong one
    # another kind of building: everything white is taken as its outline
    pts = cv2.findNonZero(white)
    if pts is None or len(pts) < 40:
        return None
    cx, cy, a, w, h = _rect((pts.reshape(-1, 2) * (STRETCH, 1 / STRETCH)).astype(np.float32))
    cx, cy = cx / STRETCH, cy * STRETCH
    if size:  # this base's building size is known: allow +-25%
        if not (0.75 * size[0] <= w <= 1.25 * size[0] and 0.75 * size[1] <= h <= 1.25 * size[1]):
            return None
    elif not (30 <= w <= 150 and 0.3 <= h / w <= 0.95):
        return None  # outline partly off the minimap or something else is white
    return cx, cy, a, w, h


def heading_from_outline(a, near_deg):
    """Heading candidates from the outline angle (180 deg ambiguous); pick the one nearest near_deg.
    None until this base's outline angle + heading sum has been learned (needs the compass a few times)."""
    s = learned.angle_sum()
    if s is None:
        return None
    h = (s - a) % 360
    c = [((h + k) + 180) % 360 - 180 for k in (0, 180)]
    return min(c, key=lambda v: abs(((v - near_deg) + 180) % 360 - 180))


def position(img, heading_deg, o=None, exact=True):
    """Player (east, north) in minimap px relative to the building centre, or None. exact: turn the picture by the
    outline's own angle instead of the compass's (one degree is 0.35 px at the grow room): that halves the error, from
    0.42 to 0.19 px over 214 turns on the spot. Not while the base's direction is still being read."""
    o = o or outline(img)
    if o is None:
        return None
    h = heading_from_outline(o[2], heading_deg) if exact else None
    if h is not None and abs((h - heading_deg + 180) % 360 - 180) < 8:
        heading_deg = h
    cx, cy = o[0], o[1]
    vx, vy = (cx - PLAYER[0]) * STRETCH, (cy - PLAYER[1]) / STRETCH  # screen: x right, y down; up = camera forward
    h = math.radians(heading_deg)
    e = vx * math.cos(h) - vy * math.sin(h)          # building centre seen from the player, world frame
    n = -vx * math.sin(h) - vy * math.cos(h)
    return -e, -n
