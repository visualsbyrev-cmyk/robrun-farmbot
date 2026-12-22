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
# The words were cut out at 2560x1440. At 1920x1080 the same words are drawn softer and score 0.85-0.95 instead
# of 0.98+: with the old limit of 0.90 the bot read "Close" on only half of its looks there, so it opened the
# grow room's door and then couldn't see that it was open (2026-12-19, a clanmate). Each word is now also tried
# a little softened. Over 180 prompts at five levels of softness: the right word >= 0.82, a wrong one <= 0.80,
# and the right one always at least 0.08 ahead.
THRESH = 0.81
LEAD = 0.05        # the best word must be this far ahead of the next one ("Open" and "Close" must never mix up)
TAIL_MAX = 20      # bright px allowed right after a word (real prompts: 0; GROW TABLE: >= 210)
NIGHTSTANDS = ("small_nightstand", "medium_nightstand", "large_nightstand")
SAFES = ("small_safe", "medium_safe", "large_safe", *NIGHTSTANDS)   # everything the bot can put weed in
SOFT = {id(t): cv2.GaussianBlur(t, (0, 0), 0.7) for t in (*HEADERS.values(), *BUTTONS.values())}
NIGHTSTAND = _t("large_nightstand")
NIGHTSTAND_NATIVE = _t("nightstand_native")
# A nightstand's title is two words, read one by one: the size (cut from the safes' titles) and NIGHTSTAND
SIZES = {"small": HEADERS["small_safe"][:, :38], "medium": HEADERS["medium_safe"][:, :47], "large": NIGHTSTAND_NATIVE[:, :37]}
NIGHTSTAND_WORDS = [t[:, 39:] for t in (NIGHTSTAND_NATIVE, NIGHTSTAND)]
WORD_THRESH = 0.80


def _word(g, templates, x0, x1):
    """Best (score, x) of a title word that starts between x0 and x1, as drawn or a little softened."""
    h, w = templates[0].shape
    y = HEAD_AT[1]
    roi = g[y - 10:y + h + 10, x0:x1 + w]
    best = (0.0, 0)
    for t in templates:
        for v in (t, cv2.GaussianBlur(t, (0, 0), 0.7)):
            _, s, _, loc = cv2.minMaxLoc(cv2.matchTemplate(roi, v, cv2.TM_CCOEFF_NORMED))
            best = max(best, (float(s), x0 + loc[0]))
    return best


def nightstand_size(g):
    """"small", "medium" or "large" when the prompt's title is a nightstand's, else None."""
    x = HEAD_AT[0]
    s, at = _word(g, NIGHTSTAND_WORDS, x + 25, x + 65)
    if s < WORD_THRESH:
        return None
    found = {}
    for k, t in SIZES.items():  # the size stands right before the word
        start = at - t.shape[1] - 2
        found[k] = _word(g, [t], max(0, start - 5), start + 6)[0]
    k = max(found, key=found.get)
    return k if found[k] >= WORD_THRESH else None


def nightstand_open_prompt(g):
    """Which nightstand's prompt says Open ("small_nightstand", ...), or None. Allows for a small shift in the HUD,
    but requires both the title and Open."""
    def matches(template, x, y, threshold):
        h, w = template.shape
        roi = g[y-10:y+h+10, x-14:x+w+14]
        return cv2.minMaxLoc(cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED))[1] >= threshold
    if not matches(BUTTONS["open"], *BTN_AT, 0.77):
        return None
    size = nightstand_size(g)
    if size is None and (matches(NIGHTSTAND_NATIVE, *HEAD_AT, 0.88) or matches(NIGHTSTAND, *HEAD_AT, 0.80)):
        size = "large"
    return size and f"{size}_nightstand"


def _best(g, words, at):
    """Best-matching word at the spot, and its score. A word only counts when nothing bright follows it:
    "GROW TABLE" scores 0.77 against DOOR (the O's), but its header goes on where DOOR's ends."""
    x, y = at
    best, best_s, next_s = None, 0.0, 0.0
    for k, t in words.items():
        h, w = t.shape
        roi = g[y - SLACK:y + h + SLACK, x - SLACK:x + w + SLACK]
        _, s, _, loc = max((cv2.minMaxLoc(cv2.matchTemplate(roi, v, cv2.TM_CCOEFF_NORMED)) for v in (t, SOFT[id(t)])),
                           key=lambda m: m[1])
        end = x - SLACK + loc[0] + w
        tail = g[y - 2:y + h + 2, end + 3:end + 40]
        if int((tail > 175).sum()) > TAIL_MAX:
            s = min(s, THRESH - 0.01)  # more text after it: a different, longer word
        if s > best_s:
            best, best_s, next_s = k, float(s), best_s
        else:
            next_s = max(next_s, float(s))
    return (best if best_s >= THRESH and best_s - next_s >= LEAD else None), best_s


def read(img):
    """(header, button): e.g. ("door", "open"); None for a part that isn't showing (or isn't known)."""
    if img.shape[1] != 1430:
        img = cv2.resize(img, (1430, 804), interpolation=cv2.INTER_AREA)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    head, _ = _best(g, HEADERS, HEAD_AT)
    btn, _ = _best(g, BUTTONS, BTN_AT)
    if head is None:
        stand = nightstand_open_prompt(g)
        if stand:
            return stand, "open"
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


def cabinet_right_of_aim(img):
    """Only used at the taught depth and heading, never to authorize interaction."""
    crop = cv2.cvtColor(img[265:590, 850:1240], cv2.COLOR_BGR2GRAY)
    edge = cv2.imread(os.path.join(HERE, "templates", "nightstand_right_edge.png"), 0)
    if edge is None:
        return False
    # Perspective changes the visible edge size even within the arrival tolerance.
    # Keep the same confidence requirement for each size.
    for scale in (1.0, 1.10, 0.90, 1.05, 0.95):
        ref = edge if scale == 1 else cv2.resize(edge, None, fx=scale, fy=scale)
        if cv2.minMaxLoc(cv2.matchTemplate(crop, ref, cv2.TM_CCOEFF_NORMED))[1] >= 0.84:
            return True
    return False
