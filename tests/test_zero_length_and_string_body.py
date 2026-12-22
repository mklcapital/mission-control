"""Zero Content-Length and a JSON string body must not answer a question.

`Content-Length: 00` parses as integer 0, which is not a usable body. A JSON
string is valid JSON but has no id or answer fields. Either case must leave
the queue open so a later real POST can still record one answer.

Stdlib only. The server binds localhost and writes only inside a temp dir.
"""

import http.client
import json
import os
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


class ZeroLengthAndStringBodyTests(unittest.TestCase):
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
                "options": [],
                "context": "",
                "status": "open",
            },
        ]
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump(queue, fh)
            fh.write("\n")

    def questions(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def log_text(self):
        if not os.path.exists(server.LOG_FILE):
            return ""
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            return fh.read()

    def test_zero_padded_length_and_string_body_do_not_answer(self):
        status, body, hdrs = http_request(
            self.host,
            self.port,
            "POST",
            "/api/answer?key=" + TOKEN,
            body=b"",
            headers={"Content-Length": "00", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], "bad content-length")
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        rows = self.questions()
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["status"], "open")
        self.assertNotIn(TOKEN.encode(), body)
        self.assertNotIn(b"NOTE-SECRET", body)

        raw = b'"q1"'
        try:
            status, body, hdrs = http_request(
                self.host,
                self.port,
                "POST",
                "/api/answer?key=" + TOKEN,
                body=raw,
                headers={
                    "Content-Length": str(len(raw)),
                    "Content-Type": "application/json",
                },
            )
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            status, body = None, b""
        # A JSON string is not an answer object. The handler may close the
        # connection; the queue must stay open either way.
        if status is not None:
            self.assertNotEqual(status, 200, body)
            self.assertNotIn(TOKEN.encode(), body)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        rows = self.questions()
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[1]["status"], "open")

        status, body, hdrs = http_request(
            self.host, self.port, "GET", "/api/questions?key=" + TOKEN
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)[0]["status"], "open")
        self.assertNotIn(TOKEN.encode(), body)

        payload = json.dumps({"id": "q1", "answer": "yes", "note": "NOTE-SECRET"}).encode()
        status, body, hdrs = http_request(
            self.host,
            self.port,
            "POST",
            "/api/answer?key=" + TOKEN,
            body=payload,
            headers={
                "Content-Length": str(len(payload)),
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertNotIn("connection", hdrs)
        rows = self.questions()
        self.assertEqual(rows[0]["status"], "answered")
        self.assertEqual(rows[0]["answer_summary"], "yes [note: NOTE-SECRET]")
        self.assertEqual(rows[1]["status"], "open")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [line for line in fh.read().splitlines() if line]
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["id"], "q1")
        self.assertEqual(record["answer"], "yes")
        self.assertEqual(record["project"], "LOAN")
        self.assertEqual(record["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotIn(TOKEN, lines[0])

        log = self.log_text()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)


if __name__ == "__main__":
    unittest.main()
