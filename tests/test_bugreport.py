"""The bug report zip: what goes in, what must never go in, and that it fits in a Discord message."""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402
import bugreport  # noqa: E402


class TestBugReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.runs = os.path.join(self.dir, "runs")
        os.makedirs(self.runs)
        p = mock.patch.multiple(app, HERE=self.dir, RUNS=self.runs, LOG=os.path.join(self.runs, "live.log"),
                                ERR=os.path.join(self.runs, "live.err"), OLD_LOGS=os.path.join(self.runs, "old_logs"),
                                LEARNED=os.path.join(self.dir, "learned.json"))
        p.start()
        self.addCleanup(p.stop)

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def make(self, frames=80, limit=bugreport.LIMIT):
        d = os.path.join(self.runs, "20261218-010000")
        os.makedirs(d, exist_ok=True)
        img = cv2.resize(np.random.default_rng(1).integers(0, 255, (100, 178, 3), np.uint8), (1430, 804))
        for i in range(frames):
            p = os.path.join(d, f"{i:05d}_scan.jpg")
            cv2.imwrite(p, img)
            os.utime(p, (1.7e9 + i * 10,) * 2)
        home = os.path.expanduser("~")
        self.write(app.LOG, f"screens saved to {home}\\x\nhello from {os.path.basename(home)}, key SECRETTOKEN123\n")
        self.write(os.path.join(self.dir, "settings.json"), json.dumps({"path": home + "\\y"}))
        self.write(os.path.join(self.dir, "learned.json.bak"), "{}")
        return bugreport.make(self.dir, {"version": "1.2.3"}, secrets=("SECRETTOKEN123",), out_dir=self.dir, limit=limit)

    def test_whats_in_it_and_whats_taken_out(self):
        z = zipfile.ZipFile(self.make())
        names = z.namelist()
        self.assertTrue({"live.log", "settings.json", "report.json", "learned.json.bak"} <= set(names))
        text = "".join(z.read(n).decode("utf-8") for n in names if not n.endswith(".jpg"))
        self.assertNotIn(os.path.basename(os.path.expanduser("~")).lower(), text.lower())
        self.assertNotIn("SECRETTOKEN123", text)
        self.assertIn("1.2.3", text)
        self.assertGreaterEqual(len([n for n in names if n.startswith("screens/")]), bugreport.SHARP + 20)

    def test_fits_in_a_discord_message(self):
        p = self.make(60, limit=1_500_000)
        self.assertLess(os.path.getsize(p), 1_600_000)
        self.assertIsNone(zipfile.ZipFile(p).testzip())

    def test_works_with_nothing_there(self):
        p = bugreport.make(self.dir, {}, out_dir=self.dir)
        self.assertIn("report.json", zipfile.ZipFile(p).namelist())

    def box(self, answer=None, refuse_upload=False):
        """A report box on this PC: hands out an address, takes the upload."""
        got = {"uploads": []}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def body(self):
                return self.rfile.read(int(self.headers["Content-Length"]))

            def reply(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_POST(self):
                got["ask"] = json.loads(self.body())
                self.reply(*(answer or (200, {"id": "ab12", "method": "PUT", "url": "https://box.test/up", "headers": {"content-type": "application/zip"}})))

            def do_PUT(self):
                got["uploads"].append((self.headers["Content-Type"], self.body()))
                self.reply(403 if refuse_upload else 200, {})
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        here = f"http://127.0.0.1:{srv.server_address[1]}/"
        real = urllib.request.urlopen

        def local(req, timeout=None):  # the https address it hands out leads back here
            if req.full_url.startswith("https://box.test/"):
                req = urllib.request.Request(here, req.data, dict(req.headers), method=req.get_method())
            return real(req, timeout=timeout)
        p = mock.patch("urllib.request.urlopen", local)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(bugreport.send, "__defaults__", (here,))
        p.start()
        self.addCleanup(p.stop)
        return got

    def press(self, **kw):
        with mock.patch.object(bugreport, "desktop", return_value=self.dir), mock.patch.object(bugreport, "show") as show:
            ok, msg = app.bug_report(**kw)
        return ok, msg, show

    def test_send_report(self):
        got = self.box()
        self.make(5)
        before = set(os.listdir(self.dir))
        user = os.path.basename(os.path.expanduser("~"))
        ok, msg, show = self.press(note=f"stuck at the door, I am {user}", who="Somebody")
        self.assertTrue(ok, msg)
        self.assertIn("ab12", msg)
        show.assert_not_called()
        self.assertEqual(set(os.listdir(self.dir)), before)  # nothing left lying around
        kind, data = got["uploads"][0]
        self.assertEqual((kind, len(data)), ("application/zip", got["ask"]["size"]))
        z = zipfile.ZipFile(io.BytesIO(data))
        info = json.loads(z.read("report.json"))
        self.assertEqual((info["version"], info["state"], info["from"]), (app.UPDATE["current"], "stopped", "Somebody"))
        self.assertIn("stuck at the door", info["note"])
        text = "".join(z.read(n).decode("utf-8") for n in z.namelist() if not n.endswith(".jpg"))
        self.assertNotIn(app.TOKEN, text)
        self.assertNotIn(user.lower(), text.lower())

    def test_if_it_cant_be_sent_its_on_the_desktop(self):
        for answer, refuse, why in (((429, {"error": "Too many reports right now, try again later."}), False, "Too many reports"),
                                    ((500, "oops"), False, "answered 500"), (None, True, "refused (403)"),
                                    ((200, {"url": "http://nowhere/", "id": "x"}), False, "strange address"), ((200, {}), False, "no connection")):
            self.box(answer, refuse)
            self.make(3)
            ok, msg, show = self.press()
            self.assertFalse(ok)
            self.assertIn(why, msg)
            path = show.call_args[0][0]
            self.assertIn(os.path.basename(path), msg)
            self.assertIn("report.json", zipfile.ZipFile(path).namelist())
            os.remove(path)

    def test_no_internet(self):
        self.make(3)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            ok, msg, show = self.press()
        self.assertFalse(ok)
        self.assertIn("no connection", msg)
        self.assertTrue(os.path.exists(show.call_args[0][0]))

    def test_the_last_logs_survive_a_new_start(self):
        for i in range(7):
            self.write(app.LOG, f"session {i}")
            os.utime(app.LOG, (1.7e9 + i * 60,) * 2)
            app.keep_old_log()
        got = sorted(os.listdir(app.OLD_LOGS))
        self.assertEqual(len(got), 5)
        with open(os.path.join(app.OLD_LOGS, got[-1])) as f:
            self.assertEqual(f.read(), "session 6")
        names = zipfile.ZipFile(bugreport.make(self.dir, {}, out_dir=self.dir)).namelist()
        self.assertIn("earlier/" + got[-1], names)


if __name__ == "__main__":
    unittest.main()
