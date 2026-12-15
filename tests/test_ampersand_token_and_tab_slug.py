"""A token containing & is one query value, and a tab is not a slug space.

Stdlib only. The server binds localhost and every data file is in a temp dir.
"""

import contextlib
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import ask
import server


TOKEN = "ab&cd"


def start_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    host, port = httpd.server_address
    return host, port, httpd


def http_request(host, port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        payload = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, payload, hdrs
    finally:
        conn.close()


class AmpersandTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.host, cls.port, cls.httpd = start_server()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=self.tmp.name)
        for name in (
            "QUESTIONS_FILE", "ANSWERS_FILE", "LOG_FILE", "LOCK_FILE",
            "INDEX_FILE", "TOKEN",
        ):
            self.addCleanup(setattr, server, name, getattr(server, name))
        server.QUESTIONS_FILE = os.path.join(self.dir, "questions.json")
        server.ANSWERS_FILE = os.path.join(self.dir, "answers.jsonl")
        server.LOG_FILE = os.path.join(self.dir, "server.log")
        server.LOCK_FILE = os.path.join(self.dir, ".queue.lock")
        server.INDEX_FILE = os.path.join(self.dir, "index.html")
        server.TOKEN = TOKEN
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump([{
                "id": "q1",
                "project": "LOAN",
                "question": "SENTINEL-QUESTION-TEXT",
                "status": "open",
            }], fh)

    def test_raw_ampersand_does_not_authorize(self):
        # parse_qs splits on &. The raw token is two parameters, so it must
        # not open the queue. The percent-encoded form is the whole token.
        raw = "/api/questions?key=ab&cd"
        status, payload, hdrs = http_request(self.host, self.port, "GET", raw)
        self.assertEqual(status, 403)
        self.assertEqual(hdrs.get("connection"), "close")
        body = json.loads(payload)
        self.assertEqual(body["error"], "bad or missing key")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)
        self.assertNotIn(TOKEN.encode(), payload)

        encoded = "/api/questions?key=%s" % quote(TOKEN)
        self.assertIn("%26", encoded)
        self.assertNotIn("&cd", encoded)
        status, payload, hdrs = http_request(self.host, self.port, "GET", encoded)
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        rows = json.loads(payload)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "q1")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("ab%26cd", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261215-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-15T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class TabSlugTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, ask, "QUESTIONS_FILE", ask.QUESTIONS_FILE)
        self.addCleanup(setattr, ask, "LOCK_FILE", ask.LOCK_FILE)
        self.addCleanup(setattr, ask, "datetime", ask.datetime)
        self.addCleanup(setattr, ask.time, "time", ask.time.time)
        ask.QUESTIONS_FILE = os.path.join(self.tmp.name, "questions.json")
        ask.LOCK_FILE = os.path.join(self.tmp.name, ".queue.lock")
        ask.datetime = FrozenDateTime
        ask.time.time = lambda: 1700000000.5

    def run_ask(self, *args):
        stdout = io.StringIO()
        old = sys.argv
        sys.argv = ["ask.py", *args]
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                ask.main()
        finally:
            sys.argv = old
        return stdout.getvalue().strip()

    def test_tab_is_not_a_word_break(self):
        # The slug keeps letters and spaces only. A tab disappears, so
        # "Ship<tab>it now" collides with "shipit now", not "ship it now".
        question = "Ship\tit now"
        first = self.run_ask("--project", "LOAN", "--type", "yesno", "--q", question)
        second = self.run_ask(
            "--project", "LOAN", "--type", "yesno", "--q", "shipit now",
        )
        self.assertEqual(first, "20261215-100000-shipit-now")
        self.assertNotIn("\t", first)
        self.assertNotIn("ship-it", first)
        self.assertEqual(second, first + "-500")
        self.assertNotEqual(second, first)

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], first)
        self.assertEqual(rows[0]["question"], question)
        self.assertIn("\t", rows[0]["question"])
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["id"], second)
        self.assertEqual(rows[1]["question"], "shipit now")
        self.assertNotIn("\t", rows[1]["question"])
        self.assertEqual(rows[1]["status"], "open")
        self.assertEqual(rows[1]["type"], "yesno")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
