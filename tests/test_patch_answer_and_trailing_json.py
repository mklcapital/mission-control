"""PATCH cannot answer a question, and trailing junk after JSON is rejected.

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


class PatchAnswerAndTrailingJsonTests(unittest.TestCase):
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

    def test_patch_does_not_answer_or_leak(self):
        forged = b'{"id":"q1","answer":"yes-forged"}'
        status, body, _hdrs = http_request(
            self.host,
            self.port,
            "PATCH",
            "/api/answer?key=" + TOKEN,
            body=forged,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(forged)),
            },
        )
        self.assertEqual(status, 501, body)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", body)
        self.assertNotIn(b"yes-forged", body)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["status"], "open")
        log = self._log()
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)

        status, body, _hdrs = http_request(
            self.host, self.port, "GET", "/api/questions?key=" + TOKEN
        )
        self.assertEqual(status, 200, body)
        queue = json.loads(body)
        self.assertEqual(queue[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(queue[0]["status"], "open")

    def test_trailing_json_junk_does_not_answer(self):
        payload = b'{"id":"q1","answer":"yes","note":"NOTE-SECRET"}TRAIL-JUNK'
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
        self.assertEqual(status, 400, body)
        self.assertEqual(json.loads(body)["error"], "bad json")
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(TOKEN.encode(), body)
        self.assertNotIn(b"NOTE-SECRET", body)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["status"], "open")

        good = b'{"id":"q1","answer":"yes","note":"NOTE-SECRET"}'
        status, body, hdrs = http_request(
            self.host,
            self.port,
            "POST",
            "/api/answer?key=" + TOKEN,
            body=good,
            headers={
                "Content-Type": "application/json",
                "Content-Length": str(len(good)),
            },
        )
        self.assertEqual(status, 200, body)
        self.assertNotIn("connection", hdrs)
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [line for line in fh.read().splitlines() if line]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["note"], "NOTE-SECRET")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-QUESTION-TEXT")
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            questions = json.load(fh)
        self.assertEqual(questions[0]["status"], "answered")
        self.assertEqual(questions[0]["answer_summary"], "yes [note: NOTE-SECRET]")
        self.assertEqual(questions[1]["status"], "open")
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)


if __name__ == "__main__":
    unittest.main()
