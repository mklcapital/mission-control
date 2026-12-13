"""Float ids stay distinct, and Content-Length underscores are real digits.

JSON 1.0 stringifies to \"1.0\", so it must not answer the question id \"1\".
Python int() accepts \"6_5537\" as 65537, which is still over the body cap,
and \"2_6\" is still the exact byte length of a small body. Stdlib only.
The server binds localhost and every data file is in a temp dir.
"""

import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import quote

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


class FloatIdAndUnderscoreLengthTests(unittest.TestCase):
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
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump([
                {
                    "id": "1",
                    "project": "LOAN",
                    "question": "INTEGER-QUESTION",
                    "status": "open",
                },
                {
                    "id": "1.0",
                    "project": "OTHER",
                    "question": "FLOAT-QUESTION",
                    "status": "open",
                },
                {
                    "id": "q2",
                    "project": "OTHER",
                    "question": "SECOND-QUESTION",
                    "status": "open",
                },
            ], fh)

    def post_raw(self, body, length):
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {
            "Content-Type": "application/json",
            "Content-Length": length,
        }
        return http_request(self.host, self.port, "POST", path, body, headers)

    def test_float_one_answers_only_the_decimal_id(self):
        body = b'{"id":1.0,"answer":"yes","project":"FORGED-PROJECT","question":"FORGED-QUESTION"}'
        status, payload, hdrs = self.post_raw(body, str(len(body)))
        self.assertEqual(status, 200, payload)
        self.assertNotIn("connection", hdrs)
        self.assertNotIn(TOKEN.encode(), payload)

        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved[0]["id"], "1")
        self.assertEqual(saved[0]["status"], "open")
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], "INTEGER-QUESTION")
        self.assertNotIn("answer_summary", saved[0])
        self.assertEqual(saved[1]["id"], "1.0")
        self.assertEqual(saved[1]["status"], "answered")
        self.assertEqual(saved[1]["project"], "OTHER")
        self.assertEqual(saved[1]["question"], "FLOAT-QUESTION")
        self.assertEqual(saved[1]["answer_summary"], "yes")
        self.assertEqual(saved[2]["status"], "open")

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "1.0")
        self.assertNotEqual(row["id"], "1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "OTHER")
        self.assertEqual(row["question"], "FLOAT-QUESTION")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])

        again = b'{"id":1.0,"answer":"no"}'
        status, payload, hdrs = self.post_raw(again, str(len(again)))
        self.assertEqual(status, 409, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "already answered")
        self.assertEqual(json.loads(payload)["answer_summary"], "yes")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            still = json.load(fh)
        self.assertEqual(still[0]["status"], "open")

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER 1.0 = yes", log)
        self.assertNotIn("ANSWER 1 =", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("FLOAT-QUESTION", log)
        self.assertNotIn("INTEGER-QUESTION", log)

    def test_underscore_content_length_keeps_the_body_cap(self):
        body = b'{"id":"q2","answer":"yes"}'
        self.assertGreaterEqual(len(body), 10)
        length = str(len(body))
        underscored = length[0] + "_" + length[1:]
        self.assertIn("_", underscored)
        self.assertEqual(int(underscored), len(body))

        status, payload, hdrs = self.post_raw(body, underscored)
        self.assertEqual(status, 200, payload)
        self.assertNotIn("connection", hdrs)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertEqual(saved[2]["id"], "q2")
        self.assertEqual(saved[2]["status"], "answered")
        self.assertEqual(saved[2]["answer_summary"], "yes")
        self.assertEqual(saved[2]["project"], "OTHER")
        self.assertEqual(saved[2]["question"], "SECOND-QUESTION")
        self.assertEqual(saved[0]["status"], "open")
        self.assertEqual(saved[1]["status"], "open")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q2")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "OTHER")
        self.assertEqual(row["question"], "SECOND-QUESTION")
        self.assertNotIn("FORGED", lines[0])
        self.assertNotIn(TOKEN, lines[0])

        huge = b'{"id":"q2","answer":"NOTE-SECRET"}'
        self.assertEqual(int("6_5537"), 65537)
        self.assertGreater(65537, 64 * 1024)
        status, payload, hdrs = self.post_raw(huge, "6_5537")
        self.assertEqual(status, 413, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        err = json.loads(payload)
        self.assertIn("too large", err["error"])
        self.assertIn("65536", err["error"])
        self.assertNotIn("NOTE-SECRET", payload.decode())
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            still = json.load(fh)
        self.assertEqual(still[2]["answer_summary"], "yes")
        self.assertEqual(still[0]["status"], "open")
        self.assertEqual(still[1]["status"], "open")

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q2 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)


if __name__ == "__main__":
    unittest.main()
