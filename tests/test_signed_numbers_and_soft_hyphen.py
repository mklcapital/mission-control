"""Negative and fractional answers stay text, and a soft hyphen does not split a slug.

JSON -1 is truthy, so it is stored as \"-1\" rather than dropped. JSON 1.5
is stored as \"1.5\", not truncated to \"1\". A soft hyphen is not a word
character, so it collides with the same words written without it. Stdlib only.
The server binds localhost and every data file is in a temp dir.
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


TOKEN = "unit-test-key"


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


class SignedNumberAnswerTests(unittest.TestCase):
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
            json.dump([
                {
                    "id": "q1",
                    "project": "LOAN",
                    "question": "SENTINEL-QUESTION-TEXT",
                    "status": "open",
                    "options": ["yes", "no"],
                },
                {
                    "id": "q2",
                    "project": "OTHER",
                    "question": "SECOND-QUESTION",
                    "status": "open",
                },
            ], fh)

    def post(self, body):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(raw)),
        }
        return http_request(self.host, self.port, "POST", path, raw, headers)

    def test_negative_and_fraction_stay_text(self):
        body = (
            '{"id":"q1","answer":-1,"other_text":1.5,'
            '"project":"FORGED-PROJECT","question":"FORGED-QUESTION"}'
        )
        status, payload, hdrs = self.post(body)
        self.assertEqual(status, 200, payload)
        self.assertNotIn("connection", hdrs)
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertNotIn(b"FORGED-PROJECT", payload)
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)

        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved[0]["status"], "answered")
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(saved[0]["options"], ["yes", "no"])
        self.assertEqual(saved[0]["answer_summary"], "-1 — 1.5")
        self.assertNotEqual(saved[0]["answer_summary"], "-1 — 1")
        self.assertNotEqual(saved[0]["answer_summary"], "-1 — 2")
        self.assertNotIn("FORGED-PROJECT", saved[0]["answer_summary"])
        self.assertEqual(saved[1]["id"], "q2")
        self.assertEqual(saved[1]["status"], "open")
        self.assertNotIn("answer_summary", saved[1])

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "-1")
        self.assertIs(type(row["answer"]), str)
        self.assertEqual(row["other_text"], "1.5")
        self.assertIs(type(row["other_text"]), str)
        self.assertNotEqual(row["other_text"], "1")
        self.assertNotEqual(row["other_text"], "2")
        self.assertEqual(row["note"], "")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])
        self.assertNotIn("[note:", lines[0])

        status, payload, hdrs = self.post('{"id":"q1","answer":"no"}')
        self.assertEqual(status, 409, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        err = json.loads(payload)
        self.assertEqual(err["error"], "already answered")
        self.assertEqual(err["answer_summary"], "-1 — 1.5")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            still = json.load(fh)
        self.assertEqual(still[1]["status"], "open")

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = -1 — 1.5", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)
        self.assertNotIn("ANSWER q2", log)


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261214-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-14T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class SoftHyphenSlugTests(unittest.TestCase):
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

    def test_soft_hyphen_collides_with_the_unbroken_slug(self):
        soft = "pre\u00adapproved now?"
        first = self.run_ask("--project", "LOAN", "--type", "yesno", "--q", soft)
        second = self.run_ask(
            "--project", "LOAN", "--type", "yesno", "--q", "preapproved now?",
        )
        self.assertEqual(first, "20261214-100000-preapproved-now")
        self.assertNotIn("\u00ad", first)
        self.assertNotIn("pre-approved", first)
        self.assertEqual(second, first + "-500")
        self.assertNotEqual(second, first)

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], first)
        self.assertEqual(rows[0]["question"], soft)
        self.assertIn("\u00ad", rows[0]["question"])
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["id"], second)
        self.assertEqual(rows[1]["question"], "preapproved now?")
        self.assertNotIn("\u00ad", rows[1]["question"])
        self.assertEqual(rows[1]["status"], "open")
        self.assertEqual(rows[1]["type"], "yesno")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
