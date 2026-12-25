"""One-click start: makes sure the WindowPilot engine is running, then starts the farm bot.

  .venv\\Scripts\\python.exe run.py                 # farm (same options as farm.py)
  .venv\\Scripts\\python.exe run.py --check-bag     # any farm.py option works

The engine (windowpilot/engine/server.py) takes screenshots of the game and sends it keys/mouse.
If the WindowPilot app is already open, its engine is used; otherwise one is started here in the
background and stops when the bot stops. No Node.js / Electron needed.
"""
import os
import secrets
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
WP_HOME = os.path.join(os.path.expanduser("~"), ".windowpilot")
TOKEN_FILE = os.path.join(WP_HOME, "token")
PORT = 47823
ENGINE_WAIT = 90  # s. It takes 2-5; much longer the first time after an update on a busy PC
ENGINE_CANDIDATES = [
    os.path.join(HERE, "windowpilot", "engine", "server.py"),
    os.path.join(os.path.expanduser("~"), "Downloads", "WindowPilot", "engine", "server.py"),
]


def token() -> str:
    os.makedirs(WP_HOME, exist_ok=True)
    try:
        t = open(TOKEN_FILE, encoding="utf-8").read().strip()
        if len(t) >= 20:
            return t
    except OSError:
        pass
    t = secrets.token_urlsafe(32)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(t)
    return t


def healthy(tok: str) -> bool:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/health", headers={"Authorization": f"Bearer {tok}"})
    try:
        with urllib.request.urlopen(req, timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def start_engine(tok: str):
    engine = next((p for p in ENGINE_CANDIDATES if os.path.exists(p)), None)
    if engine is None:
        sys.exit("WindowPilot engine not found (expected windowpilot\\engine\\server.py next to run.py).")
    log = open(os.path.join(WP_HOME, "engine.log"), "a", encoding="utf-8")
    env = dict(os.environ, WP_TOKEN=tok, PYTHONUNBUFFERED="1")
    proc = subprocess.Popen([sys.executable, engine, "--port", str(PORT), "--parent", str(os.getpid())],
                            env=env, stdout=log, stderr=log, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    until = time.monotonic() + ENGINE_WAIT
    while time.monotonic() < until:
        time.sleep(0.25)
        if healthy(tok):
            return proc
        if proc.poll() is not None:
            break
    sys.exit(f"The WindowPilot engine didn't start. See {os.path.join(WP_HOME, 'engine.log')}")


def main():
    tok = token()
    engine = None
    if healthy(tok):
        print("WindowPilot engine: already running")
    else:
        print("WindowPilot engine: starting...")
        engine = start_engine(tok)
        print("WindowPilot engine: ready")
    print("Open ROB RUN, stand in your grow room, then keep your hands off. F8 = stop, Pause/Break = pause.\n")
    sys.argv = [os.path.join(HERE, "farm.py")] + (sys.argv[1:] or ["--max-harvests", "500", "--fast-harvest"])
    try:
        import runpy
        runpy.run_path(os.path.join(HERE, "farm.py"), run_name="__main__")
    finally:
        if engine is not None:
            engine.terminate()


if __name__ == "__main__":
    main()
