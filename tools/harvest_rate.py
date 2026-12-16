"""Harvests per hour from the saved frames (one *_pre_e.jpg per E press), independent of restarts.
  python tools/harvest_rate.py [since HH:MM] [until HH:MM]   (today's date)
E presses at the safe also save a *_pre_e.jpg: those are recognised by the LARGE SAFE prompt and left out.
Neighbouring tables can be harvested 10-16 s apart, so only presses under 9 s apart count as one harvest.
Checked against the bot's own ">>> harvest N" log lines: 82 of 82 on 2026-12-15 07:19-13:14."""
import glob, os, sys, time, datetime as dt
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cv2, inventory
def ts(hm, day=None):
    d = day or dt.date.today(); h, m = map(int, hm.split(":")); return dt.datetime(d.year, d.month, d.day, h, m).timestamp()
since = ts(sys.argv[1]) if len(sys.argv) > 1 else time.time() - 3600
until = ts(sys.argv[2]) if len(sys.argv) > 2 else time.time()
es = []
for f in glob.glob(os.path.join(HERE, "runs", "2*", "*_pre_e.jpg")):
    t = os.path.getmtime(f)
    if not since <= t <= until:
        continue
    img = cv2.imread(f)
    if img is None or inventory.safe_prompt(img) or inventory.safe_open(img):
        continue
    es.append(t)
es.sort()
n = sum(1 for i, t in enumerate(es) if i == 0 or t - es[i - 1] > 9)
hrs = (until - since) / 3600
print(f"{time.strftime('%H:%M', time.localtime(since))}-{time.strftime('%H:%M', time.localtime(until))}: "
      f"{n} harvests in {hrs:.2f} h = {n / hrs:.1f}/h")
