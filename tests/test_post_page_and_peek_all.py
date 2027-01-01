"""POST cannot fetch the page, and --all --peek does not move the cursor.

Stdlib only. The server binds localhost and writes only inside a temp dir.
"""

import http.client
import json
import os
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


class PostPageAndPeekAllTests(unittest.TestCase):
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
            fh.write("<html>PAGE-MARKER-DO-NOT-LEAK</html>\n")
        questions = [
            {
                "id": "q1",
                "project": "LOAN",
                "type": "yesno",
                "question": "SENTINEL-QUESTION-TEXT",
                "options": [],
                "context": "",
                "status": "open",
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
            json.dump(questions, fh)
            fh.write("\n")

    def _log(self):
        if not os.path.exists(server.LOG_FILE):
            return ""
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            return fh.read()

    def test_post_page_routes_do_not_serve_or_answer(self):
        forged = b'{"id":"q1","answer":"yes-forged"}'
        for path in ("/", "/index.html"):
            status, body, hdrs = http_request(
                self.host,
                self.port,
                "POST",
                path + "?key=" + TOKEN,
                body=forged,
                headers={
                    "Content-Type": "application/json",
                    "Content-Length": str(len(forged)),
                },
            )
            self.assertEqual(status, 404, body)
            self.assertEqual(json.loads(body)["error"], "not found")
            self.assertEqual(hdrs.get("connection"), "close")
            self.assertNotIn(b"PAGE-MARKER-DO-NOT-LEAK", body)
            self.assertNotIn(TOKEN.encode(), body)
            self.assertNotIn(b"SENTINEL-QUESTION-TEXT", body)
            self.assertNotIn(b"yes-forged", body)

        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["status"], "open")

        status, body, _hdrs = http_request(
            self.host, self.port, "GET", "/?key=" + TOKEN
        )
        self.assertEqual(status, 200, body)
        self.assertIn(b"PAGE-MARKER-DO-NOT-LEAK", body)
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)

    def test_all_and_peek_print_history_without_moving_cursor(self):
        # answers.py resolves the ledger next to the script, not the cwd.
        script = os.path.join(self.dir, "answers.py")
        with open(os.path.join(ROOT, "answers.py"), encoding="utf-8") as src:
            with open(script, "w", encoding="utf-8") as dst:
                dst.write(src.read())
        ledger = os.path.join(self.dir, "answers.jsonl")
        cursor = os.path.join(self.dir, ".answers_cursor")
        rows = [
            {"ts": "2026-01-01T00:00:00", "id": "old", "answer": "OLD-ROW-SHOULD-STAY-HIDDEN"},
            {"ts": "2026-01-03T00:00:00", "id": "new", "answer": "NEW-ROW"},
        ]
        with open(ledger, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")
        with open(cursor, "w", encoding="utf-8") as fh:
            fh.write("2026-01-02T00:00:00\n")
        with open(ledger, encoding="utf-8") as fh:
            before = fh.read()

        env = os.environ.copy()
        proc = subprocess.run(
            [sys.executable, script, "--all", "--peek"],
            cwd=self.dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        printed = [json.loads(line) for line in proc.stdout.splitlines() if line]
        self.assertEqual([row["id"] for row in printed], ["old", "new"])
        self.assertIn("OLD-ROW-SHOULD-STAY-HIDDEN", proc.stdout)
        self.assertIn("NEW-ROW", proc.stdout)
        with open(cursor, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "2026-01-02T00:00:00\n")
        with open(ledger, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)

        proc = subprocess.run(
            [sys.executable, script],
            cwd=self.dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        printed = [json.loads(line) for line in proc.stdout.splitlines() if line]
        self.assertEqual([row["id"] for row in printed], ["new"])
        self.assertNotIn("OLD-ROW-SHOULD-STAY-HIDDEN", proc.stdout)


if __name__ == "__main__":
    unittest.main()
