"""Question ids are case-sensitive, and an empty --since keeps the cursor.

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


class IdCaseTests(unittest.TestCase):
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
                    "options": ["yes", "no"],
                },
                {
                    "id": "Q1",
                    "project": "OTHER",
                    "question": "CAPITAL-QUESTION",
                    "status": "open",
                },
            ], fh)

    def request(self, method, path, body=None, headers=None):
        return http_request(self.host, self.port, method, path, body, headers)

    def queue(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def test_uppercase_id_does_not_answer_and_plus_length_does(self):
        # "Q1" is a different question from "q1". A case-folded match would
        # answer the wrong row (or both).
        wrong = json.dumps({
            "id": "Q1",
            "answer": "yes",
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        # This post targets q1's sibling on purpose, then we answer q1.
        # First prove a mismatched case against q1 does not close q1 when
        # the capital id is absent... both ids exist here, so posting Q1
        # must answer only the capital row.
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {
            "Content-Type": "application/json",
            "Content-Length": "+" + str(len(wrong)),
        }
        status, payload, hdrs = self.request("POST", path, wrong, headers)
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        self.assertEqual(json.loads(payload)["ok"], True)

        saved = self.queue()
        self.assertEqual(saved[0]["id"], "q1")
        self.assertEqual(saved[0]["status"], "open")
        self.assertNotIn("answer_summary", saved[0])
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], self.question)
        self.assertEqual(saved[1]["id"], "Q1")
        self.assertEqual(saved[1]["status"], "answered")
        self.assertEqual(saved[1]["answer_summary"], "yes")
        self.assertEqual(saved[1]["project"], "OTHER")
        self.assertEqual(saved[1]["question"], "CAPITAL-QUESTION")

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "Q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "OTHER")
        self.assertEqual(row["question"], "CAPITAL-QUESTION")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(self.question, lines[0])
        self.assertNotIn(TOKEN, lines[0])

        # A plus-signed Content-Length is still a length. q1 is answered
        # once; a second post is a 409 and does not append.
        yes = json.dumps({
            "id": "q1",
            "answer": "yes",
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        headers = {
            "Content-Type": "application/json",
            "Content-Length": "+" + str(len(yes)),
        }
        status, payload, hdrs = self.request("POST", path, yes, headers)
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        answered = self.queue()
        self.assertEqual(answered[0]["status"], "answered")
        self.assertEqual(answered[0]["answer_summary"], "yes")
        self.assertEqual(answered[0]["project"], "LOAN")
        self.assertEqual(answered[0]["question"], self.question)
        self.assertEqual(answered[1]["status"], "answered")

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 2)
        second = json.loads(lines[1])
        self.assertEqual(second["id"], "q1")
        self.assertEqual(second["project"], "LOAN")
        self.assertEqual(second["question"], self.question)
        self.assertNotIn("FORGED-PROJECT", lines[1])
        self.assertNotIn(TOKEN, lines[1])

        status, payload, hdrs = self.request("POST", path, yes, headers)
        self.assertEqual(status, 409)
        self.assertEqual(hdrs.get("connection"), "close")
        conflict = json.loads(payload)
        self.assertEqual(conflict["error"], "already answered")
        self.assertEqual(conflict["answer_summary"], "yes")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 2)

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertIn("ANSWER Q1 = yes", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(self.question, log)
        self.assertNotIn("CAPITAL-QUESTION", log)
        self.assertNotIn("FORGED-PROJECT", log)


class EmptySinceTests(unittest.TestCase):
    def test_empty_since_follows_the_cursor(self):
        # --since "" is falsy, so it must not mean "everything after the
        # empty string" (which would replay rows the cursor already passed).
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, answers, "ANSWERS_FILE", answers.ANSWERS_FILE)
        self.addCleanup(setattr, answers, "CURSOR_FILE", answers.CURSOR_FILE)
        answers.ANSWERS_FILE = os.path.join(tmp.name, "answers.jsonl")
        answers.CURSOR_FILE = os.path.join(tmp.name, ".answers_cursor")
        with open(answers.ANSWERS_FILE, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "ts": "2026-01-01T00:00:00",
                "id": "q-old",
                "answer": "OLD-ROW-SHOULD-STAY-HIDDEN",
                "project": "LOAN",
                "question": "OLD-QUESTION",
            }) + "\n")
            fh.write(json.dumps({
                "ts": "2026-01-02T00:00:00",
                "id": "q-cursor",
                "answer": "CURSOR-ROW-SHOULD-STAY-HIDDEN",
            }) + "\n")
            fh.write(json.dumps({
                "ts": "2026-01-03T00:00:00",
                "id": "q-new",
                "answer": "NEW-ROW",
                "project": "LOAN",
                "question": "NEW-QUESTION",
            }) + "\n")
        with open(answers.CURSOR_FILE, "w", encoding="utf-8") as fh:
            fh.write("2026-01-02T00:00:00\n")

        def run():
            stdout, stderr = io.StringIO(), io.StringIO()
            old = sys.argv
            sys.argv = ["answers.py", "--since", ""]
            try:
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    answers.main()
            finally:
                sys.argv = old
            return stdout.getvalue(), stderr.getvalue()

        out, err = run()
        self.assertIn("NEW-ROW", out)
        self.assertNotIn("OLD-ROW-SHOULD-STAY-HIDDEN", out)
        self.assertNotIn("CURSOR-ROW-SHOULD-STAY-HIDDEN", out)
        self.assertNotIn("OLD-QUESTION", out)
        self.assertEqual(err, "")
        with open(answers.CURSOR_FILE, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "2026-01-03T00:00:00\n")

        out, err = run()
        self.assertEqual(out, "")
        self.assertIn("# no new answers", err)
        with open(answers.CURSOR_FILE, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "2026-01-03T00:00:00\n")
        with open(answers.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 3)


if __name__ == "__main__":
    unittest.main()
