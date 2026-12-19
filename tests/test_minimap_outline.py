"""Finding our own building on the minimap: neighbours next door, 1920x1080's browner lines, cut-off corners."""
import math
import os
import sys
import unittest
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import learned  # noqa: E402
import minimap  # noqa: E402

GROUND = (87, 138, 174)
W, H = learned.OUTLINE


def corners(cx, cy, deg, w=W, h=H):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return [(cx + x * c - y * s, cy + x * s + y * c) for x, y in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))]


def picture(heading, others=(), color=(222, 228, 232), at=learned.ROOM, base=0.0):
    """The minimap with the player at `at` in a base facing `base`, looking toward `heading`. `others`: more
    buildings, (right, up, turned) of their middle seen from ours. Returns (frame, true centre, true angle)."""
    big = 4
    mm = np.full((134 * big, 157 * big, 3), GROUND, np.uint8)
    a = math.radians(base - heading)

    def screen(q):  # building coordinates (right, up) -> minimap px, player in the middle
        x, y = q[0] - at[0], q[1] - at[1]
        return (minimap.PLAYER[0] + x * math.cos(a) + y * math.sin(a), minimap.PLAYER[1] + x * math.sin(a) - y * math.cos(a))

    def draw(poly, gaps=False):
        p = [np.array(screen(q)) for q in poly]
        for i in range(4):
            u, v = p[i], p[(i + 1) % 4]
            parts = ((0, .42), (.62, 1)) if gaps and i == 1 else ((0, 1),)  # the front has a gateway
            for s, e in parts:
                cv2.line(mm, tuple(int(k) for k in (u + (v - u) * s) * big), tuple(int(k) for k in (u + (v - u) * e) * big), color, 2 * big, cv2.LINE_AA)
    draw(corners(0, 0, 0), gaps=True)
    for x, y, t in others:
        draw(corners(x, y, t))
    c = screen((24, -14))  # the white block and the icons that sit on it
    cv2.rectangle(mm, tuple(int((k - 6) * big) for k in c), tuple(int((k + 6) * big) for k in c), (215, 215, 215), -1)
    for q, r in (((0, 0), 9), (at, 9)):
        cv2.circle(mm, tuple(int(k * big) for k in screen(q)), r * big, (40, 255, 190), -1)
    frame = np.zeros((804, 1430, 3), np.uint8)
    x0, y0, x1, y1 = minimap.MM
    frame[y0:y1, x0:x1] = cv2.resize(mm, (157, 134), interpolation=cv2.INTER_AREA)
    return frame, screen((0, 0)), math.degrees(a) % 180


class TestOutline(unittest.TestCase):
    def setUp(self):
        for name, value in (("outline_wh", lambda: None), ("base_dir", lambda: None)):
            p = mock.patch.object(learned, name, value)
            p.start()
            self.addCleanup(p.stop)

    def right(self, frame, centre, angle, msg, tol=2.0):
        o = minimap.outline(frame)
        self.assertIsNotNone(o, msg)
        self.assertLess(math.dist(o[:2], centre), tol, msg)
        self.assertLess(abs((o[2] - angle + 90) % 180 - 90), 4, msg)

    def test_alone_whichever_way_we_look(self):
        for h in range(0, 360, 10):
            self.right(*picture(h), f"heading {h}")

    def test_a_neighbour_next_door(self):
        """A clanmate's base: the neighbour's corner 25 px behind ours came into view when the bot turned."""
        for other in ((-36, -86, 25), (0, -80, 0), (95, 20, 80), (20, 75, 0), (-90, 30, 60)):
            for h in range(0, 360, 15):
                self.right(*picture(h, [other]), f"neighbour {other}, heading {h}")

    def test_neighbours_on_two_sides(self):
        for h in range(0, 360, 15):
            self.right(*picture(h, [(0, -80, 0), (100, 10, 90)]), f"heading {h}")

    def test_browner_lines_at_1920x1080(self):
        for h in range(0, 360, 15):
            self.right(*picture(h, [(-36, -86, 25)], color=(172, 203, 226)), f"heading {h}")

    def test_nothing_rather_than_something_wrong(self):
        with mock.patch.object(learned, "base_dir", lambda: 0.0):
            blank = np.zeros((804, 1430, 3), np.uint8)
            self.assertIsNone(minimap.outline(blank))
            x0, y0, x1, y1 = minimap.MM
            blank[y0:y1, x0:x1] = GROUND
            cv2.rectangle(blank, (x0 + 20, y0 + 20), (x0 + 60, y0 + 110), (230, 230, 230), 2)  # some other white box
            self.assertIsNone(minimap.outline(blank))

    def test_fast_enough_for_every_frame(self):
        import time
        f = picture(40, [(0, -80, 0), (100, 10, 90)])[0]
        t = time.perf_counter()
        for _ in range(20):
            minimap.outline(f)
        self.assertLess((time.perf_counter() - t) / 20, 0.05)


if __name__ == "__main__":
    unittest.main()
