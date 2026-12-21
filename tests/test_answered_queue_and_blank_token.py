"""Answered questions stay visible, and a blank token file is reminted.

GET /api/questions must still return an answered card so a second device can
see the receipt. A blank token.txt must not leave the server with an empty
secret that a missing key could match.

Stdlib only. The server binds localhost and writes only inside a temp dir.
"""

import http.client
import json
import os
import stat
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import server


TOKEN = "unit-test-key"


def start_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd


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


class AnsweredQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.httpd = start_server()
        cls.host, cls.port = cls.httpd.server_address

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
        with open(server.INDEX_FILE, "w", encoding="utf-8") as fh:
            fh.write("<html>queue</html>\n")
        queue = [
            {
                "id": "q1",
                "project": "LOAN",
                "type": "yesno",
                "question": "SENTINEL-QUESTION-TEXT",
                "options": ["yes", "no"],
                "context": "",
                "status": "answered",
                "answered_ts": "2026-12-21T10:00:00+00:00",
                "answer_summary": "yes",
            },
            {
                "id": "q2",
                "project": "OTHER",
                "type": "yesno",
                "question": "SECOND-QUESTION",
                "options": [],
                "context": "",
                "status": "open",
            },
        ]
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump(queue, fh)
            fh.write("\n")

    def test_get_returns_the_answered_receipt_and_the_open_sibling(self):
        status, body, hdrs = http_request(
            self.host, self.port, "GET", "/api/questions?key=" + TOKEN
        )
        self.assertEqual(status, 200, body)
        self.assertNotIn("connection", hdrs)
        rows = json.loads(body)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], "q1")
        self.assertEqual(rows[0]["status"], "answered")
        self.assertEqual(rows[0]["answer_summary"], "yes")
        self.assertEqual(rows[0]["answered_ts"], "2026-12-21T10:00:00+00:00")
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[1]["id"], "q2")
        self.assertEqual(rows[1]["status"], "open")
        self.assertEqual(rows[1]["question"], "SECOND-QUESTION")
        self.assertNotIn(TOKEN.encode(), body)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))

        log = ""
        if os.path.exists(server.LOG_FILE):
            with open(server.LOG_FILE, encoding="utf-8") as fh:
                log = fh.read()
        self.assertNotIn(TOKEN, log)
        self.assertIn("key=REDACTED", log)


class BlankTokenTests(unittest.TestCase):
    def test_blank_token_file_is_reminted_and_empty_key_is_denied(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        token_file = os.path.join(tmp.name, "token.txt")
        with open(token_file, "w", encoding="utf-8") as fh:
            fh.write("  \n")
        self.addCleanup(setattr, server, "TOKEN_FILE", server.TOKEN_FILE)
        server.TOKEN_FILE = token_file

        minted = server.ensure_token()
        self.assertTrue(minted)
        self.assertNotEqual(minted.strip(), "")
        with open(token_file, encoding="utf-8") as fh:
            stored = fh.read()
        self.assertEqual(stored, minted + "\n")
        mode = stat.S_IMODE(os.stat(token_file).st_mode)
        self.assertEqual(mode, 0o600)

        httpd = start_server()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        host, port = httpd.server_address
        self.addCleanup(setattr, server, "TOKEN", server.TOKEN)
        server.TOKEN = minted
        questions = os.path.join(tmp.name, "questions.json")
        with open(questions, "w", encoding="utf-8") as fh:
            fh.write("[]\n")
        self.addCleanup(setattr, server, "QUESTIONS_FILE", server.QUESTIONS_FILE)
        self.addCleanup(setattr, server, "LOG_FILE", server.LOG_FILE)
        self.addCleanup(setattr, server, "LOCK_FILE", server.LOCK_FILE)
        server.QUESTIONS_FILE = questions
        server.LOG_FILE = os.path.join(tmp.name, "server.log")
        server.LOCK_FILE = os.path.join(tmp.name, ".queue.lock")

        status, body, hdrs = http_request(host, port, "GET", "/api/questions?key=")
        self.assertEqual(status, 403, body)
        self.assertEqual(json.loads(body)["error"], "bad or missing key")
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(minted.encode(), body)

        status, body, hdrs = http_request(
            host, port, "GET", "/api/questions?key=" + minted
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), [])
        self.assertNotIn("connection", hdrs)


if __name__ == "__main__":
    unittest.main()
