"""Telegram (phone.py), against a small stand-in for Telegram's servers: connecting, who is obeyed, the questions before
anything is stopped or started, the raid alarm, and that the bot's code never leaks."""
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import phone  # noqa: E402

CODE = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
ME, STRANGER = 5550001, 5550002


class Telegram:
    """What the app sees of Telegram: getMe, getUpdates with its offset, and the messages sent."""
    def __init__(self):
        self.sent, self.edits, self.answers, self.waiting = [], [], [], []
        self.n, self.mid, self.down, self.asked_down = 100, 0, 0, 0
        tg = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                code, method = re.fullmatch(r"/bot([^/]+)/(\w+)", self.path).groups()
                if tg.down:
                    tg.asked_down += 1
                    return self.out(tg.down, {"ok": False, "description": "down"})
                if code != CODE:
                    return self.out(401, {"ok": False, "description": "Unauthorized"})
                photo = self.headers["Content-Type"].startswith("multipart")
                d = {k: v for k, v in re.findall(rb'name="(\w+)"\r\n\r\n(.*?)\r\n--', body, re.S)} if photo else json.loads(body)
                self.out(200, {"ok": True, "result": tg.do(method, d, body if photo else None)})

            def out(self, status, d):
                b = json.dumps(d).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(b)))
                    self.end_headers()
                    self.wfile.write(b)
                except OSError:
                    pass
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def do(self, method, d, raw):
        if method == "getMe":
            return {"id": 1, "username": "my_farm_bot"}
        if method == "getUpdates":
            t_end = time.time() + min(0.2, d.get("timeout", 0))
            while True:
                if d.get("offset", 0) < 0:
                    got = self.waiting[-1:]
                else:
                    self.waiting = [u for u in self.waiting if u["update_id"] >= d.get("offset", 0)]
                    got = list(self.waiting)
                if got or time.time() > t_end:
                    return got
                time.sleep(0.01)
        if method == "sendMessage":
            self.mid += 1
            self.sent.append({**d, "id": self.mid})
            return {"message_id": self.mid}
        if method == "sendPhoto":
            self.mid += 1
            self.sent.append({"photo": raw, "text": d[b"caption"].decode(), "id": self.mid})
            return {"message_id": self.mid}
        if method == "editMessageText":
            self.edits.append(d)
        if method == "answerCallbackQuery":
            self.answers.append(d)
        return True

    def types(self, text, who=ME, kind="private"):
        self.n += 1
        self.waiting.append({"update_id": self.n, "message": {"text": text, "chat": {"id": who, "type": kind, "first_name": "Sam"}}})

    def taps(self, data, mid, who=ME):
        self.n += 1
        self.waiting.append({"update_id": self.n, "callback_query": {"id": "q", "data": data, "message": {
            "message_id": mid, "chat": {"id": who, "type": "private"}}}})

    def texts(self):
        return [m["text"] for m in self.sent]


class App:
    """The farm bot's app, as phone.py sees it."""
    def __init__(self):
        self.did, self.st, self.new, self.started, self.err = [], "stopped", "", None, None
        self.n, self.no, self.jpg = 0, None, b"\xff\xd8now"

    def run(self): return self.started, self.st != "stopped"
    def state(self): return self.st
    def log(self): out, self.new = self.new, ""; return out  # noqa: E702
    def facts(self): return {"state": self.st, "error": self.err, "mode": "farm", "harvests": self.n, "earned": self.n * 76000,  # noqa: E704
                             "uptime": 9480, "storage": 7_552_000, "next_s": 720, "grow_min": 30}
    def picture(self): return (self.jpg, None) if self.jpg else (None, "ROB RUN isn't open.")
    def last_picture(self): return b"\xff\xd8then"
    def cant_start(self): return self.no
    def start(self): self.did.append("start"); return True, "Started."  # noqa: E702
    def pause(self): self.did.append("pause")
    def resume(self): self.did.append("resume")
    def stop(self): self.did.append("stop")


class Base(unittest.TestCase):
    def setUp(self):
        self.tg, self.app = Telegram(), App()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.tg.srv.server_close)
        self.addCleanup(self.tg.srv.shutdown)
        p = mock.patch.object(phone, "API", self.tg.url)
        p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(self.tmp.name, "telegram.json")
        self.ph = phone.Phone(self.path, self.app)

    def go(self, connected=True):
        """The threads that talk to Telegram (the one that watches the bot is called by hand: look())."""
        if connected:
            self.assertEqual(self.ph.connect(CODE)[0], True)
        for t in (self.ph.listen, self.ph.post):
            threading.Thread(target=t, daemon=True).start()
        self.addCleanup(self.ph.disconnect)
        if connected:
            time.sleep(0.1)
            self.tg.types("/start " + self.ph.code)
            self.until(lambda: self.ph.on() and len(self.tg.sent) == 1)
            self.tg.sent.clear()
            self.ph.look()

    def until(self, ok, secs=4.0):
        t0 = time.time()
        while not ok():
            if time.time() - t0 > secs:
                self.fail(f"never happened. sent: {self.tg.texts()}")
            time.sleep(0.01)

    def says(self, text, n=1):
        self.until(lambda: len(self.tg.sent) >= n)
        self.assertIn(text, self.tg.sent[n - 1]["text"])


class TestConnecting(Base):
    def test_the_whole_message_can_be_pasted(self):
        ok, _ = self.ph.connect(f"Done! Congratulations on your new bot.\nUse this token to access the HTTP API:\n{CODE}\nKeep it safe")
        self.assertTrue(ok)
        self.assertEqual((self.ph.public()["step"], self.ph.public()["bot"]), ("pair", "my_farm_bot"))
        self.assertIn("https://t.me/my_farm_bot?start=" + self.ph.code, self.ph.link("bot"))

    def test_wrong_codes(self):
        for text, why in (("hello", "not the code"), (CODE[:-3] + "xyz", "doesn't know")):
            ok, msg = self.ph.connect(text)
            self.assertFalse(ok)
            self.assertIn(why, msg)
        with mock.patch.object(phone, "API", "http://127.0.0.1:9"):
            ok, msg = self.ph.connect(CODE)
        self.assertFalse(ok)
        self.assertIn("internet", msg)
        self.assertEqual(self.ph.public()["step"], "off")
        self.assertFalse(os.path.exists(self.path))

    def test_only_who_has_the_code_gets_in(self):
        self.ph.connect(CODE)
        self.go(connected=False)
        time.sleep(0.1)
        self.tg.types("/start", who=STRANGER)
        self.says("6 letters")
        self.tg.types("ABCDEF", who=STRANGER)
        self.says("not the code", 2)
        self.tg.types("/start " + self.ph.code, who=-77, kind="group")  # not in a group either
        time.sleep(0.2)
        self.assertFalse(self.ph.on())
        self.tg.types(self.ph.code.lower())  # typed by hand
        self.says("Connected", 3)
        self.assertEqual((self.ph.cfg["chat"], self.ph.cfg["who"]), (ME, "Sam"))
        self.assertTrue(self.tg.sent[2]["reply_markup"]["is_persistent"])

    def test_guessing_changes_the_code(self):
        self.ph.connect(CODE)
        first = self.ph.code
        for _ in range(10):
            self.ph.pair(STRANGER, {"text": "AAAAAA", "chat": {}})
        self.assertNotEqual(self.ph.code, first)

    def test_it_stays_connected(self):
        self.go()
        again = phone.Phone(self.path, self.app)
        self.assertTrue(again.on())
        self.assertEqual(again.token, CODE)

    def test_the_code_is_nowhere_to_be_read(self):
        self.go()
        with open(self.path, encoding="utf-8") as f:
            self.assertNotIn(CODE[10:], f.read())
        self.assertNotIn(CODE[10:], json.dumps(self.ph.public()))
        self.assertIn(CODE, self.ph.secrets())
        for api in ("http://127.0.0.1:9", "nonsense://x"):
            with mock.patch.object(phone, "API", api), self.assertRaises(phone.TelegramError) as e:
                phone.call(CODE, "getMe")
            self.assertNotIn(CODE[10:], str(e.exception) + repr(e.exception.__cause__))

    def test_disconnect(self):
        self.go()
        self.ph.disconnect()
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.ph.public()["step"], "off")
        self.assertIn("Disconnected", self.tg.sent[-1]["text"])
        self.app.started, self.app.st, self.app.new = 1.0, "farming", "*** YOUR BASE IS UNDER ATTACK ***\n"
        self.ph.look()
        self.assertEqual(len(self.ph.out), 0)


class TestButtons(Base):
    def test_strangers_get_no_answer(self):
        self.go()
        self.app.st = "farming"
        self.tg.types("⏹ Stop", who=STRANGER)
        self.tg.taps("stop", 1, who=STRANGER)
        self.tg.types("📊 Status")
        self.says("🟢 Farming for 2 h 38 min")
        self.assertEqual((len(self.tg.sent), self.app.did), (1, []))

    def test_status(self):
        self.go()
        self.app.n = 60
        self.tg.types("📊 Status")
        self.says("⚪ Not running\nLast time: 60 tables, about $4.56M\nStorage $7.55M\nNext plants in 12 min")

    def test_picture(self):
        self.go()
        self.tg.types("📷 Picture")
        self.until(lambda: self.tg.sent)
        self.assertIn(b"\xff\xd8now", self.tg.sent[0]["photo"])
        self.app.jpg = None
        self.tg.types("📷 Picture")
        self.says("isn't open", 2)

    def test_stop_asks_first(self):
        self.go()
        self.app.st = "farming"
        self.tg.types("⏹ Stop")
        self.says("Really stop")
        self.assertEqual(self.app.did, [])
        self.tg.taps("no", self.tg.sent[0]["id"])
        self.until(lambda: self.tg.edits)
        self.assertEqual(self.app.did, [])
        self.tg.taps("stop", self.tg.sent[0]["id"])  # the same question again: it was answered
        self.until(lambda: len(self.tg.answers) == 2)
        self.assertEqual(self.app.did, [])
        self.tg.types("⏹ Stop")
        self.says("Really stop", 2)
        self.tg.taps("stop", self.tg.sent[1]["id"])
        self.until(lambda: self.app.did == ["stop"])

    def test_an_old_question_does_nothing(self):
        self.go()
        self.app.st = "farming"
        self.tg.types("⏹ Stop")
        self.says("Really stop")
        self.ph.asked = {k: (w, t - 700) for k, (w, t) in self.ph.asked.items()}
        self.tg.taps("stop", self.tg.sent[0]["id"])
        self.until(lambda: self.tg.answers)
        self.assertIn("too old", self.tg.answers[0]["text"])
        self.assertEqual(self.app.did, [])

    def test_start(self):
        self.go()
        self.app.no = "ROB RUN isn't open on your PC, so the bot can't start."
        self.tg.types("▶️ Start")
        self.says("isn't open")
        self.app.no = None
        self.tg.types("▶️ Start")
        self.says("grow room", 2)
        self.tg.taps("look", self.tg.sent[1]["id"])  # a picture first; the question stays
        self.until(lambda: len(self.tg.sent) == 3)
        self.tg.taps("start", self.tg.sent[1]["id"])
        self.until(lambda: self.app.did == ["start"])
        self.app.started, self.app.st = time.time(), "farming"
        self.ph.look()
        self.says("Farming started", 4)
        self.tg.types("▶️ Start")
        self.says("already farming", 5)

    def test_pause_and_on_again(self):
        self.go()
        self.app.st = "farming"
        self.tg.types("⏸ Pause")
        self.says("Paused")
        self.app.st = "paused"
        self.tg.types("▶️ Start")
        self.says("Farming again", 2)
        self.assertEqual(self.app.did, ["pause", "resume"])

    def test_control_switched_off(self):
        self.go()
        self.app.st = "farming"
        self.tg.types("⏹ Stop")
        self.says("Really stop")
        self.ph.change({"control": False})
        self.tg.taps("stop", self.tg.sent[0]["id"])  # asked before it was switched off
        self.tg.types("⏹ Stop")
        self.says("switched off", 2)
        self.assertEqual(self.app.did, [])
        self.assertEqual(len(self.tg.sent[1]["reply_markup"]["keyboard"]), 1)

    def test_what_was_pressed_while_the_app_was_closed(self):
        self.go()
        self.app.st = "farming"
        with mock.patch.object(phone.time, "sleep", lambda s, z=time.sleep: z(min(s, 0.05))):
            self.tg.down = 500
            time.sleep(0.05)
            self.until(lambda: self.tg.asked_down > 1)
            self.tg.types("⏸ Pause")
            self.tg.types("⏹ Stop")
            self.ph.gen += 1  # as after opening the app again
            self.tg.down = 0
            self.until(lambda: not self.tg.waiting)
            self.tg.types("📊 Status")
            self.says("Farming")
        self.assertEqual((self.app.did, len(self.tg.sent)), ([], 1))


    def test_pressed_while_the_internet_was_gone(self):
        self.go()
        self.app.st = "farming"
        with mock.patch.object(phone.time, "sleep", lambda s, z=time.sleep: z(min(s, 0.05))), mock.patch.object(phone, "STALE_S", -phone.POLL_S - 1):
            self.tg.types("⏹ Stop")  # (every answer counts as late now)
            self.tg.types("⏸ Pause")
            self.says("I was offline for a while")
        self.assertEqual((self.app.did, len(self.tg.sent)), ([], 1))


class TestMessages(Base):
    def setUp(self):
        super().setUp()
        self.go()
        self.app.started, self.app.st = time.time(), "farming"
        self.ph.look()

    def test_raid_rings_three_times(self):
        self.app.new = "\n*** YOUR BASE IS UNDER ATTACK ***\n"
        self.ph.look()
        self.says("YOU ARE BEING RAIDED", 3)
        self.assertEqual([t.split("\n")[0] for t in self.tg.texts()], ["🚨🚨🚨 YOU ARE BEING RAIDED!"] * 3)
        self.assertFalse(any(m["disable_notification"] for m in self.tg.sent))
        self.app.new = "*** YOUR BASE IS UNDER ATTACK ***\n"  # a minute later the game says it again
        self.ph.look(time.time() + 60)
        self.ph.look(time.time() + 61)
        time.sleep(0.2)
        self.assertEqual(len(self.tg.sent), 3)
        self.app.new = "*** YOUR BASE IS UNDER ATTACK ***\n"
        self.ph.look(time.time() + 400)
        self.says("RAIDED", 6)
        self.tg.taps(self.tg.sent[2]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], 3)
        self.until(lambda: len(self.tg.sent) == 7)
        self.assertIn(b"\xff\xd8then", self.tg.sent[6]["photo"])  # the picture of that moment

    def test_raid_alarm_off(self):
        self.ph.change({"raid": False})
        self.app.new = "*** YOUR BASE IS UNDER ATTACK ***\n"
        self.ph.look()
        self.app.new = "  raid: no new attack for 20 min, going on as usual\n"
        self.ph.look()
        self.assertEqual(len(self.ph.out), 0)

    def test_the_raid_is_over(self):
        self.app.new = "  raid: no new attack for 20 min, going on as usual\n"
        self.ph.look()
        self.says("✅ No new attack for 20 minutes. The bot goes on as usual.")
        self.ph.look()
        time.sleep(0.1)
        self.assertEqual(len(self.tg.sent), 1)

    def test_knocked_out(self):
        self.app.st, self.app.n = "stopped", 183
        self.app.err = ("Another player knocked your character out, so the bot stopped. It was at a door just then: check that "
                        "it's shut. Look around your base before you respawn, then press Start farming again in your grow room.")
        self.ph.look()
        self.says("knocked you out. The bot stopped.\nIt was at a door: check that it's shut.", 3)
        self.assertIn("183 tables, about $13.91M", self.tg.sent[2]["text"])
        self.ph.look()
        time.sleep(0.1)
        self.assertEqual(len(self.tg.sent), 3)

    def test_it_stopped_by_itself(self):
        self.app.st = "stopped"
        self.app.err = "The game isn't in your server any more (it went back to its start menu), so the bot stopped. Join your server again."
        self.ph.look()
        self.says("🔌 You dropped out of your server. The bot stopped.")
        self.assertEqual(len(self.tg.sent), 1)

    def test_a_start_that_fails_at_once(self):
        self.app.started, self.app.st, self.app.err = time.time() + 1, "stopped", "ROB RUN isn't open. Start the game."
        self.ph.look()
        self.says("🎮 ROB RUN isn't open. The bot stopped.")

    def test_f8(self):
        self.app.new, self.app.st, self.app.n = "\n*** F8 pressed: stopping the bot ***\n", "stopped", 60
        self.ph.look()
        self.says("⏹ Stopped (F8).\nThis time: 60 tables, about $4.56M\nStorage $7.55M")
        self.app.started = time.time() + 5
        self.app.st = "farming"
        self.ph.look()  # Start was pressed at the PC: no message about that
        self.ph.change({"summary": False})
        self.app.st = "stopped"
        self.ph.look()
        time.sleep(0.2)
        self.assertEqual(len(self.tg.sent), 1)

    def test_doors_and_full_storage(self):
        self.app.new = ("  door: can't confirm it's shut yet (2x), trying again\n  door: can't confirm it's shut yet (3x), trying again\n"
                        "  farming on until the bag is full too (41 slots free)\n  farming on until the bag is full too (30 slots free)\n"
                        "*** F8 again: stopping now. A DOOR MAY BE OPEN: close it in the game. ***\n")
        self.ph.look()
        self.says("door may be OPEN", 3)
        self.assertIn("can't see a door shut", self.tg.sent[0]["text"])
        self.assertIn("41 slots left", self.tg.sent[1]["text"])
        self.assertEqual(len(self.ph.out), 0)

    def test_a_line_that_comes_in_two_parts(self):
        w = phone.Watch()
        self.assertEqual(w.feed("*** A DOOR MAY", 0), [])
        self.assertEqual(len(w.feed(" BE OPEN: close it ***\n", 0)), 1)

    def test_nothing_harvested_for_long(self):
        t = time.time()
        self.ph.look(t + 50 * 60)
        self.assertEqual(len(self.ph.out), 0)
        self.ph.look(t + 56 * 60)
        self.says("Nothing harvested for 56 min")
        self.ph.look(t + 70 * 60)
        self.app.new = "  >>> harvest 1/500\n"
        self.ph.look(t + 71 * 60)
        time.sleep(0.1)
        self.assertEqual(len(self.tg.sent), 1)

    def test_summary_every_few_hours(self):
        t = time.time()
        for h, n in ((1, 20), (2, 40), (3.01, 60), (4, 80), (6.02, 118)):
            self.app.n, self.app.new = n, "  >>> harvest 1/500\n"
            self.ph.look(t + h * 3600)
        self.says("📊 Last 3 h 00 min: 60 tables, about $4.56M\nStorage $7.55M")
        self.says("58 tables", 2)
        self.assertEqual(len(self.tg.sent), 2)

    def test_messages_wait_for_the_internet(self):
        self.tg.down = 502
        with mock.patch.object(phone.time, "sleep", lambda s, z=time.sleep: z(min(s, 0.05))):
            self.app.new = "*** YOUR BASE IS UNDER ATTACK ***\n"
            self.ph.look()
            time.sleep(0.3)
            self.assertEqual(len(self.ph.out), 3)
            for m in self.ph.out:
                m["at"] -= 600
            self.tg.down = 0
            self.until(lambda: len(self.tg.sent) == 3)
        self.assertRegex(self.tg.sent[0]["text"], r"\(at \d\d:\d\d\)")

    def test_connected_in_the_middle_of_a_run(self):
        ph = phone.Phone(self.path, self.app)
        ph.adopt = True
        self.app.new, self.app.n = "*** YOUR BASE IS UNDER ATTACK ***\n", 40  # hours ago
        ph.look()
        self.assertEqual((len(ph.out), ph.watch.counted), (0, 40))
        self.app.st = "stopped"
        ph.look()
        self.assertEqual(len(ph.out), 1)


class TestTexts(unittest.TestCase):
    def test_reasons(self):
        import farm
        self.assertIn("dropped out", phone.why(farm.Bot.AT_MENU))
        for text in ("Your grow room storage and your bag are full, so the bot stopped. Empty them and press Start",
                     "Your safe is full and so is your bag, so the bot stopped. Empty the safe",
                     "This farm's storage and your bag are full, and the bot couldn't get to your other"):
            self.assertIn("📦", phone.why(text), text)
        self.assertIn("🚪", phone.why("A door the bot went through might still be OPEN: it couldn't see it shut."))
        long = phone.why("word " * 200)
        self.assertLess(len(long), 230)
        self.assertIn("unexpectedly", phone.why(""))


if __name__ == "__main__":
    unittest.main()
