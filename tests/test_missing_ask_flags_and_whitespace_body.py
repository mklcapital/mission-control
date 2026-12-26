"""ask.py must not write a question when a required flag is missing, and a
whitespace-only answer body must not mark a question answered.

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


class MissingAskFlagsAndWhitespaceBodyTests(unittest.TestCase):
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

    def _run_ask(self, args):
        ask_dir = tempfile.mkdtemp(dir=self.tmp.name)
        ask_path = os.path.join(ask_dir, "ask.py")
        shutil.copy(os.path.join(os.path.dirname(server.__file__), "ask.py"), ask_path)
        questions = os.path.join(ask_dir, "questions.json")
        proc = subprocess.run(
            [sys.executable, ask_path, *args],
            cwd=ask_dir,
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc, questions

    def test_missing_required_ask_flags_write_no_question(self):
        cases = [
            ["--type", "yesno", "--q", "SENTINEL-QUESTION-TEXT"],
            ["--project", "LOAN", "--type", "yesno"],
            ["--project", "LOAN", "--q", "SENTINEL-QUESTION-TEXT"],
        ]
        for args in cases:
            proc, questions = self._run_ask(args)
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("required", proc.stderr)
            self.assertFalse(os.path.exists(questions), args)
            self.assertFalse(os.path.exists(questions + ".tmp"), args)
            self.assertNotIn("SENTINEL-QUESTION-TEXT", proc.stdout)

    def test_whitespace_only_body_does_not_answer(self):
        body = "   \n\t  "
        status, payload, hdrs = http_request(
            self.host, self.port, "POST", "/api/answer?key=%s" % TOKEN,
            body=body,
            headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(payload.decode("utf-8")), {"error": "bad json"})
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "open")
        self.assertEqual(queue[1]["status"], "open")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)
        self.assertNotIn(TOKEN.encode(), payload)

        later = json.dumps({"id": "q1", "answer": "yes", "note": "NOTE-SECRET"})
        status, payload, hdrs = http_request(
            self.host, self.port, "POST", "/api/answer?key=%s" % TOKEN,
            body=later,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertNotEqual(hdrs.get("connection"), "close")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["answer"], "yes")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[0]["note"], "NOTE-SECRET")
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "answered")
        self.assertEqual(queue[0]["answer_summary"], "yes [note: NOTE-SECRET]")
        self.assertEqual(queue[1]["status"], "open")
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)
