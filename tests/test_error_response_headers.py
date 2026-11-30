"""Error responses that carry an answer stay uncacheable and unframeable.

Stdlib only. The server binds localhost and every data file is in a temp dir.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import http.client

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


class ErrorResponseHeaderTests(unittest.TestCase):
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
        for name in ("QUESTIONS_FILE", "ANSWERS_FILE", "LOG_FILE", "LOCK_FILE", "INDEX_FILE", "TOKEN"):
            self.addCleanup(setattr, server, name, getattr(server, name))
        server.QUESTIONS_FILE = os.path.join(self.dir, "questions.json")
        server.ANSWERS_FILE = os.path.join(self.dir, "answers.jsonl")
        server.LOG_FILE = os.path.join(self.dir, "server.log")
        server.LOCK_FILE = os.path.join(self.dir, ".queue.lock")
        server.INDEX_FILE = os.path.join(self.dir, "index.html")
        server.TOKEN = TOKEN
        self.question = "SENTINEL-QUESTION-TEXT"
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump([{
                "id": "q1",
                "project": "LOAN",
                "question": self.question,
                "status": "open",
                "options": ["yes", "no"],
            }], fh)

    def request(self, method, path, body=None, headers=None):
        return http_request(self.host, self.port, method, path, body, headers)

    def assert_private_json(self, headers, *, closed):
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("referrer-policy"), "no-referrer")
        self.assertNotIn("content-security-policy", headers)
        self.assertTrue(headers.get("content-type", "").startswith("application/json"))
        if closed:
            self.assertEqual(headers.get("connection"), "close")
        else:
            self.assertNotIn("connection", headers)

    def test_denied_and_conflict_responses_are_not_cached(self):
        # A 403 and a 409 both leave the process. The 409 body repeats the
        # stored answer, so it has to carry the same no-store / nosniff / DENY
        # headers as the page, and it must not grow a CSP.
        status, payload, headers = self.request("GET", "/api/questions?key=wrong-secret")
        self.assertEqual(status, 403)
        self.assert_private_json(headers, closed=True)
        self.assertEqual(json.loads(payload)["error"], "bad or missing key")
        self.assertNotIn(self.question.encode(), payload)
        self.assertNotIn(b"SENTINEL", payload)
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertNotIn(b"yes", payload)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)[0]["status"], "open")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))

        body = json.dumps({"id": "q1", "answer": "yes", "project": "FORGED-PROJECT"}).encode()
        path = "/api/answer?key=%s" % quote(TOKEN)
        req_headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        status, payload, headers = self.request("POST", path, body, req_headers)
        self.assertEqual(status, 200)
        self.assert_private_json(headers, closed=False)
        self.assertEqual(json.loads(payload)["ok"], True)
        self.assertNotIn(b"FORGED-PROJECT", payload)
        self.assertNotIn(TOKEN.encode(), payload)

        status, payload, headers = self.request("POST", path, body, req_headers)
        self.assertEqual(status, 409)
        self.assert_private_json(headers, closed=True)
        conflict = json.loads(payload)
        self.assertEqual(conflict["error"], "already answered")
        self.assertEqual(conflict["answer_summary"], "yes")
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertNotIn(b"FORGED-PROJECT", payload)
        self.assertNotIn(self.question.encode(), payload)
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], self.question)
        self.assertNotIn(TOKEN, lines[0])
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn("FORGED-PROJECT", log)


if __name__ == "__main__":
    unittest.main()
