"""UI Automation: read a window's accessibility tree and act on elements
without focus or mouse movement. Must only be called from the single COM
worker thread (see server.py)."""
from __future__ import annotations

import itertools
from typing import Callable

import uiautomation as auto

auto.SetGlobalSearchTimeout(2)

_ids = itertools.count(1)
_cache: dict[int, auto.Control] = {}
_owner: dict[int, int] = {}          # element id -> window it was read from (one Claude per window)
_CACHE_MAX = 6000


def _remember(ctrl: auto.Control, hwnd: int) -> int:
    eid = next(_ids)
    _cache[eid] = ctrl
    _owner[eid] = hwnd
    if len(_cache) > _CACHE_MAX:
        for k in list(_cache)[: len(_cache) - _CACHE_MAX]:
            del _cache[k]
            _owner.pop(k, None)
    return eid


def owner(eid: int) -> int:
    """The window an element id was read from (0 if unknown)."""
    return _owner.get(eid, 0)


def get(eid: int) -> auto.Control:
    ctrl = _cache.get(eid)
    if ctrl is None:
        raise ValueError(f"Unknown element id {eid}. Call get_ui_tree or find_elements again.")
    return ctrl


def _pattern(ctrl, pid):
    try:
        return ctrl.GetPattern(pid)
    except Exception:
        return None


def _value(ctrl) -> str | None:
    p = _pattern(ctrl, auto.PatternId.ValuePattern)
    if p is not None:
        try:
            v = p.Value
            return v if v else None
        except Exception:
            return None
    return None


def _toggle_state(ctrl) -> str | None:
    p = _pattern(ctrl, auto.PatternId.TogglePattern)
    if p is None:
        return None
    try:
        return {0: "off", 1: "on", 2: "mixed"}.get(p.ToggleState)
    except Exception:
        return None


def describe(ctrl, to_shot: Callable[[int, int], tuple[int, int]]) -> dict:
    """to_shot maps screen px -> screenshot px."""
    d: dict = {"type": ctrl.ControlTypeName.replace("Control", "")}
    name = ctrl.Name
    if name:
        d["name"] = name[:200]
    aid = ctrl.AutomationId
    if aid and not aid.isdigit():
        d["aid"] = aid[:80]
    v = _value(ctrl)
    if v is not None:
        d["value"] = v[:300]
    t = _toggle_state(ctrl)
    if t:
        d["toggle"] = t
    try:
        if not ctrl.IsEnabled:
            d["disabled"] = True
    except Exception:
        pass
    try:
        r = ctrl.BoundingRectangle
        if r.width() > 0 and r.height() > 0:
            x0, y0 = to_shot(r.left, r.top)
            x1, y1 = to_shot(r.right, r.bottom)
            d["box"] = [x0, y0, x1, y1]
            d["center"] = [(x0 + x1) // 2, (y0 + y1) // 2]
    except Exception:
        pass
    return d


def _fmt(eid: int, d: dict, depth: int) -> str:
    parts = [f"[{eid}] {d['type']}"]
    if "name" in d:
        parts.append(repr(d["name"]))
    if "aid" in d:
        parts.append(f"aid={d['aid']}")
    if "value" in d:
        parts.append(f"value={d['value']!r}")
    if "toggle" in d:
        parts.append(f"toggle={d['toggle']}")
    if d.get("disabled"):
        parts.append("disabled")
    if "center" in d:
        parts.append(f"@{d['center'][0]},{d['center'][1]}")
    return "  " * depth + " ".join(parts)


_BORING = {"Pane", "Group", "Custom"}


def tree(hwnd: int, to_shot, max_depth: int = 12, max_nodes: int = 400,
         include_offscreen: bool = False) -> str:
    root = auto.ControlFromHandle(hwnd)
    if root is None:
        raise RuntimeError("UI Automation could not attach to this window.")
    lines: list[str] = []
    count = 0
    for ctrl, depth in auto.WalkControl(root, includeTop=True, maxDepth=max_depth):
        if count >= max_nodes:
            lines.append(f"... truncated at {max_nodes} nodes (raise max_nodes or use find_elements)")
            break
        try:
            if not include_offscreen and depth > 0 and ctrl.IsOffscreen:
                continue
            d = describe(ctrl, to_shot)
        except Exception:
            continue
        # skip unnamed structural containers to keep the tree readable
        if depth > 0 and d["type"] in _BORING and "name" not in d and "value" not in d:
            continue
        lines.append(_fmt(_remember(ctrl, hwnd), d, depth))
        count += 1
    return "\n".join(lines)


def find(hwnd: int, to_shot, text: str | None = None, control_type: str | None = None,
         limit: int = 30, exact: bool = False) -> str:
    root = auto.ControlFromHandle(hwnd)
    needle = (text or "").lower()
    ctype = (control_type or "").lower().replace("control", "")
    lines = []
    for ctrl, _depth in auto.WalkControl(root, includeTop=False, maxDepth=40):
        try:
            tname = ctrl.ControlTypeName.lower().replace("control", "")
            if ctype and tname != ctype:
                continue
            if needle and exact:
                if (ctrl.Name or "").lower() != needle:
                    continue
            elif needle:
                hay = f"{ctrl.Name} {ctrl.AutomationId} {_value(ctrl) or ''}".lower()
                if needle not in hay:
                    continue
            d = describe(ctrl, to_shot)
        except Exception:
            continue
        lines.append(_fmt(_remember(ctrl, hwnd), d, 0))
        if len(lines) >= limit:
            break
    return "\n".join(lines) if lines else "No matching elements."


def invoke(eid: int, action: str = "default") -> str:
    """action: default | invoke | toggle | select | expand | collapse | focus"""
    ctrl = get(eid)
    P = auto.PatternId
    tries = {
        "invoke": [(P.InvokePattern, lambda p: p.Invoke())],
        "toggle": [(P.TogglePattern, lambda p: p.Toggle())],
        "select": [(P.SelectionItemPattern, lambda p: p.Select())],
        "expand": [(P.ExpandCollapsePattern, lambda p: p.Expand())],
        "collapse": [(P.ExpandCollapsePattern, lambda p: p.Collapse())],
    }
    if action == "focus":
        ctrl.SetFocus()
        return "focused"
    order = tries.get(action) or [
        (P.InvokePattern, lambda p: p.Invoke()),
        (P.TogglePattern, lambda p: p.Toggle()),
        (P.SelectionItemPattern, lambda p: p.Select()),
        (P.ExpandCollapsePattern,
         lambda p: p.Collapse() if p.ExpandCollapseState == 1 else p.Expand()),
        (P.LegacyIAccessiblePattern, lambda p: p.DoDefaultAction()),
    ]
    for pid, fn in order:
        p = _pattern(ctrl, pid)
        if p is not None:
            fn(p)
            return f"ok via {auto.PatternIdNames.get(pid, pid)}"
    raise RuntimeError(
        f"Element supports no '{action}' pattern. Use click() at its center instead.")


def set_text(eid: int, text: str) -> str:
    ctrl = get(eid)
    p = _pattern(ctrl, auto.PatternId.ValuePattern)
    if p is None:
        raise RuntimeError("Element has no ValuePattern (not an editable field). "
                           "Click it, then use type_text instead.")
    if p.IsReadOnly:
        raise RuntimeError("Element is read-only.")
    p.SetValue(text)
    return "ok"


def get_text(eid: int) -> str:
    ctrl = get(eid)
    tp = _pattern(ctrl, auto.PatternId.TextPattern)
    if tp is not None:
        try:
            return tp.DocumentRange.GetText(200_000)
        except Exception:
            pass
    v = _value(ctrl)
    if v is not None:
        return v
    return ctrl.Name or ""


def label(eid: int) -> str:
    try:
        c = get(eid)
        name = (c.Name or "").strip().replace("\n", " ")
        kind = c.ControlTypeName.replace("Control", "")
        return f"{kind} '{name[:60]}'" if name else kind
    except Exception:
        return ""


def element_center_screen(eid: int) -> tuple[int, int]:
    r = get(eid).BoundingRectangle
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2
