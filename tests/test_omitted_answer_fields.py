"""An answer POST must name both the question and the answer.

A missing `id` or `answer` key is the same refusal as a blank value: the
queue stays open and nothing is appended. A later complete POST still
records the stored project and question, not a forged payload.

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


class OmittedAnswerFieldTests(unittest.TestCase):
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

    def _post(self, payload):
        return http_request(
            self.host, self.port, "POST",
            "/api/answer?key=%s" % TOKEN,
            body=json.dumps(payload),
            headers={"Content-Type": "application/json"},
        )

    def test_omitted_id_or_answer_does_not_record(self):
        for payload in (
            {"id": "q1", "note": "NOTE-SECRET"},
            {"answer": "yes", "note": "NOTE-SECRET", "project": "FORGED-PROJECT"},
        ):
            status, body, hdrs = self._post(payload)
            self.assertEqual(status, 400, payload)
            self.assertEqual(
                json.loads(body.decode("utf-8")),
                {"error": "id and answer required"},
            )
            self.assertEqual(hdrs.get("connection"), "close")
            self.assertFalse(os.path.exists(server.ANSWERS_FILE))
            queue = self._queue()
            self.assertEqual(queue[0]["status"], "open")
            self.assertEqual(queue[1]["status"], "open")
            self.assertNotIn("NOTE-SECRET", body.decode("utf-8"))
            self.assertNotIn("FORGED-PROJECT", body.decode("utf-8"))

        status, body, hdrs = self._post({
            "id": "q1",
            "answer": "yes",
            "note": "NOTE-SECRET",
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        })
        self.assertEqual(status, 200)
        self.assertNotEqual(hdrs.get("connection"), "close")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], "q1")
        self.assertEqual(rows[0]["answer"], "yes")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[0]["note"], "NOTE-SECRET")
        self.assertNotIn("FORGED-PROJECT", json.dumps(rows[0]))
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "answered")
        self.assertEqual(queue[0]["answer_summary"], "yes [note: NOTE-SECRET]")
        self.assertEqual(queue[1]["status"], "open")
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertNotIn("FORGED-PROJECT", log)
