"""The access key is case-sensitive, and ask.py rejects an unknown type.

An uppercased copy of the query key must not read the queue or record an
answer. `--type YESNO` must not write a question.

Stdlib only. The server binds localhost and writes only inside a temp dir.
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


class TokenCaseAndInvalidTypeTests(unittest.TestCase):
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
                "status": "open",
            },
            {
                "id": "q2",
                "project": "OTHER",
                "type": "yesno",
                "question": "SECOND-QUESTION",
                "options": ["yes", "no"],
                "context": "",
                "status": "open",
            },
        ]
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump(queue, fh)

    def _queue(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def _log(self):
        if not os.path.exists(server.LOG_FILE):
            return ""
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            return fh.read()

    def test_uppercased_query_key_does_not_authorize(self):
        wrong = TOKEN.upper()
        self.assertNotEqual(wrong, TOKEN)

        status, body, hdrs = http_request(
            self.host, self.port, "GET", "/api/questions?key=%s" % wrong,
        )
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body.decode("utf-8")), {"error": "bad or missing key"})
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", body)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertNotIn(wrong.encode(), body)

        status, body, hdrs = http_request(
            self.host, self.port, "POST", "/api/answer?key=%s" % wrong,
            body=json.dumps({"id": "q1", "answer": "yes", "note": "NOTE-SECRET"}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "open")
        self.assertEqual(queue[1]["status"], "open")
        self.assertNotIn(b"NOTE-SECRET", body)

        status, body, hdrs = http_request(
            self.host, self.port, "GET", "/api/questions?key=%s" % TOKEN,
        )
        self.assertEqual(status, 200)
        self.assertNotEqual(hdrs.get("connection"), "close")
        payload = json.loads(body.decode("utf-8"))
        self.assertEqual(payload[0]["question"], "SENTINEL-QUESTION-TEXT")
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)

    def test_unknown_ask_type_writes_no_question(self):
        ask_dir = tempfile.mkdtemp(dir=self.tmp.name)
        ask_path = os.path.join(ask_dir, "ask.py")
        shutil.copy(os.path.join(os.path.dirname(server.__file__), "ask.py"), ask_path)
        questions = os.path.join(ask_dir, "questions.json")
        proc = subprocess.run(
            [
                sys.executable, ask_path,
                "--project", "LOAN",
                "--type", "YESNO",
                "--q", "SENTINEL-QUESTION-TEXT",
            ],
            cwd=ask_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("invalid choice", proc.stderr)
        self.assertIn("YESNO", proc.stderr)
        self.assertFalse(os.path.exists(questions))
        self.assertFalse(os.path.exists(questions + ".tmp"))
        self.assertNotIn("SENTINEL-QUESTION-TEXT", proc.stdout)
