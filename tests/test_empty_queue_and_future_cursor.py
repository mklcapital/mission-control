"""An empty queue stays empty, and a future cursor does not replay answers.

GET /api/questions on `[]` must return an empty list without rewriting the
file. A cursor ahead of every ledger row must hide those rows and must not
move backward, or an old answer would be delivered again.

Stdlib only. The server binds localhost and writes only inside a temp dir.
answers.py is copied beside the temp ledger so the repo ledger is untouched.
"""

import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import server


TOKEN = "unit-test-key"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


class EmptyQueueTests(unittest.TestCase):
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
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            fh.write("[]\n")

    def test_empty_queue_returns_an_empty_list_and_keeps_the_file(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            before = fh.read()
        status, body, hdrs = http_request(
            self.host, self.port, "GET", "/api/questions?key=" + TOKEN
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body), [])
        self.assertNotIn("connection", hdrs)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        self.assertFalse(os.path.exists(server.QUESTIONS_FILE + ".tmp"))

        payload = json.dumps({
            "id": "q1",
            "answer": "yes",
            "note": "NOTE-SECRET",
        }).encode()
        status, body, hdrs = http_request(
            self.host,
            self.port,
            "POST",
            "/api/answer?key=" + TOKEN,
            body=payload,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(payload)),
            },
        )
        self.assertEqual(status, 404, body)
        self.assertEqual(json.loads(body)["error"], "unknown question id")
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(b"NOTE-SECRET", body)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))

        log = ""
        if os.path.exists(server.LOG_FILE):
            with open(server.LOG_FILE, encoding="utf-8") as fh:
                log = fh.read()
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertIn("key=REDACTED", log)


class FutureCursorTests(unittest.TestCase):
    def test_future_cursor_hides_older_rows_and_does_not_move_backward(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        shutil.copy(os.path.join(ROOT, "answers.py"), os.path.join(tmp.name, "answers.py"))
        answers = os.path.join(tmp.name, "answers.jsonl")
        cursor = os.path.join(tmp.name, ".answers_cursor")
        rows = [
            {"ts": "2026-01-02T00:00:00", "id": "q1", "answer": "OLD-ROW-SHOULD-STAY-HIDDEN"},
            {"ts": "2026-01-03T00:00:00", "id": "q2", "answer": "ALSO-HIDDEN"},
        ]
        with open(answers, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")
        with open(cursor, "w", encoding="utf-8") as fh:
            fh.write("2026-12-01T00:00:00\n")

        proc = subprocess.run(
            [sys.executable, os.path.join(tmp.name, "answers.py")],
            cwd=tmp.name,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertIn("# no new answers", proc.stderr)
        self.assertNotIn("OLD-ROW-SHOULD-STAY-HIDDEN", proc.stdout)
        self.assertNotIn("ALSO-HIDDEN", proc.stderr)
        with open(cursor, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "2026-12-01T00:00:00\n")
        with open(answers, encoding="utf-8") as fh:
            ledger = fh.read()
        self.assertIn("OLD-ROW-SHOULD-STAY-HIDDEN", ledger)
        self.assertIn("ALSO-HIDDEN", ledger)


if __name__ == "__main__":
    unittest.main()
