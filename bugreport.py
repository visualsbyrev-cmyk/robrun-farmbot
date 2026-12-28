"""One zip with what's needed to find out why the bot misbehaved: the app's "Send report" button.

What goes in: the bot's logs, the settings, what it learned about the base, and screenshots of the game from
the last minutes. Small enough to drop into a Discord message (under 10 MB). The PC's user name, computer name
and the access tokens are taken out of every text file. The screenshots are the game as it looked: player name,
chat and base are in them, which the app says before making it. It goes to the developer's private report box
when the player presses Send, never by itself; only if that fails does the zip land on the Desktop.
"""
import glob
import json
import os
import re
import socket
import sys
import time
import zipfile

import runfiles

LIMIT = 9_300_000     # bytes: Discord's free limit is 10 MB
TEXT_LIMIT = 400_000  # of each log, from its end
SHARP = 8             # newest screenshots kept exactly as they were
EVERY = 15.0          # s between the older ones
BACK = 12 * 60.0      # s: how far back the screenshots go


# Where reports go. It hands out an address that takes one zip for ten minutes: the app has no key to the box, and
# nobody can read or list reports with what's in here.
REPORT_BOX = "https://robrun-reports.vercel.app/api/report"


class NotSent(Exception):
    """The report box said no, with a reason worth showing."""


def send(path, version, box=REPORT_BOX):
    """Upload the zip. Returns the report's number; raises if it didn't arrive."""
    import urllib.error
    import urllib.request as ur
    import netsafe
    agent = {"User-Agent": f"RobRunFarmBot/{version}"}
    with open(path, "rb") as f:
        data = f.read()
    ask = ur.Request(box, json.dumps({"size": len(data), "version": version}).encode(), {**agent, "Content-Type": "application/json"})
    try:
        with netsafe.urlopen(ask, timeout=25) as r:
            to = json.loads(r.read(20_000))
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read(5_000)).get("error")
        except (ValueError, AttributeError):
            why = None
        raise NotSent(str(why or f"the report box answered {e.code}")[:120])
    url = str(to["url"])
    if not url.startswith("https://"):
        raise NotSent("the report box gave a strange address")
    put = ur.Request(url, data, {**agent, **{str(k): str(v) for k, v in to.get("headers", {}).items()}}, method="PUT")
    try:
        with netsafe.urlopen(put, timeout=180) as r:
            r.read()
    except urllib.error.HTTPError as e:
        raise NotSent(f"the upload was refused ({e.code})")
    return str(to.get("id", "?"))[:20]


def redactor(secrets=()):
    """A function that takes names and tokens out of text."""
    home = os.path.expanduser("~")
    user, host = os.path.basename(home), socket.gethostname()
    swaps = []
    for s in secrets:
        if s and len(s) >= 8:
            swaps.append((re.escape(s), "<token>"))
    for form in (home, home.replace("\\", "\\\\"), home.replace("\\", "/")):
        swaps.append((re.escape(form), "<home>"))
    if len(user) >= 3:
        swaps.append((rf"(?<![A-Za-z0-9]){re.escape(user)}(?![A-Za-z0-9])", "<user>"))
    if len(host) >= 3:
        swaps.append((rf"(?<![A-Za-z0-9]){re.escape(host)}(?![A-Za-z0-9])", "<pc>"))
    rx = [(re.compile(a, re.I), b) for a, b in swaps]

    def clean(text):
        for r, b in rx:
            text = r.sub(b, text)
        return text
    return clean


def pick_frames(files, now=None):
    """Which screenshots to send, most useful first: the newest few, then anything that shows trouble, then one
    every EVERY s over the last BACK s. `files`: [(time taken, path)]."""
    files = sorted(files, reverse=True)
    if not files:
        return []
    end = files[0][0] if now is None else now
    out = [p for _, p in files[:SHARP]]
    for t, p in files[SHARP:]:
        if re.search(r"_(hurt|dead|lost)\.jpg$", p) and p not in out:
            out.append(p)
    last = files[min(SHARP, len(files)) - 1][0]
    for t, p in files[SHARP:]:
        if end - t > BACK:
            break
        if last - t >= EVERY:
            last = t
            if p not in out:
                out.append(p)
    return out


def tail(path, limit=TEXT_LIMIT):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - limit))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return None


def desktop():
    """The real Desktop folder (OneDrive moves it)."""
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(300)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and os.path.isdir(buf.value):
            return buf.value
    except Exception:
        pass
    return os.path.expanduser("~")


def whole(path):
    with open(path, "rb") as f:
        return f.read()


def shrink(path):
    """The screenshot, same size in pixels, smaller file (the bot's own detection still works on it)."""
    import cv2
    img = cv2.imread(path)
    if img is None:
        return None
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 55])
    return buf.tobytes() if ok else None


def make(here, facts, secrets=(), out_dir=None, now=None, limit=LIMIT):
    """Write the zip. `facts`: anything worth knowing (version, state, error, ...). Returns its path."""
    now = now or time.time()
    runs = os.path.join(here, "runs")
    clean = redactor(secrets)
    out = os.path.join(out_dir or desktop(), time.strftime("RobRunBot-report-%Y%m%d-%H%M%S.zip", time.localtime(now)))
    texts = {}
    for name in ("live.log", "live.err", "walk.log", "app.log"):
        texts[name] = tail(os.path.join(runs, name))
    for p in sorted(glob.glob(os.path.join(runs, "old_logs", "*.*")))[-6:]:
        texts["earlier/" + os.path.basename(p)] = tail(p, TEXT_LIMIT // 2)
    texts["engine.log"] = tail(os.path.join(os.path.expanduser("~"), ".windowpilot", "engine.log"), 60_000)
    # the .bak files are the base from before the last "Forget my base"
    for name in ("settings.json", "farm_setup.json", "learned.json", "schedule.json", "farm_setup2.json", "schedule2.json", "learned.json.bak", "schedule.json.bak"):
        texts[name] = tail(os.path.join(here, name), 2_000_000)
    info = {"made": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), "windows": "{}.{}.{}".format(*sys.getwindowsversion()[:3]),
            "python": sys.version.split()[0], **facts}
    texts["report.json"] = json.dumps(info, indent=1, default=str)

    dirs = runfiles.run_dirs(runs)
    found = []
    for d in dirs[-2:]:  # the last run, and the one before it (an automatic restart makes a new folder)
        for f in glob.glob(os.path.join(d, "*.jpg")):
            try:
                found.append((os.path.getmtime(f), f))
            except OSError:
                pass
    frames = pick_frames(found)
    tmp = out + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in texts.items():
            if text:
                z.writestr(name, clean(text))
        for i, f in enumerate(frames):
            try:
                data = whole(f) if i < SHARP else shrink(f)
                taken = os.path.getmtime(f)
            except OSError:
                continue
            if not data:
                continue
            if z.fp.tell() + len(data) + 4000 > limit:
                break
            name = time.strftime("%H%M%S_", time.localtime(taken)) + os.path.basename(f)
            z.writestr(zipfile.ZipInfo("screens/" + name, time.localtime(taken)[:6]), data, zipfile.ZIP_STORED)
    os.replace(tmp, out)
    return out


def show(path):
    """Open Explorer with the file selected."""
    import subprocess
    subprocess.Popen(f'explorer /select,"{path}"')
