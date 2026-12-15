"""Control the running app like its buttons do: python tools/appctl.py status|stop|start|pause|resume"""
import json, re, sys, urllib.request
BASE = None
for port in (47840, 47841, 47842):
    try:
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3).read().decode()
        if "Rob Run Farm Bot" in html:
            BASE = f"http://127.0.0.1:{port}"; break
    except Exception:
        pass
if not BASE:
    sys.exit("app not running")
TOKEN = re.search(r'const TOKEN = "([^"]+)"', html)[1]
def api(path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"X-App-Token": TOKEN, "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=60).read())
cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
if cmd == "status":
    s = api("/api/status"); print(s["state"], "| harvests", s["harvests"], "| deposits", s["deposits"], "| safe", s["safe_value"], "|", s["feed"][0]["text"] if s["feed"] else "")
else:
    print(api("/api/" + cmd, {}))
