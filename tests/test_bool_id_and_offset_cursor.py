"""JSON true answers the string id "True", and a Zulu timestamp sorts after +00:00.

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

import answers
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


class BoolIdTests(unittest.TestCase):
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
                    "id": "True",
                    "project": "LOAN",
                    "question": "SENTINEL-TRUE",
                    "status": "open",
                },
                {
                    "id": "true",
                    "project": "OTHER",
                    "question": "LOWER-TRUE",
                    "status": "open",
                },
                {
                    "id": True,
                    "project": "BOOL",
                    "question": "BOOL-QUESTION",
                    "status": "open",
                },
            ], fh)

    def post(self, qid):
        body = json.dumps({
            "id": qid,
            "answer": "yes",
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(body)),
        }
        return http_request(self.host, self.port, "POST", path, body, headers)

    def queue(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def test_json_true_answers_only_the_python_spelling(self):
        # str(True) is "True". That must not answer "true" or a boolean id,
        # and the ledger keeps the queue's project and question.
        status, payload, hdrs = self.post(True)
        self.assertEqual(status, 200)
        self.assertNotIn("connection", hdrs)
        self.assertEqual(json.loads(payload)["ok"], True)

        saved = self.queue()
        self.assertEqual(saved[0]["id"], "True")
        self.assertEqual(saved[0]["status"], "answered")
        self.assertEqual(saved[0]["answer_summary"], "yes")
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], "SENTINEL-TRUE")
        self.assertEqual(saved[1]["id"], "true")
        self.assertEqual(saved[1]["status"], "open")
        self.assertNotIn("answer_summary", saved[1])
        self.assertIs(saved[2]["id"], True)
        self.assertEqual(saved[2]["status"], "open")
        self.assertEqual(saved[2]["question"], "BOOL-QUESTION")
        self.assertNotIn("answer_summary", saved[2])

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "True")
        self.assertNotEqual(row["id"], "true")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-TRUE")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])
        self.assertNotIn("BOOL-QUESTION", lines[0])
        self.assertNotIn("LOWER-TRUE", lines[0])

        status, payload, hdrs = self.post(True)
        self.assertEqual(status, 409)
        self.assertEqual(hdrs.get("connection"), "close")
        body = json.loads(payload)
        self.assertEqual(body["error"], "already answered")
        self.assertEqual(body["answer_summary"], "yes")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)

        status, _payload, hdrs = self.post("true")
        self.assertEqual(status, 200, hdrs)
        saved = self.queue()
        self.assertEqual(saved[1]["status"], "answered")
        self.assertEqual(saved[1]["project"], "OTHER")
        self.assertEqual(saved[1]["question"], "LOWER-TRUE")
        self.assertEqual(saved[1]["answer_summary"], "yes")
        self.assertIs(saved[2]["id"], True)
        self.assertEqual(saved[2]["status"], "open")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["id"], "true")
        self.assertEqual(json.loads(lines[1])["project"], "OTHER")
        self.assertNotIn("FORGED-PROJECT", lines[1])

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER True = yes", log)
        self.assertIn("ANSWER true = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("SENTINEL-TRUE", log)
        self.assertNotIn("BOOL-QUESTION", log)
        self.assertNotIn("LOWER-TRUE", log)


class OffsetCursorTests(unittest.TestCase):
    def test_zulu_sorts_after_the_same_offset_instant(self):
        # The cursor is a string compare. "Z" sorts after "+", so a Zulu row
        # is newer than the same clock time written with +00:00, and --since
        # does not create a cursor.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(setattr, answers, "ANSWERS_FILE", answers.ANSWERS_FILE)
        self.addCleanup(setattr, answers, "CURSOR_FILE", answers.CURSOR_FILE)
        answers.ANSWERS_FILE = os.path.join(tmp.name, "answers.jsonl")
        answers.CURSOR_FILE = os.path.join(tmp.name, ".answers_cursor")
        rows = [
            {"ts": "2026-01-02T00:00:00+00:00", "id": "q-offset", "answer": "OFFSET-SAME"},
            {"ts": "2026-01-02T00:00:00Z", "id": "q-zulu", "answer": "ZULU-SAME"},
            {"ts": "2026-01-03T00:00:00+00:00", "id": "q-next", "answer": "NEXT-DAY"},
        ]
        with open(answers.ANSWERS_FILE, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

        def run(since):
            stdout, stderr = io.StringIO(), io.StringIO()
            old = sys.argv
            sys.argv = ["answers.py", "--since", since]
            try:
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    answers.main()
            finally:
                sys.argv = old
            return stdout.getvalue(), stderr.getvalue()

        out, err = run("2026-01-02T00:00:00+00:00")
        self.assertEqual(err, "")
        got = [json.loads(ln)["answer"] for ln in out.splitlines() if ln]
        self.assertEqual(got, ["ZULU-SAME", "NEXT-DAY"])
        self.assertNotIn("OFFSET-SAME", out)
        self.assertFalse(os.path.exists(answers.CURSOR_FILE))

        out, err = run("2026-01-02T00:00:00Z")
        self.assertEqual(err, "")
        got = [json.loads(ln)["answer"] for ln in out.splitlines() if ln]
        self.assertEqual(got, ["NEXT-DAY"])
        self.assertNotIn("ZULU-SAME", out)
        self.assertNotIn("OFFSET-SAME", out)
        self.assertFalse(os.path.exists(answers.CURSOR_FILE))


if __name__ == "__main__":
    unittest.main()
