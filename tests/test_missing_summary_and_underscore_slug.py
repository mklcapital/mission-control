"""An answered question with no summary still conflicts, and underscores leave the slug.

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


class MissingSummaryTests(unittest.TestCase):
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
        self.rows = [
            {
                "id": "q1",
                "project": "LOAN",
                "question": self.question,
                "status": "answered",
                "options": ["yes", "no"],
            },
            {
                "id": "q2",
                "project": "OTHER",
                "question": "SECOND-QUESTION",
                "status": "open",
                "options": ["yes", "no"],
            },
        ]
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump(self.rows, fh)
        with open(server.QUESTIONS_FILE, "rb") as fh:
            self.original = fh.read()

    def request(self, method, path, body=None, headers=None):
        return http_request(self.host, self.port, method, path, body, headers)

    def post(self, qid, answer):
        body = json.dumps({
            "id": qid,
            "answer": answer,
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        path = "/api/answer?key=" + quote(TOKEN)
        return self.request("POST", path, body, headers)

    def test_missing_summary_conflicts_and_the_sibling_can_still_be_answered(self):
        # status answered is enough. A missing summary must not look like a
        # fresh question, and it must not block a different id.
        status, payload, hdrs = self.post("q1", "yes")
        self.assertEqual(status, 409)
        self.assertEqual(hdrs.get("connection"), "close")
        body = json.loads(payload)
        self.assertEqual(body["error"], "already answered")
        self.assertEqual(body["answer_summary"], "")
        self.assertEqual(body["answered_ts"], "")
        self.assertNotIn(TOKEN, payload.decode())
        self.assertNotIn("FORGED-PROJECT", payload.decode())
        self.assertNotIn(self.question, payload.decode())
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        with open(server.QUESTIONS_FILE, "rb") as fh:
            self.assertEqual(fh.read(), self.original)

        status, payload, hdrs = self.post("q2", "yes")
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["status"], "answered")
        self.assertNotIn("answer_summary", rows[0])
        self.assertNotIn("answered_ts", rows[0])
        self.assertEqual(rows[1]["status"], "answered")
        self.assertEqual(rows[1]["answer_summary"], "yes")
        self.assertEqual(rows[1]["project"], "OTHER")
        self.assertEqual(rows[1]["question"], "SECOND-QUESTION")
        self.assertNotIn("FORGED-PROJECT", json.dumps(rows))
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q2")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "OTHER")
        self.assertEqual(row["question"], "SECOND-QUESTION")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("q1", lines[0])
        self.assertNotIn(TOKEN, lines[0])

        status, payload, hdrs = self.post("q2", "no")
        self.assertEqual(status, 409)
        self.assertEqual(hdrs.get("connection"), "close")
        again = json.loads(payload)
        self.assertEqual(again["error"], "already answered")
        self.assertEqual(again["answer_summary"], "yes")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertIn("ANSWER q2 = yes", log)
        self.assertNotIn("ANSWER q1", log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn(self.question, log)


class UnderscoreSlugTests(unittest.TestCase):
    def test_underscore_is_removed_from_the_slug_and_kept_in_the_question(self):
        # `_` is not a word break and not a hyphen. The id must not keep it,
        # and the stored question must not lose it.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, ask, "QUESTIONS_FILE", ask.QUESTIONS_FILE)
        self.addCleanup(setattr, ask, "LOCK_FILE", ask.LOCK_FILE)
        ask.QUESTIONS_FILE = os.path.join(tmp.name, "questions.json")
        ask.LOCK_FILE = os.path.join(tmp.name, ".queue.lock")
        old = sys.argv
        sys.argv = [
            "ask.py", "--project", "loan", "--type", "yesno",
            "--q", "Ship_it now?",
        ]
        stdout = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout):
                ask.main()
        finally:
            sys.argv = old
        qid = stdout.getvalue().strip()
        self.assertTrue(qid.endswith("-shipit-now"), qid)
        self.assertNotIn("_", qid)
        self.assertNotIn("ship-it", qid)
        self.assertNotIn("ship_it", qid)
        self.assertNotIn("?", qid)
        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], qid)
        self.assertEqual(rows[0]["question"], "Ship_it now?")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
