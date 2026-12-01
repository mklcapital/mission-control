"""JSON nulls are empty fields, and a BOM is not an answer.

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


class NullFieldsAndBomTests(unittest.TestCase):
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
            json.dump([
                {
                    "id": "q1",
                    "project": "LOAN",
                    "question": self.question,
                    "status": "open",
                    "options": ["yes", "no"],
                },
                {
                    "id": "q2",
                    "project": "LOAN",
                    "question": "SECOND-QUESTION",
                    "status": "open",
                },
            ], fh)

    def request(self, method, path, body=None, headers=None):
        return http_request(self.host, self.port, method, path, body, headers)

    def post(self, body):
        path = "/api/answer?key=%s" % quote(TOKEN)
        headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        return self.request("POST", path, body, headers)

    def queue(self):
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def test_null_fields_stay_empty_and_a_bom_does_not_answer(self):
        # A UTF-8 BOM is not JSON. It must not mark the question answered.
        bom = b"\xef\xbb\xbf" + json.dumps({
            "id": "q1",
            "answer": "yes",
            "project": "FORGED-PROJECT",
        }).encode()
        status, payload, headers = self.post(bom)
        self.assertEqual(status, 400)
        self.assertEqual(headers.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "bad json")
        self.assertNotIn(b"FORGED-PROJECT", payload)
        self.assertNotIn(self.question.encode(), payload)
        self.assertNotIn(TOKEN.encode(), payload)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        self.assertEqual(self.queue()[0]["status"], "open")
        self.assertEqual(self.queue()[1]["status"], "open")

        # JSON null is not the string "None" and is not an answer.
        nulls = json.dumps({"id": None, "answer": None}).encode()
        status, payload, headers = self.post(nulls)
        self.assertEqual(status, 400)
        self.assertEqual(headers.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "id and answer required")
        self.assertNotIn(b"None", payload)
        self.assertNotIn(self.question.encode(), payload)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        self.assertEqual(self.queue()[0]["status"], "open")

        # Optional nulls are stored as empty strings. They must not decorate
        # the summary or become the word None. Forged identity is ignored.
        body = json.dumps({
            "id": "q1",
            "answer": "yes",
            "other_text": None,
            "note": None,
            "project": "FORGED-PROJECT",
            "question": "FORGED-QUESTION",
        }).encode()
        status, payload, headers = self.post(body)
        self.assertEqual(status, 200)
        self.assertNotIn("connection", headers)
        self.assertEqual(json.loads(payload)["ok"], True)
        self.assertNotIn(b"None", payload)
        self.assertNotIn(b"FORGED-PROJECT", payload)
        self.assertNotIn(b"\xe2\x80\x94", payload)

        answered = self.queue()
        self.assertEqual(answered[0]["status"], "answered")
        self.assertEqual(answered[0]["answer_summary"], "yes")
        self.assertNotIn("None", answered[0]["answer_summary"])
        self.assertNotIn("\u2014", answered[0]["answer_summary"])
        self.assertEqual(answered[0]["project"], "LOAN")
        self.assertEqual(answered[0]["question"], self.question)
        self.assertEqual(answered[1]["status"], "open")
        self.assertNotIn("answer_summary", answered[1])

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["other_text"], "")
        self.assertEqual(row["note"], "")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], self.question)
        self.assertNotIn("None", lines[0])
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])

        # A later BOM still does not append, and a second real answer is a 409.
        status, payload, headers = self.post(bom)
        self.assertEqual(status, 400)
        self.assertEqual(headers.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "bad json")
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)

        status, payload, headers = self.post(body)
        self.assertEqual(status, 409)
        self.assertEqual(headers.get("connection"), "close")
        conflict = json.loads(payload)
        self.assertEqual(conflict["error"], "already answered")
        self.assertEqual(conflict["answer_summary"], "yes")
        self.assertNotIn("None", conflict["answer_summary"])
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)
        self.assertEqual(self.queue()[1]["status"], "open")

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn("None", log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn(self.question, log)


if __name__ == "__main__":
    unittest.main()
