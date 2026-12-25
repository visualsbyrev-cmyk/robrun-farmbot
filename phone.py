"""Telegram: a message on the player's phone when something goes wrong, and buttons to control the bot from there.

Free, and without a server of ours: every player makes their own Telegram bot (@BotFather, about 3 minutes) and
pastes its code into the app. The app then asks Telegram itself for new messages, so nothing on the PC is
opened to the internet. It obeys one chat only: the one that sent the code shown in the app.

telegram.json holds the connection. The bot's code (its "token") is a password: Windows encrypts it for this user,
it never goes into a log, an error message, /api/status or a bug report.
"""
import base64
import collections
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

API = "https://api.telegram.org"
TOKEN_RX = re.compile(r"(?<!\d)(\d{6,14}:[A-Za-z0-9_-]{30,64})(?![A-Za-z0-9_-])")
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # none that look alike
EVERY_H = (1, 3, 6, 12)
SWITCHES = ("raid", "problems", "summary", "control")
RAID_AGAIN_S = 300     # while a raid goes on: this long between two alarms
POLL_S = 50            # Telegram holds a request for new messages this long
STALE_S = 120          # after a gap like this, what was pressed meanwhile is ignored: an old "Start" must not run now
ASK_S = 600            # how long a "Really?" question can be answered
LATE_S = 90            # a message that gets out later than this says when it happened
KEYBOARD = {"keyboard": [[{"text": "📊 Status"}, {"text": "📷 Picture"}],
                         [{"text": "▶️ Start", "style": "success"}, {"text": "⏸ Pause"}, {"text": "⏹ Stop", "style": "danger"}]],
            "resize_keyboard": True, "is_persistent": True}
KEYBOARD_LOOK = {**KEYBOARD, "keyboard": KEYBOARD["keyboard"][:1]}


class TelegramError(Exception):
    """Telegram said no (code: its HTTP code), or couldn't be reached (code 0). Never has the token in it."""
    def __init__(self, code, text, wait=0):
        super().__init__(text)
        self.code, self.wait = code, wait


def call(token, method, data=None, photo=None, timeout=20):
    """One request to Telegram. Returns its result."""
    if photo is None:
        body, kind = json.dumps(data or {}).encode(), "application/json"
    else:
        edge = secrets.token_hex(16)
        parts = [f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'
                 f'{v if isinstance(v, str) else json.dumps(v)}\r\n'.encode() for k, v in (data or {}).items()]
        parts += [f'--{edge}\r\nContent-Disposition: form-data; name="photo"; filename="game.jpg"\r\n'
                  f'Content-Type: image/jpeg\r\n\r\n'.encode(), photo, f"\r\n--{edge}--\r\n".encode()]
        body, kind = b"".join(parts), f"multipart/form-data; boundary={edge}"
    try:
        req = urllib.request.Request(f"{API}/bot{token}/{method}", body, {"Content-Type": kind})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())["result"]
    except urllib.error.HTTPError as e:
        try:
            said = json.loads(e.read(20_000))
        except (ValueError, OSError):
            said = {}
        raise TelegramError(e.code, str(said.get("description") or f"error {e.code}")[:200],
                            (said.get("parameters") or {}).get("retry_after", 0)) from None
    except (OSError, ValueError, KeyError) as e:  # (from None: the original can have the address in it, token and all)
        raise TelegramError(0, f"no connection ({type(e).__name__})") from None


# ---------------------------------------------------------------- the code on disk
def _windows(name, data):
    """CryptProtectData / CryptUnprotectData: only this Windows user on this PC can read it back."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]
    given, got = Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_char))), Blob()
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(given), None, None, None, None, 0x1, ctypes.byref(got)):
        raise OSError(f"{name} failed")
    try:
        return ctypes.string_at(got.p, got.n)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(got.p, ctypes.c_void_p))


def lock(text):
    return base64.b64encode(_windows("CryptProtectData", text.encode())).decode()


def unlock(text):
    return _windows("CryptUnprotectData", base64.b64decode(text)).decode()


def new_code():
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(6))


# ---------------------------------------------------------------- what the messages say
def money(n):
    return f"${n / 1e6:.2f}M" if n >= 999_500 else f"${round(n / 1000)}k"


def span(s):
    m = int(s // 60)
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def tables(n):
    return f"{n} table{'' if n == 1 else 's'}"


SHORT = [  # the bot's reasons for stopping, for a lock screen
    (r"knocked your character out", "🚨 Another player knocked you out"),
    (r"lost its connection", "🔌 The game lost its connection to the server"),
    (r"isn't in your server any more", "🔌 You dropped out of your server"),
    (r"ROB RUN isn't open", "🎮 ROB RUN isn't open"),
    (r"might still be OPEN", "🚪 A door might still be OPEN"),
    (r"(storage|safe)\b.*\bbag\b.*(is|are) full|is full and so is your bag|Every safe in your house is full", "📦 Your storage and your bag are full"),
]


def why(error):
    """The reason the bot stopped, in one short line (and whether a door may be open, if it says so)."""
    error = re.sub(r"\s+", " ", error or "").strip()
    out = next((text for rx, text in SHORT if re.search(rx, error)), None)
    if out is None:
        first = re.split(r"(?<=[.!?])\s", error)[0] or "It stopped unexpectedly"
        out = "⚠️ " + (first if len(first) <= 180 else first[:177] + "...")
    out = out.rstrip(".") + ". The bot stopped."
    if "at a door just then" in error:
        out += "\nIt was at a door: check that it's shut."
    return out


def session(f):
    """'60 tables, about $4.56M' of this run (or the last one)."""
    return tables(f["harvests"]) + (f", about {money(f['earned'])}" if f.get("earned") else "")


def status_text(f):
    state = f["state"]
    if state == "stopped":
        lines = ["⚪ Not running"] + ([f"Last time: {session(f)}"] if f["harvests"] else [])
    else:
        lines = [{"paused": "⏸ Paused", "starting": "🟡 Starting"}.get(state, "🟢 Farming") + f" for {span(f['uptime'])}",
                 session(f)]
    if f.get("storage"):
        lines.append(f"Storage {money(f['storage'])}")
    if f.get("next_s") is not None:
        lines.append("Plants are ready now" if f["next_s"] <= 0 else f"Next plants in {span(max(60, f['next_s']))}")
    return "\n".join(lines)


class Watch:
    """Reads what the bot writes into its log and says what's worth a message. `feed(text)` takes the new part of the
    log; `tick` looks at the time."""
    def __init__(self):
        self.reset()

    def reset(self, now=None):
        self.said, self.on_purpose, self.rest = set(), None, ""
        self.last_harvest = self.last_summary = now if now is not None else time.time()
        self.counted, self.earned, self.stuck_told, self.raid, self.over = 0, 0, False, False, None

    def once(self, key, text):
        if key in self.said:
            return []
        self.said.add(key)
        return [text]

    def feed(self, text, now):
        out = []
        *lines, self.rest = (self.rest + text).split("\n")
        for ln in lines:
            if "YOUR BASE IS UNDER ATTACK" in ln:
                self.raid = True  # look() rings the alarm
            elif m := re.search(r"raid: no new attack for (\d+) min", ln):
                self.over = f"✅ No new attack for {m[1]} minutes. The bot goes on as usual."
            elif ">>> harvest " in ln:
                self.last_harvest, self.stuck_told = now, False
            elif m := re.search(r"\*\*\* (F8 pressed|Stop pressed in the app|The app was closed)", ln):
                self.on_purpose = m[1]
            elif "A DOOR MAY BE OPEN" in ln:
                out += self.once("open", "🚪 A door may be OPEN. Close it in the game.")
            elif m := re.search(r"can't confirm it's shut yet \((\d+)x\)", ln):
                if int(m[1]) == 3:
                    out += self.once("shut", "🚪 The bot can't see a door shut. It keeps trying.")
            elif m := re.search(r"farming on until the bag is full(?: too)? \((\d+) slots free\)", ln):
                out += self.once("full", f"📦 Your storage is full. The bot fills your bag now ({m[1]} slots left).")
        return out

    def tick(self, state, now, summary_h, facts):
        """Messages that are due because time went by. `facts()` is only called when it's needed."""
        out = []
        if state != "farming":
            self.last_harvest = max(self.last_harvest, now - 60) if state == "paused" else self.last_harvest
            return out
        if now - self.last_harvest > 45 * 60 and not self.stuck_told \
                and now - self.last_harvest > ((facts().get("grow_min") or 30) * 1.5 + 10) * 60:
            self.stuck_told = True
            out.append(f"⚠️ Nothing harvested for {span(now - self.last_harvest)}. The bot may be stuck.")
        if summary_h and now - self.last_summary >= summary_h * 3600:
            f = facts()
            n, worth = f["harvests"] - self.counted, (f.get("earned") or 0) - self.earned
            text = f"📊 Last {span(now - self.last_summary)}: {tables(n)}" + (f", about {money(worth)}" if worth > 0 else "")
            if f.get("storage"):
                text += f"\nStorage {money(f['storage'])}"
            out.append(text)
            self.last_summary, self.counted, self.earned = now, f["harvests"], f.get("earned") or 0
        return out


class Phone:
    """The connection. `app` gives: facts(), state() -> just the state, run() -> (which run of the bot this is, whether
    it's still going), log() -> what's new in that run's log, start(), pause(), resume(), stop(), cant_start(), picture()
    -> (jpg, why not), last_picture() -> the bot's own newest one."""
    def __init__(self, path, app):
        self.path, self.app = path, app
        self.lock = threading.RLock()
        self.wake, self.mail = threading.Event(), threading.Event()
        self.token = None
        self.cfg = {"chat": None, "bot": None, "who": None, "raid": True, "problems": True, "summary": True, "every_h": 3, "control": True}
        self.code, self.wrong, self.error = new_code(), 0, None
        self.gen = 0                              # goes up with every new connection
        self.out = collections.deque(maxlen=30)   # messages still to send: they wait for the internet to come back
        self.sending = False
        self.asked = {}                           # message -> (what it asks, when)
        self.shots = collections.OrderedDict()    # pictures of the moment something went wrong
        self.watch = Watch()
        self.load()
        self.seen_run, self.told_end, self.told_start = None, True, True
        self.adopt = not self.on()                # connected in the middle of a run: what was before that is old news
        self.pressed_here = False                 # Start or Stop was pressed on the phone: say when it's done
        self.looking = threading.Lock()
        self.rang = 0.0                           # when the last raid alarm went out

    # ------------------------------------------------------------ settings
    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.token = unlock(d["token"])
            self.cfg.update({k: d[k] for k in self.cfg if k in d})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.token = None  # not connected (or the file came from another PC)

    def save(self):
        with self.lock:
            if self.token is None:
                try:
                    os.remove(self.path)
                except OSError:
                    pass
                return
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump({"token": lock(self.token), **self.cfg}, f, indent=2)
            os.replace(self.path + ".new", self.path)

    def secrets(self):
        """What a bug report must not have in it."""
        return [str(s) for s in (self.token, self.cfg["bot"], self.cfg["chat"]) if s]

    def on(self):
        return self.token is not None and self.cfg["chat"] is not None

    def public(self):
        """For the app's page."""
        c = self.cfg
        out = {"step": "off" if self.token is None else "pair" if c["chat"] is None else "on", "error": self.error,
               "bot": c["bot"], "who": c["who"], **{k: c[k] for k in (*SWITCHES, "every_h")}}
        if out["step"] == "pair":
            out["code"] = self.code
        return out

    def link(self, what):
        return f"https://t.me/{self.cfg['bot']}?start={self.code}" if what == "bot" and self.cfg["bot"] else "https://t.me/BotFather"

    def connect(self, text):
        """The player pasted the code (or BotFather's whole message with the code in it). (ok, message)."""
        m = TOKEN_RX.search(str(text)[:4000])
        if not m:
            return False, "That's not the code. Copy BotFather's last message, the one with a long code in it like 123456789:AAH…"
        try:
            me = call(m[1], "getMe")
        except TelegramError as e:
            return False, ("Couldn't reach Telegram. Check your internet and try again." if e.code == 0 else
                           "Telegram doesn't know this code. Copy it again, all of it." if e.code in (401, 404) else f"Telegram says: {e}")
        with self.lock:
            before = self.token
            self.token, self.code, self.wrong, self.error = m[1], new_code(), 0, None
            self.cfg.update(chat=None, who=None, bot=me["username"])
            self.gen += 1
            self.out.clear()
            try:
                self.save()
            except OSError as e:
                self.token = before
                return False, f"Couldn't save the code on this PC ({type(e).__name__})."
        self.wake.set()
        return True, "That's the right code. One more step."

    def disconnect(self):
        with self.lock:
            token, chat = self.token, self.cfg["chat"]
            self.token, self.error = None, None
            self.cfg.update(chat=None, who=None, bot=None)
            self.gen += 1
            self.out.clear()
            self.save()
        if token and chat:
            try:
                call(token, "sendMessage", {"chat_id": chat, "text": "👋 Disconnected. No more messages from the farm bot.",
                                            "reply_markup": {"remove_keyboard": True}}, timeout=8)
            except TelegramError:
                pass

    def change(self, new):
        with self.lock:
            for k in SWITCHES:
                if k in new:
                    self.cfg[k] = bool(new[k])
            if new.get("every_h") in EVERY_H:
                self.cfg["every_h"] = new["every_h"]
            self.save()

    # ------------------------------------------------------------ sending
    def keyboard(self):
        return KEYBOARD if self.cfg["control"] else KEYBOARD_LOOK

    def say(self, text, markup=None, photo=None, quiet=False):
        if self.on():
            self.out.append({"text": text, "markup": markup, "photo": photo, "quiet": quiet, "at": time.time(), "gen": self.gen})
            self.mail.set()

    def send(self, m):
        """Send one message now. Returns what Telegram made of it."""
        text = m["text"]
        if time.time() - m["at"] > LATE_S:
            text += time.strftime("\n(at %H:%M)", time.localtime(m["at"]))
        d = {"chat_id": self.cfg["chat"], "disable_notification": m["quiet"]}
        if m["markup"]:
            d["reply_markup"] = m["markup"]
        if m["photo"]:
            return call(self.token, "sendPhoto", {**d, "caption": text}, photo=m["photo"], timeout=60)
        return call(self.token, "sendMessage", {**d, "text": text})

    def post(self):
        """Thread: sends the messages, oldest first. Without internet they wait."""
        wait = 5
        while True:
            self.mail.wait()
            try:
                m = self.out[0]
            except IndexError:
                self.mail.clear()
                if self.out:  # one came in just then
                    self.mail.set()
                continue
            try:
                self.sending = True
                if m["gen"] == self.gen and self.on():
                    self.send(m)
                    self.error = None
            except TelegramError as e:
                if e.code in (0, 429) or e.code >= 500:  # later, then
                    time.sleep(e.wait or wait)
                    wait = min(60, wait * 2)
                    continue
                if e.code == 403:
                    self.error = "You blocked your bot in Telegram. Open its chat and press Restart."
            finally:
                self.sending = False
            wait = 5
            with self.lock:
                if self.out and self.out[0] is m:
                    self.out.popleft()

    def flush(self, wait=5.0):
        """Before the app closes: give what's waiting a moment to get out."""
        t0 = time.time()
        while self.on() and (self.out or self.sending) and time.time() - t0 < wait:
            time.sleep(0.05)

    def test(self):
        if not self.on():
            return False, "Telegram isn't connected."
        try:
            self.send({"text": "✅ It works. This is a test from the farm bot.", "markup": self.keyboard(), "photo": None, "quiet": False, "at": time.time()})
        except TelegramError as e:
            return False, ("Couldn't reach Telegram. Check your internet." if e.code == 0 else
                           "You blocked your bot in Telegram. Open its chat and press Restart." if e.code == 403 else f"Telegram says: {e}")
        self.error = None
        return True, "Sent. Look at your phone."

    # ------------------------------------------------------------ listening
    def listen(self):
        """Thread: asks Telegram for new messages, and answers them."""
        gen, offset, last_ok, fresh = None, None, 0.0, False
        while True:
            if self.token is None:
                self.wake.wait()
                self.wake.clear()
                continue
            if gen != self.gen:
                gen, fresh = self.gen, False
            token = self.token
            try:
                if not fresh:  # what was pressed while the app was closed is too old to act on
                    old = call(token, "getUpdates", {"offset": -1, "timeout": 0})
                    offset, last_ok, fresh = (old[-1]["update_id"] + 1 if old else None), time.time(), True
                got = call(token, "getUpdates", {"timeout": POLL_S, "allowed_updates": ["message", "callback_query"],
                                                 **({"offset": offset} if offset else {})}, timeout=POLL_S + 15)
                late = time.time() - last_ok > POLL_S + STALE_S
                last_ok = time.time()
                if self.gen == gen and self.error and "blocked" not in self.error:
                    self.error = None
            except TelegramError as e:
                if self.gen != gen:
                    continue
                if e.code == 401:
                    self.error = "Telegram doesn't know your bot's code any more. Disconnect, then connect it again."
                    self.wake.wait(600)
                    self.wake.clear()
                elif e.code == 409:
                    self.error = "Another PC or program uses this Telegram bot too. Every PC needs its own bot."
                    time.sleep(30)
                else:
                    if time.time() - last_ok > 180:
                        self.error = "Can't reach Telegram right now. Trying again."
                    time.sleep(max(5, e.wait))
                continue
            told = False
            for u in got:
                offset = u["update_id"] + 1
                if self.gen != gen:
                    break
                try:
                    if late and self.on():
                        if not told and self.mine(u):
                            told = True
                            self.say("I was offline for a while, so I didn't do what you pressed. Press it again if you still want it.", self.keyboard())
                        continue
                    self.handle(u)
                except TelegramError:
                    pass
                except Exception as e:  # one strange message mustn't end the connection
                    print(f"telegram: {type(e).__name__} while answering", flush=True)

    @staticmethod
    def chat(u):
        m = u.get("message") or (u.get("callback_query") or {}).get("message") or {}
        c = m.get("chat") or {}
        return c.get("id") if c.get("type") == "private" else None

    def mine(self, u):
        return self.cfg["chat"] is not None and self.chat(u) == self.cfg["chat"]

    def handle(self, u):
        chat = self.chat(u)
        if chat is None:
            return
        if self.cfg["chat"] is None:
            if "message" in u:
                self.pair(chat, u["message"])
            return
        if chat != self.cfg["chat"]:
            return  # somebody else found the bot: no answer at all
        if "callback_query" in u:
            return self.pressed(u["callback_query"])
        text = str(u["message"].get("text") or "")
        if text.startswith("/start"):
            return self.say("👋 I'm connected to your farm bot.\n" + status_text(self.app.facts()), self.keyboard())
        word = re.search(r"[a-z]+", text.lower())
        do = {"status": self.do_status, "picture": self.do_picture, "start": self.do_start, "resume": self.do_start,
              "pause": self.do_pause, "stop": self.do_stop}.get(word[0] if word else "")
        if do is None:
            return self.say("Use the buttons below 👇", self.keyboard())
        if do in (self.do_start, self.do_pause, self.do_stop) and not self.cfg["control"]:
            return self.say("Controlling the bot from here is switched off in the app's settings.", self.keyboard())
        do()

    def pair(self, chat, m):
        words = str(m.get("text") or "").upper().replace("/START", " ").split()
        with self.lock:
            ok = len(words) == 1 and secrets.compare_digest(words[0].encode(), self.code.encode())
            if ok:
                self.cfg.update(chat=chat, who=str((m.get("chat") or {}).get("first_name") or "you")[:40])
                self.error = None
                self.save()
            elif words:
                self.wrong += 1
                if self.wrong >= 10:  # somebody guessing
                    self.code, self.wrong = new_code(), 0
        if ok:
            return self.say("✅ Connected! I'll write to you here when something goes wrong.\nUse the buttons below to look in on the bot.", self.keyboard())
        call(self.token, "sendMessage", {"chat_id": chat, "text": "That's not the code. Look at the farm bot's app on your PC and send me the 6 letters shown there."
                                         if words else "Almost there! Send me the 6 letters the farm bot's app shows on your PC."})

    # ------------------------------------------------------------ the buttons
    def ask(self, what, text, *buttons):
        """A question with buttons under it. It's only good for a few minutes, and only until the app closes."""
        m = call(self.token, "sendMessage", {"chat_id": self.cfg["chat"], "text": text, "reply_markup": {"inline_keyboard": [list(buttons)]}})
        self.asked[m["message_id"]] = (what, time.time())

    def do_status(self):
        self.say(status_text(self.app.facts()), self.keyboard())

    def do_picture(self, shot=None):
        jpg, no = (shot, None) if shot else self.app.picture()
        self.say(time.strftime("%H:%M") if jpg and not shot else "That's when it happened" if jpg else no, self.keyboard(), photo=jpg)

    def do_start(self):
        f = self.app.facts()
        if f["state"] == "paused":
            self.app.resume()
            return self.say("▶️ Farming again.", self.keyboard())
        if f["state"] != "stopped":
            return self.say("🟢 It's already farming.", self.keyboard())
        no = self.app.cant_start()
        if no:
            return self.say(no, self.keyboard())
        self.ask("start", "Start farming? Your character has to be in your base: the bot walks to the grow room by itself.",
                 {"text": "▶️ Start", "callback_data": "start", "style": "success"}, {"text": "📷 Look first", "callback_data": "look"},
                 {"text": "✖️ No", "callback_data": "no"})

    def do_pause(self):
        state = self.app.facts()["state"]
        if state == "paused":
            return self.say("⏸ Already paused. Press Start to carry on.", self.keyboard())
        if state == "stopped":
            return self.say("⚪ The bot isn't running.", self.keyboard())
        self.app.pause()
        self.say("⏸ Paused. Press Start to carry on.", self.keyboard())

    def do_stop(self):
        if self.app.facts()["state"] == "stopped":
            return self.say("⚪ The bot isn't running.", self.keyboard())
        self.ask("stop", "Really stop the bot?", {"text": "⏹ Stop it", "callback_data": "stop", "style": "danger"},
                 {"text": "✖️ Keep farming", "callback_data": "no"})

    def pressed(self, q):
        """A button under a message."""
        what, mid = str(q.get("data") or ""), (q.get("message") or {}).get("message_id")
        if what.startswith("shot:"):
            call(self.token, "answerCallbackQuery", {"callback_query_id": q["id"]})
            return self.do_picture(self.shots.get(what[5:]))
        asked, t = self.asked.get(mid, (None, 0))
        good = asked is not None and time.time() - t < ASK_S and (what in ("no", "look") or what == asked) and self.cfg["control"]
        call(self.token, "answerCallbackQuery", {"callback_query_id": q["id"], **({} if good else {"text": "That question is too old. Press the button below again."})})
        if what == "look" and good:
            return self.do_picture()  # (the question stays)
        self.asked.pop(mid, None)
        said = {"start": "▶️ Starting…", "stop": "⏹ Stopping…"}.get(what, "👌 OK, nothing changed.") if good else "This question is too old."
        try:
            call(self.token, "editMessageText", {"chat_id": self.cfg["chat"], "message_id": mid, "text": said})
        except TelegramError:
            pass  # only looks
        if not good:
            return
        self.pressed_here = what in ("start", "stop")  # look() says when it's done
        if what == "stop":
            self.app.stop()
        elif what == "start":
            ok, msg = self.app.start()
            if not ok:
                self.pressed_here = False
                self.say("⚠️ " + msg, self.keyboard())

    # ------------------------------------------------------------ watching the bot
    def show_me(self):
        """The button for the picture of this moment."""
        key, jpg = "now", self.app.last_picture()
        if jpg is not None:
            key = secrets.token_hex(4)
            self.shots[key] = jpg
            while len(self.shots) > 5:
                self.shots.popitem(last=False)
        return {"inline_keyboard": [[{"text": "📷 Show me", "callback_data": "shot:" + key}]]}

    def problem(self, text):
        """Tell the player, with the picture of this moment one tap away."""
        if self.on() and self.cfg["problems"]:
            self.say(text, self.show_me())

    def alarm(self, now, what="YOU ARE BEING RAIDED!", more="Your base is under attack. The bot stays in the farm with the doors shut."):
        """Three messages, one right after the other: the phone has to be heard."""
        if not (self.on() and self.cfg["raid"]) or now - self.rang < RAID_AGAIN_S:
            return
        self.rang = now
        for n in range(2):
            self.say(f"🚨🚨🚨 {what}")
        self.say(f"🚨🚨🚨 {what}\n{more}", self.show_me())

    def look(self, now=None):
        """One look at the bot: what happened since the last one."""
        with self.looking:
            now = time.time() if now is None else now
            if not self.on():
                self.adopt = True
                return
            run, going = self.app.run()
            if run is None:
                self.adopt = False
                return
            if self.adopt:
                self.adopt, self.seen_run, self.told_start, self.told_end = False, run, True, not going
                self.watch.reset(now)
                self.app.log()
                f = self.app.facts()
                self.watch.counted, self.watch.earned = f["harvests"], f.get("earned") or 0
                return
            if run != self.seen_run:
                self.seen_run, self.told_end, self.told_start = run, False, False
                self.watch.reset(now)
            if self.told_end:
                return
            for text in self.watch.feed(self.app.log(), now):
                self.problem(text)
            if self.watch.raid:
                self.watch.raid = False
                self.alarm(now)
            if self.watch.over:
                if self.cfg["raid"]:
                    self.say(self.watch.over, self.keyboard())
                self.watch.over = None
            if not going:
                self.told_end = True
                return self.ended()
            state = self.app.state()
            if state == "farming" and not self.told_start:
                self.told_start = True
                if self.pressed_here:
                    self.pressed_here = False
                    self.say("🟢 Farming started.", self.keyboard())
            for text in self.watch.tick(state, now, self.cfg["every_h"] if self.cfg["summary"] else 0, self.app.facts):
                self.say(text) if text.startswith("📊") else self.problem(text)

    def ended(self):
        f, asked, self.pressed_here = self.app.facts(), self.pressed_here, False
        total = f"\nThis time: {session(f)}" if f["harvests"] else ""
        if "knocked your character out" in (f.get("error") or "") and self.on() and self.cfg["raid"]:
            self.rang = 0.0  # (whatever was said before: this is new)
            return self.alarm(time.time(), "YOU ARE BEING ATTACKED!", why(f["error"]).replace("🚨 ", "") + total)
        if f.get("error"):
            if asked and not self.cfg["problems"]:  # pressed Start here: say that it didn't work either way
                return self.say(why(f["error"]) + total)
            return self.problem(why(f["error"]) + total)
        if asked or (self.cfg["summary"] and f["mode"] == "farm"):
            by = {"F8 pressed": " (F8)", "The app was closed": " (the app was closed)"}.get(self.watch.on_purpose, "")
            self.say(f"⏹ Stopped{by}." + total + (f"\nStorage {money(f['storage'])}" if f.get("storage") else ""), self.keyboard())

    def watching(self):
        while True:
            try:
                self.look()
            except Exception as e:
                print(f"telegram: {type(e).__name__} while watching the bot", flush=True)
            time.sleep(3)

    def begin(self):
        for t in (self.listen, self.post, self.watching):
            threading.Thread(target=t, daemon=True).start()
