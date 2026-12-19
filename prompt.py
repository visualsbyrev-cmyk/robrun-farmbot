"""Reads the game's interaction prompt: the small panel right of the crosshair that says what pressing the
interact key would do, e.g. "DOOR / Open", "DOOR / Close", "MEDIUM SAFE / Open", "GATE / Press".

It always sits at the same spot in the 1430x804 detection frame (measured on a recorded walk through the
house: header text at (775, 454), button text at (794, 489)), so each word is a small text template
matched around that spot. Doors are the reason this exists: "Open" means the door is shut, "Close" means
it's open, so the bot can check a door really closed before it walks away (an open door lets raiders in).
"""
import os

import cv2

HERE = os.path.dirname(os.path.abspath(__file__))


def _t(name):
    return cv2.imread(os.path.join(HERE, "templates", f"prompt_{name}.png"), cv2.IMREAD_GRAYSCALE)


HEADERS = {k: _t(k) for k in ("door", "small_safe", "medium_safe", "large_safe", "gate")}
BUTTONS = {k: _t(k) for k in ("open", "close", "press")}
HEAD_AT, BTN_AT = (775, 454), (794, 489)
SLACK = 3          # px of search around each spot
THRESH = 0.90      # real prompts score >= 0.98; anything else <= 0.77 (tests/test_prompt.py)
TAIL_MAX = 20      # bright px allowed right after a word (real prompts: 0; GROW TABLE: >= 210)
SAFES = ("small_safe", "medium_safe", "large_safe", "large_nightstand")
NIGHTSTAND = _t("large_nightstand")
NIGHTSTAND_NATIVE = _t("nightstand_native")


def nightstand_open_prompt(g):
    """Allow for a small shift in the HUD, but require both the title and Open."""
    def matches(template, x, y, threshold):
        h, w = template.shape
        roi = g[y-10:y+h+10, x-14:x+w+14]
        return cv2.minMaxLoc(cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED))[1] >= threshold
    return (matches(BUTTONS["open"], *BTN_AT, 0.77)
            and (matches(NIGHTSTAND_NATIVE, *HEAD_AT, 0.88) or matches(NIGHTSTAND, *HEAD_AT, 0.80)))


def _best(g, words, at):
    """Best-matching word at the spot, and its score. A word only counts when nothing bright follows it:
    "GROW TABLE" scores 0.77 against DOOR (the O's), but its header goes on where DOOR's ends."""
    x, y = at
    best, best_s = None, 0.0
    for k, t in words.items():
        h, w = t.shape
        roi = g[y - SLACK:y + h + SLACK, x - SLACK:x + w + SLACK]
        _, s, _, loc = cv2.minMaxLoc(cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED))
        end = x - SLACK + loc[0] + w
        tail = g[y - 2:y + h + 2, end + 3:end + 40]
        if int((tail > 175).sum()) > TAIL_MAX:
            s = min(s, THRESH - 0.01)  # more text after it: a different, longer word
        if s > best_s:
            best, best_s = k, float(s)
    return (best if best_s >= THRESH else None), best_s


def read(img):
    """(header, button): e.g. ("door", "open"); None for a part that isn't showing (or isn't known)."""
    if img.shape[1] != 1430:
        img = cv2.resize(img, (1430, 804), interpolation=cv2.INTER_AREA)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    head, _ = _best(g, HEADERS, HEAD_AT)
    btn, _ = _best(g, BUTTONS, BTN_AT)
    if head is None and nightstand_open_prompt(g):
        return "large_nightstand", "open"
    return head, btn


def scores(img):
    """Best word and score for each part (for tests and tuning)."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return _best(g, HEADERS, HEAD_AT), _best(g, BUTTONS, BTN_AT)


def door_state(img):
    """'shut' (prompt says Open), 'open' (says Close), or None (no door prompt in view)."""
    head, btn = read(img)
    if head != "door":
        return None
    return {"open": "shut", "close": "open"}.get(btn)
