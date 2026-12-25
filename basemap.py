"""The inside of a base, which is built the same for every player: the grow room and the way to the house's safes.

Everything here is in building coordinates: minimap px from the building's centre, (right, up), seen with its long
side level and the grow room at the top right. learned.py turns them into map positions once it has read which
way this player's base faces. Measured on a recorded walk and on 13,000 screenshots of two bases that face 56 and
360 degrees (2026-12-16..19): laid over each other, the paths between the tables and the stairs match.

  TABLES, stands()  the six grow tables, and where to stand for each
  STORAGE           where the grow room's safe or nightstand stands
  room_path(a, b)   the way between two spots in the grow room, round the tables and the stair wall
  HOUSE             from the grow room to the house's safes: points to walk, doors, places where a safe can stand
"""
import math

# ---------------------------------------------------------------- the grow room
# The three table rows (left, bottom, right, top), and the wall beside the stairs up to the door. From 3,800 pictures of
# two mornings (2026-12-19 and 20): where the player has stood, and where never. The top row reaches 0.25 further up than
# those said (2026-12-23, with the exact reading: stopped by the fan of table 2 at (20.2, 20.45), nobody ever below 20.4).
ROWS = [(15.4, 19.25, 19.8, 20.2), (15.4, 16.45, 19.8, 17.1), (15.4, 13.2, 19.8, 13.9)]
WALLS = [((22.2, 7.0), (22.2, 16.9))]
BODY = 0.3                 # the player's own half width
# What stands at both ends of a table row once there are upgrades: a fan, a switch box. It sticks out into the walkway
# (2026-12-22: stuck there seven times in ten minutes; everywhere else on the way nothing was in the way).
ENDS = [e for x0, y0, x1, y1 in ROWS for e in ((x0 - 0.2, y0 - 0.35, x0 + 0.5, y1 + 0.35), (x1 - 0.5, y0 - 0.35, x1 + 0.5, y1 + 0.35))]
# The pillars between the two tables of a row stick out as well (from a map of every step of that night: nobody gets through
# there above y 15.3 and 18.4).
ENDS += [(17.55, 15.5, 18.2, 16.45), (17.55, 18.75, 18.2, 19.25)]
LANES = (21.6, 18.2, 14.9, 12.3)   # the middle of what's left of each walkway
# Corners to turn at: round the ends of each table row, in the walkways in front of the tables, and the foot of the stairs.
CORNERS = [(x, y) for _, y0, _, y1 in ROWS for x in (14.65, 20.7) for y in (y0 - 0.75, y1 + 0.75)] \
    + [(x, y) for x in (16.3, 18.9) for y in LANES[1:3]] + [(22.4, 18.0), (23.2, 16.6)]
STAIRS = (23.5, 13.4)      # half way up, in front of the door


# The six grow tables, three rows of two: the point every harvest looked at (161 harvests on two bases, told apart by
# their time: a table ripens one grow time after its last harvest).
TABLES = [(16.3, 19.5), (19.2, 20.0), (16.9, 16.8), (19.0, 16.7), (16.5, 13.6), (19.4, 14.0)]
# The same tables' outlines (left, bottom, right, top).
CLOSE = 0.6   # px from a table's edge: up to here its menu shows on 83% of the looks toward it, further away on 25%
SPLIT = (17.65, 17.6, 18.05)   # where the left table of a row ends and the right one begins
BOXES = [b for (x0, y0, x1, y1), m in zip(ROWS, SPLIT) for b in ((x0, y0, m, y1), (m, y0, x1, y1))]
# The walkways between the rows, top to bottom. A table is reached from the one above or below it.
WALKWAYS = (21.6, 18.3, 15.3, 12.3)
# The safe or nightstand: three bases' taught spots look at the same point in the corner. Stand here to open it.
STORAGE = (11.5, 16.7)
STORAGE_FRONT = (12.45, 16.55)   # where the player really stands right in front of it: from 1.4 px on its menu is gone
STORAGE_STANDS = [(13.0, 17.3), (11.4, 18.8)]
# The minimap reading is this far behind the player, whichever way they look (527 turns on the spot: the reading
# walks in a circle of this size). Matters close to a table: two readings of one spot can be 1.4 px apart.
BEHIND = 0.7


def body(p, facing):
    """Where the player really stands, from a reading at `p` while looking toward `facing` (both the same frame)."""
    a = math.radians(facing)
    return p[0] + BEHIND * math.sin(a), p[1] + BEHIND * math.cos(a)


def stands(i):
    """Where to stand for table i (0-5): right next to it, in the walkway above it and in the one below. Not in the
    middle of a walkway: the menu shows from CLOSE by, and it's always the closest table's."""
    x = 16.3 if i % 2 == 0 else 18.9
    _, y0, _, y1 = BOXES[i]
    return [(x, y1 + CLOSE - 0.15), (x, y0 - CLOSE + 0.15)]


def nearest(p):
    """[(distance from p, where the player stands, to the table's edge, table)], nearest first."""
    out = []
    for i, (x0, y0, x1, y1) in enumerate(BOXES):
        out.append((math.dist(p, (min(max(p[0], x0), x1), min(max(p[1], y0), y1))), i))
    return sorted(out)


def best_view(p):
    """Which way to look from p (building degrees) to have as many tables in view as possible, or None."""
    ways = [(math.degrees(math.atan2(x - p[0], y - p[1])), math.dist((x, y), p)) for x, y in TABLES]
    best = None
    for look in range(0, 360, 10):
        off = [abs((w - look + 180) % 360 - 180) for w, far in ways if far > 1.2]
        score = sum(o < 33 for o in off) - sum(min(o, 33) for o in off) / 1000
        if best is None or score > best[0]:
            best = (score, look)
    return best and best[1]


def looked_at(p, facing):
    """Tables in the order of whose menu shows at `p` (a reading) looking toward `facing`: [(distance, table)].
    The game takes the table closest to the player, whichever way the camera looks: 21 of 21 harvests and bar readings
    on 2026-12-20, told apart by their times. (Going by the direction was wrong for 6 of them.)"""
    return nearest(body(p, facing))


CAMERA = (1.75, 0.25)   # px from a reading to the game's camera: behind it, and to its right
HALF_VIEW = math.tan(math.radians(40))   # how far to either side the 1430 px wide picture shows


def sign_over(p, facing, x):
    """Whose sign is it that hangs at `x` in the picture taken at `p` (a reading) looking toward `facing`? The tables in the
    order of how well they lie in that direction: [(degrees off, table)]. Measured on 340 signs on 2026-12-24: half of them
    within 1.6 degrees of their table, 87% within 6."""
    a = math.radians(facing)
    cx = p[0] - CAMERA[0] * math.sin(a) + CAMERA[1] * math.cos(a)
    cy = p[1] - CAMERA[0] * math.cos(a) - CAMERA[1] * math.sin(a)
    way = facing + math.degrees(math.atan((x - 715) / 715 * HALF_VIEW))
    return sorted((abs((math.degrees(math.atan2(tx - cx, ty - cy)) - way + 180) % 360 - 180), i) for i, (tx, ty) in enumerate(TABLES))


def way_length(a, b):
    way = [a, *room_path(a, b)]
    return sum(math.dist(p, q) for p, q in zip(way, way[1:]))


def _cross(a, b, c, d):
    """Do the lines a-b and c-d cross?"""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def _through(a, b, box):
    """Does the line a-b go through the box?"""
    x0, y0, x1, y1 = box
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((a[0], b[0] - a[0], x0, x1), (a[1], b[1] - a[1], y0, y1)):
        if abs(d) < 1e-9:
            if not lo < p < hi:
                return False
            continue
        u, v = sorted(((lo - p) / d, (hi - p) / d))
        t0, t1 = max(t0, u), min(t1, v)
    return t0 < t1


def clear(a, b):
    """Can the player walk straight from a to b? Standing close to a table (or a little off) doesn't count as in it."""
    if any(_cross(a, b, c, d) for c, d in WALLS):
        return False
    for x0, y0, x1, y1 in ROWS:
        gap = min([BODY, *(max(x0 - p[0], p[0] - x1, y0 - p[1], p[1] - y1) - 0.02 for p in (a, b))])
        gap = max(gap, -0.2)
        if _through(a, b, (x0 - gap, y0 - gap, x1 + gap, y1 + gap)):
            return False
    return True


def _past_ends(a, b):
    """How many of the things at the row ends the way from a to b would touch. Starting or ending beside one is fine."""
    n = 0
    for x0, y0, x1, y1 in ENDS:
        gap = min([BODY, *(max(x0 - p[0], p[0] - x1, y0 - p[1], p[1] - y1) - 0.02 for p in (a, b))])
        n += gap > -0.3 and _through(a, b, (x0 - gap, y0 - gap, x1 + gap, y1 + gap)) or gap <= -0.3
    return n


def room_path(a, b, trouble=()):
    """Points to walk through from a to b, b last. Just [b] when nothing is in between. trouble: [(place, px)], where
    the bot tends to get stuck and how long a detour round it may be (spots.py). Not the ones we start or end at."""
    trouble = [(q, px) for q, px in trouble if min(math.dist(q, a), math.dist(q, b)) > 0.7]

    def extra(p, q):
        return sum(px for at, px in trouble if beside(at, p, q)) + 3.0 * _past_ends(p, q)
    if clear(a, b) and not extra(a, b):
        return _off_the_edge([tuple(a), tuple(b)])
    round_ = [(at[0] + x, at[1] + y) for at, _ in trouble for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]
    pts = [tuple(a), *CORNERS, *(q for q in round_ if in_room(q)), tuple(b)]
    best, done = {0: (0.0, None)}, set()
    while True:
        open_ = [i for i in best if i not in done]
        if not open_:
            return [tuple(b)]  # can't happen with these walls; straight there is the old behaviour
        i = min(open_, key=lambda k: best[k][0])
        if i == len(pts) - 1:
            break
        done.add(i)
        for j in range(len(pts)):
            if j not in done and clear(pts[i], pts[j]):
                d = best[i][0] + math.dist(pts[i], pts[j]) + extra(pts[i], pts[j])
                if j not in best or d < best[j][0]:
                    best[j] = (d, i)
    way, i = [], len(pts) - 1
    while i:
        way.append(pts[i])
        i = best[i][1]
    return _off_the_edge([tuple(a), *way[::-1]])


def _off_the_edge(way):
    """The same way without its first point; where it runs right along a row of tables it goes through the middle of the
    walkway instead. (2026-12-22 07:51: 4 px along the edge, stuck on what sticks out there: a switch box, a fan.)"""
    out = [way[0]]
    for a, b in zip(way, way[1:]):
        mid = min(LANES, key=lambda w: abs(w - (a[1] + b[1]) / 2))
        long_, to = abs(b[0] - a[0]), 1 if b[0] > a[0] else -1
        beside_ = min(max(a[0], b[0]), ROWS[0][2]) - max(min(a[0], b[0]), ROWS[0][0])  # px of it next to the tables
        near = min((v for v in (max(y0 - p[1], p[1] - y1) for _, y0, _, y1 in ROWS for p in (a, b)) if v > -0.2), default=9)
        if beside_ > 1.6 and near < 0.75 and max(abs(a[1] - mid), abs(b[1] - mid)) < 1.3:
            side = min(0.8, 0.35 * long_)
            via = [(a[0] + to * side, mid), (b[0] - to * side, mid)]
            if all(clear(p, q) and not _past_ends(p, q) for p, q in zip((a, *via), (*via, b))):
                out += via
        out.append(b)
    return out[1:]


def beside(at, a, b, near=0.6):
    """Does the line a-b pass within `near` px of `at`?"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    f = 0.0 if n == 0 else max(0.0, min(1.0, ((at[0] - a[0]) * dx + (at[1] - a[1]) * dy) / n))
    return math.dist(at, (a[0] + f * dx, a[1] + f * dy)) < near


def in_room(q):
    """On the floor of the grow room: inside its walls, and not in a table."""
    return (10.6 < q[0] < 21.9 and 11.4 < q[1] < 23.4
            and not any(x0 - BODY < q[0] < x1 + BODY and y0 - BODY < q[1] < y1 + BODY for x0, y0, x1, y1 in ROWS))


# ---------------------------------------------------------------- the house
# Doors: "a" is where to stand to open it on the way out, "b" where to close it again on the other side, each with
# the way to face (degrees, 0 = up); "at" is the door itself. Safes: every place where a safe or nightstand can stand
# ("at"), and where to stand for it; which of them a player really has is found out on the first trip. All of it is
# where the player really stands (learned.body), not the raw reading; only the first three points, in the grow room,
# are readings. Measured on 1,500 pictures of two trips on 2026-12-20: a door shows its prompt from up to 1.9 px away,
# a nightstand from 1.2 px in front of it, and the nightstands of a row stand 1.2 px apart. "out": toward the end of
# its row; aiming starts on that side, so an error ends beside the row and not at the neighbour.
# This is the house: the trailer is built differently and has no way here yet (its door isn't where the house's front
# door is, so the bot finds no door there, and comes back).
HOUSE = [
    {"walk": (22.9, 18.6)}, {"walk": (23.2, 16.6)}, {"walk": (23.4, 13.4)},
    {"door": {"a": (23.6, 9.9, 180), "b": (23.9, 6.7, 0), "at": (23.7, 8.3)}, "name": "grow room door"},
    {"walk": (20.9, 5.1)}, {"walk": (18.3, 4.3)}, {"walk": (16.4, 3.7)}, {"walk": (13.9, 2.8)}, {"walk": (11.3, 2.0)},
    {"walk": (8.7, 1.1)}, {"walk": (6.1, 0.3)}, {"walk": (3.4, 0.4)}, {"walk": (0.9, 1.3)}, {"walk": (-1.4, 2.5)},
    {"walk": (-3.8, 3.6)}, {"walk": (-6.5, 4.6)},
    {"door": {"a": (-10.3, 5.2, -90), "b": (-13.4, 5.3, 90), "at": (-11.9, 5.2)}, "name": "front door"},
    {"walk": (-16.9, 6.6)},
    {"safe": (-19.45, 8.1, -90), "at": (-20.2, 8.1), "out": (0, -0.2), "name": "living room 1"},   # opened from 0.25..0.6 px in
    {"safe": (-19.45, 9.3, -90), "at": (-20.2, 9.3), "out": (0, 0.2), "name": "living room 2"},    # front, not from 0.85 (14:23)
    {"walk": (-18.3, 6.0)}, {"walk": (-17.5, 3.0)},
    {"door": {"a": (-17.4, 1.1, 180), "b": (-17.4, -2.1, 0), "at": (-17.4, -0.5)}, "name": "garage door"},
    {"safe": (-19.1, -2.6, 0), "at": (-19.1, -1.5), "out": (0.2, 0), "name": "garage 1"},
    {"safe": (-20.4, -2.6, 0), "at": (-20.4, -1.5), "out": (-0.2, 0), "name": "garage 2"},
    {"walk": (-17.0, -2.5)}, {"walk": (-15.4, -2.45)},   # between the nightstands and the car
    {"safe": (-14.3, -2.5, 0), "at": (-14.3, -1.5), "out": (-0.2, 0), "name": "garage 3"},
    {"safe": (-13.05, -2.5, 0), "at": (-13.05, -1.5), "name": "garage 4"},
    {"safe": (-11.8, -2.5, 0), "at": (-11.8, -1.5), "out": (0.2, 0), "name": "garage 5"},
]
SLOTS = [s["name"] for s in HOUSE if "safe" in s]
# Where the player wakes up after joining. Not on the way to the safes, only on the way home from there: "b" is the
# bedroom's side of its door, "a" the living room's. Measured on the pictures of two such starts on 2026-12-23.
BEDROOM = {"door": {"a": (-18.7, 6.9, -90), "b": (-21.0, 6.85, 90), "at": (-20.3, 6.75)}, "name": "bedroom door"}
BEDROOM_JOINS = HOUSE.index({"walk": (-16.9, 6.6)}) + 1   # its door opens to this step of the way


def in_bedroom(q):
    """West of the living room's wall (where the player really stands). The garage is below y = -0.5."""
    return q[0] < -20.4 and q[1] > 1
