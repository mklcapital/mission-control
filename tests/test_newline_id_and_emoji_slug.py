"""A wrapped question id still matches, and an emoji is not part of the slug.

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

import answers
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


class NewlineIdTests(unittest.TestCase):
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
        self.question = "SENTINEL-QUESTION-TEXT"
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump([
                {
                    "id": "q1",
                    "project": "LOAN",
                    "question": self.question,
                    "status": "open",
                },
                {
                    "id": "q2",
                    "project": "OTHER",
                    "question": "SECOND-QUESTION",
                    "status": "open",
                },
            ], fh)

    def request(self, method, path, body=None, headers=None):
        return http_request(self.host, self.port, method, path, body, headers)

    def queue(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def post(self, qid):
        body = json.dumps({
            "id": qid,
            "answer": "yes",
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        return self.request("POST", path, body, headers)

    def test_surrounding_newline_matches_and_an_internal_newline_does_not(self):
        # strip() removes a wrapping newline. It must not treat "q1\\nq2"
        # as either question.
        status, payload, hdrs = self.post("\nq1\n")
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        self.assertEqual(json.loads(payload)["ok"], True)

        saved = self.queue()
        self.assertEqual(saved[0]["id"], "q1")
        self.assertEqual(saved[0]["status"], "answered")
        self.assertEqual(saved[0]["answer_summary"], "yes")
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], self.question)
        self.assertEqual(saved[1]["id"], "q2")
        self.assertEqual(saved[1]["status"], "open")
        self.assertNotIn("answer_summary", saved[1])

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], self.question)
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])
        self.assertNotIn("\n", row["id"])

        status, payload, hdrs = self.post("q1\nq2")
        self.assertEqual(status, 404)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "unknown question id")
        after = self.queue()
        self.assertEqual(after[0]["status"], "answered")
        self.assertEqual(after[0]["answer_summary"], "yes")
        self.assertEqual(after[1]["status"], "open")
        self.assertNotIn("answer_summary", after[1])
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("ANSWER q2", log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn(self.question, log)


class EmojiSlugTests(unittest.TestCase):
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
        ask.time.time = lambda: 1700000000.0

    def test_emoji_is_not_part_of_the_slug(self):
        # The question text stays verbatim. The id drops the emoji instead
        # of falling through to the empty-slug "q".
        stdout = io.StringIO()
        old = sys.argv
        sys.argv = [
            "ask.py", "--project", "loan", "--type", "yesno",
            "--q", "🔑 Ship it?",
        ]
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                ask.main()
        finally:
            sys.argv = old
        qid = stdout.getvalue().strip()
        self.assertEqual(qid, "20261209-100000-ship-it")
        self.assertNotIn("🔑", qid)
        self.assertNotEqual(qid.split("-")[-1], "q")
        self.assertNotIn("?", qid)

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            raw = fh.read()
            rows = json.loads(raw)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], qid)
        self.assertEqual(rows[0]["question"], "🔑 Ship it?")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["created_ts"], "2026-12-09T10:00:00+00:00")
        self.assertIn("🔑 Ship it?", raw)
        self.assertNotIn("\\u", raw)
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


class MissingLedgerTests(unittest.TestCase):
    def test_missing_ledger_prints_nothing_and_creates_nothing(self):
        # A poll of a ledger that was never created must not invent the file
        # or a cursor. Either one would change what the next poll returns.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, answers, "ANSWERS_FILE", answers.ANSWERS_FILE)
        self.addCleanup(setattr, answers, "CURSOR_FILE", answers.CURSOR_FILE)
        answers.ANSWERS_FILE = os.path.join(tmp.name, "answers.jsonl")
        answers.CURSOR_FILE = os.path.join(tmp.name, ".answers_cursor")

        def run(args):
            stdout, stderr = io.StringIO(), io.StringIO()
            old = sys.argv
            sys.argv = ["answers.py", *args]
            try:
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    answers.main()
            finally:
                sys.argv = old
            return stdout.getvalue(), stderr.getvalue()

        for args in ([], ["--all"], ["--peek"], ["--since", "2026-01-01T00:00:00"]):
            out, err = run(args)
            self.assertEqual(out, "", args)
            self.assertEqual(err, "# no new answers\n", args)
            self.assertFalse(os.path.exists(answers.ANSWERS_FILE), args)
            self.assertFalse(os.path.exists(answers.CURSOR_FILE), args)


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261209-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-09T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


if __name__ == "__main__":
    unittest.main()
