"""The access token is accepted only as the `key` query parameter.

A Cookie header is what a browser sends automatically. It must not unlock
the queue or record an answer.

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
QUESTION = "QUESTION_MARKER_DO_NOT_LEAK"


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


class CookieAuthTests(unittest.TestCase):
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
            json.dump([{
                "id": "q1",
                "question": QUESTION,
                "project": "LOAN",
                "status": "open",
            }], fh)

    def request(self, method, path, body=None, headers=None):
        return http_request(self.host, self.port, method, path, body=body, headers=headers)

    def questions(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def log_text(self):
        if not os.path.exists(server.LOG_FILE):
            return ""
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            return fh.read()

    def test_cookie_token_does_not_authorize_read_or_answer(self):
        cookie = {"Cookie": "key=" + TOKEN}
        status, body, hdrs = self.request("GET", "/api/questions", headers=cookie)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["error"], "bad or missing key")
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(QUESTION.encode(), body)
        self.assertNotIn(TOKEN.encode(), body)

        payload = json.dumps({"id": "q1", "answer": "yes", "note": "NOTE-SECRET"}).encode()
        status, body, hdrs = self.request(
            "POST",
            "/api/answer",
            body=payload,
            headers={
                "Cookie": "key=" + TOKEN,
                "Content-Type": "application/json",
                "Content-Length": str(len(payload)),
            },
        )
        self.assertEqual(status, 403)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(QUESTION.encode(), body)
        self.assertNotIn(b"NOTE-SECRET", body)
        self.assertEqual(self.questions()[0]["status"], "open")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))

        status, body, _hdrs = self.request("GET", "/api/questions?key=" + TOKEN)
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)[0]["question"], QUESTION)

        log = self.log_text()
        self.assertNotIn(TOKEN, log)
        self.assertNotIn(QUESTION, log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertIn("key=REDACTED", log)


if __name__ == "__main__":
    unittest.main()
