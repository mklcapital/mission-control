"""A POST with no Content-Length is rejected, and a project newline stays one row.

Stdlib only. The server binds localhost and every data file is in a temp dir.
"""

import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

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
    import http.client
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        payload = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, payload, hdrs
    finally:
        conn.close()


def post_without_length(host, port, path, body):
    sock = socket.create_connection((host, port), timeout=5)
    try:
        req = (
            "POST %s HTTP/1.1\r\n"
            "Host: %s:%s\r\n"
            "Connection: close\r\n"
            "\r\n" % (path, host, port)
        ).encode() + body
        sock.sendall(req)
        data = b""
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    finally:
        sock.close()
    head, _, payload = data.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    status = int(lines[0].split()[1])
    hdrs = {}
    for line in lines[1:]:
        if not line:
            continue
        key, value = line.split(":", 1)
        hdrs[key.lower()] = value.strip()
    return status, payload, hdrs


class MissingContentLengthTests(unittest.TestCase):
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
        self.questions = [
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
        ]
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump(self.questions, fh)

    def test_missing_content_length_does_not_append(self):
        # No Content-Length must not be treated as "read whatever arrived".
        # The body below would otherwise answer q1.
        body = b'{"id":"q1","answer":"yes","note":"NOTE-SECRET","project":"FORGED-PROJECT"}'
        path = "/api/answer?key=%s" % TOKEN
        status, payload, hdrs = post_without_length(self.host, self.port, path, body)
        self.assertEqual(status, 400)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "bad content-length")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)
        self.assertNotIn(b"NOTE-SECRET", payload)
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            still = json.load(fh)
        self.assertEqual(still[0]["status"], "open")
        self.assertEqual(still[1]["status"], "open")
        self.assertNotIn("answer_summary", still[0])

        good = b'{"id":"q1","answer":"yes"}'
        status, payload, hdrs = http_request(
            self.host, self.port, "POST", path, body=good,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        self.assertTrue(json.loads(payload)["ok"])
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotEqual(row["project"], "FORGED-PROJECT")
        self.assertNotIn("NOTE-SECRET", lines[0])
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            after = json.load(fh)
        self.assertEqual(after[0]["status"], "answered")
        self.assertEqual(after[0]["answer_summary"], "yes")
        self.assertEqual(after[1]["status"], "open")
        self.assertEqual(after[1]["id"], "q2")
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261217-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-17T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class NewlineProjectTests(unittest.TestCase):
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

    def test_newline_in_project_stays_one_json_row(self):
        # A newline plus a forged object must stay inside the project string.
        # json.dump keeps one array; the slug does not absorb the injection.
        project = 'loan\n{"id":"forged","question":"FORGED-QUESTION"}'
        question = "Ship it now"
        qid = self.run_ask("--project", project, "--type", "yesno", "--q", question)
        self.assertEqual(qid, "20261217-100000-ship-it-now")
        self.assertNotIn("\n", qid)
        self.assertNotIn("forged", qid)
        self.assertNotIn("FORGED", qid)

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            raw = fh.read()
        rows = json.loads(raw)
        self.assertEqual(len(rows), 1)
        stored = rows[0]
        self.assertEqual(stored["id"], qid)
        self.assertEqual(stored["question"], question)
        self.assertEqual(stored["project"], 'LOAN\n{"ID":"FORGED","QUESTION":"FORGED-QUESTION"}')
        self.assertNotEqual(stored["project"], "LOAN")
        self.assertIn("\n", stored["project"])
        self.assertEqual(stored["type"], "yesno")
        self.assertEqual(stored["options"], [])
        self.assertEqual(stored["context"], "")
        self.assertEqual(stored["status"], "open")
        self.assertNotIn("FORGED-QUESTION", stored["question"])
        self.assertNotIn("FORGED-QUESTION", stored["id"])
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))
        # The forged object is escaped inside one string, not a second element.
        self.assertEqual(raw.count('"id"'), 1)
        self.assertIn("\\n", raw)
        self.assertNotIn("\n{\"id\"", raw)


if __name__ == "__main__":
    unittest.main()
