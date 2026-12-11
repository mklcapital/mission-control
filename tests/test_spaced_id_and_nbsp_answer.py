"""A padded stored id is a different question, and NBSP is not an answer.

Stdlib only. The server binds localhost and every data file is in a temp dir.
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
NBSP = "\u00a0"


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


class QueueTests(unittest.TestCase):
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

    def write_queue(self, questions):
        with open(server.QUESTIONS_FILE, "w", encoding="utf-8") as fh:
            json.dump(questions, fh)

    def post(self, qid, answer="yes", note=""):
        body = json.dumps({
            "id": qid,
            "answer": answer,
            "note": note,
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

    def ledger_lines(self):
        if not os.path.exists(server.ANSWERS_FILE):
            return []
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            return [ln for ln in fh.read().splitlines() if ln]

    def test_padded_stored_id_is_not_the_stripped_question(self):
        # The payload is stripped. A stored id that still has spaces is a
        # different question and must stay open. Stripping the stored id too
        # would mark it answered.
        self.write_queue([{
            "id": " q1 ",
            "project": "OTHER",
            "question": "SPACED-QUESTION",
            "status": "open",
        }])

        for qid in ("q1", " q1 "):
            status, payload, hdrs = self.post(qid)
            self.assertEqual(status, 404, payload)
            self.assertEqual(hdrs.get("connection"), "close")
            self.assertEqual(json.loads(payload)["error"], "unknown question id")
            self.assertNotIn("SPACED-QUESTION", payload.decode())
            self.assertNotIn(TOKEN, payload.decode())

        saved = self.queue()
        self.assertEqual(saved[0]["id"], " q1 ")
        self.assertEqual(saved[0]["status"], "open")
        self.assertEqual(saved[0]["question"], "SPACED-QUESTION")
        self.assertNotIn("answer_summary", saved[0])
        self.assertEqual(self.ledger_lines(), [])

        self.write_queue([
            {
                "id": "q1",
                "project": "LOAN",
                "question": "SENTINEL-QUESTION-TEXT",
                "status": "open",
            },
            {
                "id": " q1 ",
                "project": "OTHER",
                "question": "SPACED-QUESTION",
                "status": "open",
            },
        ])
        status, payload, hdrs = self.post(" q1 ")
        self.assertEqual(status, 200, payload)
        self.assertNotIn("connection", hdrs)
        self.assertEqual(json.loads(payload)["ok"], True)

        saved = self.queue()
        self.assertEqual(saved[0]["id"], "q1")
        self.assertEqual(saved[0]["status"], "answered")
        self.assertEqual(saved[0]["answer_summary"], "yes")
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(saved[1]["id"], " q1 ")
        self.assertEqual(saved[1]["status"], "open")
        self.assertEqual(saved[1]["project"], "OTHER")
        self.assertEqual(saved[1]["question"], "SPACED-QUESTION")
        self.assertNotIn("answer_summary", saved[1])

        lines = self.ledger_lines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertNotEqual(row["id"], " q1 ")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn("SPACED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])

        status, payload, hdrs = self.post(" q1 ")
        self.assertEqual(status, 409, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        body = json.loads(payload)
        self.assertEqual(body["error"], "already answered")
        self.assertEqual(body["answer_summary"], "yes")
        self.assertEqual(len(self.ledger_lines()), 1)
        self.assertEqual(self.queue()[1]["status"], "open")

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn("ANSWER  q1 ", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("SPACED-QUESTION", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)

    def test_nbsp_answer_is_rejected_and_a_later_yes_is_stored(self):
        # str.strip() treats NBSP as blank. Recording it would close the
        # question with an answer the page shows as empty.
        self.write_queue([{
            "id": "q1",
            "project": "LOAN",
            "question": "SENTINEL-QUESTION-TEXT",
            "status": "open",
        }])

        status, payload, hdrs = self.post("q1", answer=NBSP, note="NOTE-SECRET")
        self.assertEqual(status, 400, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "id and answer required")
        self.assertNotIn("NOTE-SECRET", payload.decode())
        self.assertNotIn(TOKEN, payload.decode())
        self.assertEqual(self.queue()[0]["status"], "open")
        self.assertNotIn("answer_summary", self.queue()[0])
        self.assertEqual(self.ledger_lines(), [])

        status, payload, hdrs = self.post(NBSP, answer="yes", note="NOTE-SECRET")
        self.assertEqual(status, 400, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "id and answer required")
        self.assertEqual(self.queue()[0]["status"], "open")
        self.assertEqual(self.ledger_lines(), [])

        status, payload, hdrs = self.post("q1", answer="yes")
        self.assertEqual(status, 200, payload)
        self.assertNotIn("connection", hdrs)
        saved = self.queue()
        self.assertEqual(saved[0]["status"], "answered")
        self.assertEqual(saved[0]["answer_summary"], "yes")
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotIn(NBSP, saved[0]["answer_summary"])

        lines = self.ledger_lines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["note"], "")
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotIn("NOTE-SECRET", lines[0])
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn(NBSP, lines[0])
        self.assertNotIn(TOKEN, lines[0])

        status, payload, hdrs = self.post("q1", answer="yes")
        self.assertEqual(status, 409, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertEqual(json.loads(payload)["error"], "already answered")
        self.assertEqual(json.loads(payload)["answer_summary"], "yes")
        self.assertEqual(len(self.ledger_lines()), 1)

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = yes", log)
        self.assertNotIn("NOTE-SECRET", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)
        self.assertNotIn(NBSP, log)


if __name__ == "__main__":
    unittest.main()
