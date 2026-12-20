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
# Lines the bot can't walk across: the three table rows, and the wall beside the stairs up to the door.
WALLS = [((14.9, 20.1), (19.3, 20.1)), ((14.7, 17.1), (19.4, 17.1)), ((14.9, 14.1), (19.7, 14.1)),
         ((22.2, 7.0), (22.2, 16.9))]
# Corners to turn at: both ends of each table row, and the foot of the stairs.
CORNERS = [(13.9, 20.1), (20.3, 20.1), (13.8, 17.1), (20.4, 17.1), (13.9, 14.1), (20.7, 14.1), (22.4, 18.0), (23.2, 16.6)]
STAIRS = (23.5, 13.4)      # half way up, in front of the door


# The six grow tables, three rows of two: the point every harvest looked at (161 harvests on two bases, told apart by
# their time: a table ripens one grow time after its last harvest).
TABLES = [(16.3, 19.5), (19.2, 20.0), (16.9, 16.8), (19.0, 16.7), (16.5, 13.6), (19.4, 14.0)]
# The walkways between the rows, top to bottom. A table is reached from the one above or below it.
WALKWAYS = (21.6, 18.3, 15.3, 12.3)
# The safe or nightstand: three bases' taught spots look at the same point in the corner. Stand here to open it.
STORAGE = (11.5, 16.7)
STORAGE_STANDS = [(13.0, 17.3), (11.4, 18.8)]
# The minimap reading is this far behind the player, whichever way they look (527 turns on the spot: the reading
# walks in a circle of this size). Matters close to a table: two readings of one spot can be 1.4 px apart.
BEHIND = 0.7


def body(p, facing):
    """Where the player really stands, from a reading at `p` while looking toward `facing` (both the same frame)."""
    a = math.radians(facing)
    return p[0] + BEHIND * math.sin(a), p[1] + BEHIND * math.cos(a)


def stands(i):
    """Where to stand for table i (0-5): in the walkway above it and in the one below."""
    x, y = TABLES[i]
    row = i // 2
    x += 0.4 if i % 2 == 0 else -0.4  # toward the middle: shorter ways, and clear of the side walls
    return [(x, min(WALKWAYS[row], y + 1.7)), (x, max(WALKWAYS[row + 1], y - 1.7))]


def looked_at(p, facing):
    """Tables in the order of how well they fit a harvest from `p` (a reading) looking toward `facing`:
    [(how badly it fits, table)]."""
    x, y = body(p, facing)
    out = []
    for i, (tx, ty) in enumerate(TABLES):
        off = abs((math.degrees(math.atan2(tx - x, ty - y)) - facing + 180) % 360 - 180)
        out.append((min(off, 90) + 25 * max(0.0, math.hypot(tx - x, ty - y) - 2.0), i))
    return sorted(out)


def way_length(a, b):
    way = [a, *room_path(a, b)]
    return sum(math.dist(p, q) for p, q in zip(way, way[1:]))


def _cross(a, b, c, d):
    """Do the lines a-b and c-d cross?"""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def clear(a, b):
    return not any(_cross(a, b, c, d) for c, d in WALLS)


def room_path(a, b):
    """Points to walk through from a to b, b last. Just [b] when nothing is in between."""
    if clear(a, b):
        return [tuple(b)]
    pts = [tuple(a), *CORNERS, tuple(b)]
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
                d = best[i][0] + math.dist(pts[i], pts[j])
                if j not in best or d < best[j][0]:
                    best[j] = (d, i)
    way, i = [], len(pts) - 1
    while i:
        way.append(pts[i])
        i = best[i][1]
    return way[::-1]


# ---------------------------------------------------------------- the house
# Doors: "a" is where to stand to open it on the way out, "b" where to close it again on the other side, each with
# the way to face (degrees, 0 = up). Safes: every place where one can stand; which of them a player really has is
# found out on the first trip. This is the house: the trailer is built differently and has no way here yet (its
# door isn't where the house's front door is, so the bot finds no door there, and comes back).
HOUSE = [
    {"walk": (22.9, 18.6)}, {"walk": (23.2, 16.6)}, {"walk": (23.4, 13.4)},
    {"door": {"a": (23.5, 10.8, 179), "b": (23.8, 6.1, -2)}, "name": "grow room door"},
    {"walk": (20.9, 5.1)}, {"walk": (18.3, 4.3)}, {"walk": (16.4, 3.7)}, {"walk": (13.9, 2.8)}, {"walk": (11.3, 2.0)},
    {"walk": (8.7, 1.1)}, {"walk": (6.1, 0.3)}, {"walk": (3.4, 0.4)}, {"walk": (0.9, 1.3)}, {"walk": (-1.4, 2.5)},
    {"walk": (-3.8, 3.6)}, {"walk": (-6.5, 4.4)},
    {"door": {"a": (-9.5, 4.9, -90), "b": (-14.1, 4.9, 49)}, "name": "front door"},
    {"walk": (-16.6, 6.0)},
    {"safe": (-18.7, 6.9, -64), "name": "living room"},
    {"walk": (-18.4, 4.3)},
    {"door": {"a": (-17.5, 1.3, 165), "b": (-18.2, -1.8, 74)}, "name": "garage door"},
    {"walk": (-17.0, -3.0)},
    {"safe": (-14.9, -2.9, 29), "name": "garage 1"},
    {"safe": (-12.6, -3.5, -12), "name": "garage 2"},
    {"safe": (-11.5, -3.6, -3), "name": "garage 3"},
    {"walk": (-14.4, -3.0)}, {"walk": (-17.1, -3.4)},
    {"safe": (-18.3, -4.2, -24), "name": "garage 4"},
    {"safe": (-19.4, -4.4, -2), "name": "garage 5"},
]
SLOTS = [s["name"] for s in HOUSE if "safe" in s]
