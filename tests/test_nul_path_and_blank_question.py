"""A NUL in the path is not a route, and a blank question still gets an id.

Stdlib only. The server binds localhost and every data file is in a temp dir.
"""

import contextlib
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import quote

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
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        payload = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, payload, hdrs
    finally:
        conn.close()


class NulPathTests(unittest.TestCase):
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

    def queue(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def test_encoded_nul_is_not_the_questions_or_answer_route(self):
        # urlparse does not treat %00 as the end of the path. A prefix
        # match would return the queue or record an answer.
        status, payload, hdrs = self.request("GET", "/api/questions%00")
        self.assertEqual(status, 403)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertEqual(self.queue()[0]["status"], "open")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))

        authed = "/api/questions%00?key=" + quote(TOKEN)
        status, payload, hdrs = self.request("GET", authed)
        self.assertEqual(status, 404)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "not found")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertNotIn(b'"ok"', payload)

        glued = "/api/questions%00extra?key=" + quote(TOKEN)
        status, payload, hdrs = self.request("GET", glued)
        self.assertEqual(status, 404)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)

        nul_key = "/api/questions?key=" + quote(TOKEN) + "%00"
        status, payload, hdrs = self.request("GET", nul_key)
        self.assertEqual(status, 403)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertNotIn(b"SENTINEL-QUESTION-TEXT", payload)
        self.assertEqual(self.queue()[0]["status"], "open")

        forged = json.dumps({
            "id": "q1",
            "answer": "yes",
            "note": "NOTE-SECRET",
            "project": "FORGED-PROJECT",
        }).encode()
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(forged)),
        }
        bad_post = "/api/answer%00?key=" + quote(TOKEN)
        status, payload, hdrs = self.request("POST", bad_post, forged, headers)
        self.assertEqual(status, 404)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "not found")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        self.assertEqual(self.queue()[0]["status"], "open")
        self.assertNotIn(b"NOTE-SECRET", payload)
        self.assertNotIn(b"FORGED-PROJECT", payload)

        yes = json.dumps({"id": "q1", "answer": "yes"}).encode()
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(yes)),
        }
        good = "/api/answer?key=" + quote(TOKEN)
        status, payload, hdrs = self.request("POST", good, yes, headers)
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        self.assertEqual(self.queue()[0]["status"], "answered")
        self.assertEqual(self.queue()[0]["answer_summary"], "yes")
        self.assertEqual(self.queue()[0]["project"], "LOAN")
        self.assertEqual(self.queue()[0]["question"], self.question)
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], self.question)
        self.assertNotIn("NOTE-SECRET", lines[0])
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn(TOKEN, lines[0])

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn(self.question, log)
        self.assertIn("ANSWER q1 = yes", log)


class BlankQuestionTests(unittest.TestCase):
    def test_whitespace_question_keeps_text_and_slug_q(self):
        # A question of only spaces must not become an empty id suffix,
        # and the stored text must stay the spaces the caller sent.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, ask, "QUESTIONS_FILE", ask.QUESTIONS_FILE)
        self.addCleanup(setattr, ask, "LOCK_FILE", ask.LOCK_FILE)
        ask.QUESTIONS_FILE = os.path.join(tmp.name, "questions.json")
        ask.LOCK_FILE = os.path.join(tmp.name, ".queue.lock")
        old = sys.argv
        sys.argv = ["ask.py", "--project", "LOAN", "--type", "yesno", "--q", "   "]
        stdout = io.StringIO()
        try:
            with contextlib.redirect_stdout(stdout):
                ask.main()
        finally:
            sys.argv = old
        qid = stdout.getvalue().strip()
        self.assertTrue(qid.endswith("-q"), qid)
        self.assertNotIn(" ", qid)
        self.assertNotIn("%", qid)
        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], qid)
        self.assertEqual(rows[0]["question"], "   ")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))
