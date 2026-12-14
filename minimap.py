"""Player position on the property from the HUD minimap.

The minimap is centred on the player and rotates with the camera. The property outline (white
rectangle, ~78x49 px) is fixed in the world, so the outline's centre seen from the player, rotated by
the camera heading, gives the player's world position relative to the building centre.
Outline long-side angle + compass heading is a constant per building (55 deg for the base this was
built on); it is learned per player in learned.py.
"""
import math

import cv2

import learned

MM = (32, 30, 189, 164)       # minimap box in the 1430x804 frame
PLAYER = (78.0, 67.0)         # player arrow inside that box
EDGE_MARGIN = 5               # px of minimap border ignored when fitting the outline


def outline(img):
    x0, y0, x1, y1 = MM
    hsv = cv2.cvtColor(img[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    white = cv2.inRange(hsv, (0, 0, 200), (180, 50, 255))
    # ignore the minimap's own light border (it stretched the fit in 16 of 2392 frames)
    m = EDGE_MARGIN
    white[:m, :] = 0
    white[-m:, :] = 0
    white[:, :m] = 0
    white[:, -m:] = 0
    pts = cv2.findNonZero(white)
    if pts is None or len(pts) < 40:
        return None
    (cx, cy), (w, h), a = cv2.minAreaRect(pts)
    if w < h:
        w, h, a = h, w, a + 90
    size = learned.outline_wh()
    if size:  # this base's building size is known: allow +-25%
        if not (0.75 * size[0] <= w <= 1.25 * size[0] and 0.75 * size[1] <= h <= 1.25 * size[1]):
            return None
    elif not (30 <= w <= 150 and 0.3 <= h / w <= 0.95):
        return None  # outline partly off the minimap or something else is white
    return cx, cy, a % 180, w, h


def heading_from_outline(a, near_deg):
    """Heading candidates from the outline angle (180 deg ambiguous); pick the one nearest near_deg.
    None until this base's outline angle + heading sum has been learned (needs the compass a few times)."""
    s = learned.angle_sum()
    if s is None:
        return None
    h = (s - a) % 360
    c = [((h + k) + 180) % 360 - 180 for k in (0, 180)]
    return min(c, key=lambda v: abs(((v - near_deg) + 180) % 360 - 180))


def position(img, heading_deg):
    """Player (east, north) in minimap px relative to the building centre, or None."""
    o = outline(img)
    if o is None:
        return None
    cx, cy = o[0], o[1]
    vx, vy = cx - PLAYER[0], cy - PLAYER[1]          # screen: x right, y down; up = camera forward
    h = math.radians(heading_deg)
    e = vx * math.cos(h) - vy * math.sin(h)          # building centre seen from the player, world frame
    n = -vx * math.sin(h) - vy * math.cos(h)
    return -e, -n
