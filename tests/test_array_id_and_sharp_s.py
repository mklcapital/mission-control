"""A list id does not answer a question, and ß in a project expands on uppercasing.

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


class ArrayIdTests(unittest.TestCase):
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

    def test_a_list_id_does_not_answer_the_string_id(self):
        # str(["q1"]) is "['q1']", which must not match the stored id "q1".
        body = json.dumps({
            "id": ["q1"],
            "answer": "yes",
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        status, payload, resp_headers = self.request("POST", path, body, headers)
        self.assertEqual(status, 404)
        self.assertEqual(resp_headers.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "unknown question id")
        self.assertNotIn(b"FORGED-PROJECT", payload)
        self.assertNotIn(TOKEN.encode(), payload)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            queue = json.load(fh)
        self.assertEqual(queue[0]["status"], "open")
        self.assertNotIn("answer_summary", queue[0])
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("ANSWER ", log)
        self.assertNotIn("FORGED-PROJECT", log)

        good = json.dumps({"id": "q1", "answer": "yes"}).encode()
        status, payload, resp_headers = self.request(
            "POST", path, good, {"Content-Type": "application/json", "Content-Length": str(len(good))})
        self.assertEqual(status, 200)
        self.assertNotIn("connection", resp_headers)
        self.assertEqual(json.loads(payload)["ok"], True)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            queue = json.load(fh)
        self.assertEqual(queue[0]["status"], "answered")
        self.assertEqual(queue[0]["answer_summary"], "yes")
        self.assertEqual(queue[0]["project"], "LOAN")
        self.assertEqual(queue[0]["question"], self.question)
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertNotIn("FORGED", lines[0])
        self.assertNotIn(TOKEN, lines[0])


class SharpSProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for name in ("QUESTIONS_FILE", "LOCK_FILE"):
            self.addCleanup(setattr, ask, name, getattr(ask, name))
        ask.QUESTIONS_FILE = os.path.join(self.tmp.name, "questions.json")
        ask.LOCK_FILE = os.path.join(self.tmp.name, ".queue.lock")

    def test_sharp_s_project_expands_and_the_question_stays(self):
        # str.upper() turns ß into SS. The question text is stored verbatim,
        # and the id slug drops the character instead of inserting "ss".
        question = "Straße ready?"
        stdout = io.StringIO()
        stderr = io.StringIO()
        old = sys.argv
        sys.argv = ["ask.py", "--project", "straße ops", "--type", "yesno", "--q", question]
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                ask.main()
        finally:
            sys.argv = old
        self.assertEqual(stderr.getvalue(), "")
        qid = stdout.getvalue().strip()
        self.assertTrue(qid.endswith("-strae-ready"), qid)
        self.assertNotIn("ß", qid)
        self.assertNotIn("ss", qid)
        self.assertNotIn("SS", qid)
        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            stored = json.load(fh)
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["id"], qid)
        self.assertEqual(stored[0]["project"], "STRASSE OPS")
        self.assertNotEqual(stored[0]["project"], "straße ops")
        self.assertNotEqual(stored[0]["project"], "STRAßE OPS")
        self.assertEqual(stored[0]["question"], question)
        self.assertIn("ß", stored[0]["question"])
        self.assertEqual(stored[0]["type"], "yesno")
        self.assertEqual(stored[0]["options"], [])
        self.assertEqual(stored[0]["status"], "open")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
