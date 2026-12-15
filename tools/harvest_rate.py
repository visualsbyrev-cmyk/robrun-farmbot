"""Harvests per hour from the saved frames (one *_pre_e.jpg per E press), independent of restarts.
  python tools/harvest_rate.py [since HH:MM] [until HH:MM]   (today's date)"""
import glob, os, sys, time, datetime as dt
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def ts(hm, day=None):
    d = day or dt.date.today(); h, m = map(int, hm.split(":")); return dt.datetime(d.year, d.month, d.day, h, m).timestamp()
since = ts(sys.argv[1]) if len(sys.argv) > 1 else time.time() - 3600
until = ts(sys.argv[2]) if len(sys.argv) > 2 else time.time()
es = sorted(t for f in glob.glob(os.path.join(HERE, "runs", "2*", "*_pre_e.jpg"))
            if since <= (t := os.path.getmtime(f)) <= until)
# one E press per harvest; a re-press within 25 s is the same harvest
n = sum(1 for i, t in enumerate(es) if i == 0 or t - es[i - 1] > 25)
hrs = (until - since) / 3600
print(f"{time.strftime('%H:%M', time.localtime(since))}-{time.strftime('%H:%M', time.localtime(until))}: "
      f"{n} harvests in {hrs:.2f} h = {n / hrs:.1f}/h")
