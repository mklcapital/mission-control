"""An em dash inside other_text stays one ledger field.

The summary joins answer and other_text with the same character. Splitting
that summary back into fields would store the wrong answer. Stdlib only.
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
EM = "\u2014"
OTHER = "left " + EM + " right"
NOTE = "NOTE-SECRET"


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


class SummarySeparatorTests(unittest.TestCase):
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
                    "id": "q1",
                    "project": "LOAN",
                    "question": "SENTINEL-QUESTION-TEXT",
                    "status": "open",
                    "options": ["North", "South"],
                },
                {
                    "id": "q2",
                    "project": "OTHER",
                    "question": "SECOND-QUESTION",
                    "status": "open",
                    "options": ["keep-me"],
                },
            ], fh)

    def post(self, qid="q1", answer="yes", other_text=OTHER, note=NOTE):
        body = json.dumps({
            "id": qid,
            "answer": answer,
            "other_text": other_text,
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

    def test_em_dash_inside_other_text_is_not_split(self):
        status, payload, hdrs = self.post()
        self.assertEqual(status, 200, payload)
        self.assertNotIn("connection", hdrs)
        self.assertEqual(json.loads(payload)["ok"], True)
        self.assertNotIn(TOKEN, payload.decode())

        summary = "yes " + EM + " " + OTHER
        with_note = summary + " [note: " + NOTE + "]"

        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            raw = fh.read()
            saved = json.loads(raw)
        self.assertNotIn("\\u2014", raw)
        self.assertIn(EM, raw)
        self.assertEqual(saved[0]["status"], "answered")
        self.assertEqual(saved[0]["answer_summary"], with_note)
        self.assertEqual(saved[0]["project"], "LOAN")
        self.assertEqual(saved[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(saved[0]["options"], ["North", "South"])
        self.assertEqual(saved[1]["id"], "q2")
        self.assertEqual(saved[1]["status"], "open")
        self.assertEqual(saved[1]["project"], "OTHER")
        self.assertEqual(saved[1]["question"], "SECOND-QUESTION")
        self.assertEqual(saved[1]["options"], ["keep-me"])
        self.assertNotIn("answer_summary", saved[1])
        self.assertNotIn("FORGED-PROJECT", raw)

        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln]
        self.assertEqual(len(lines), 1)
        self.assertNotIn("\\u2014", lines[0])
        row = json.loads(lines[0])
        self.assertEqual(set(row), {
            "ts", "id", "project", "question", "answer", "other_text", "note",
        })
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["other_text"], OTHER)
        self.assertNotEqual(row["answer"], summary)
        self.assertEqual(row["note"], NOTE)
        self.assertEqual(row["project"], "LOAN")
        self.assertEqual(row["question"], "SENTINEL-QUESTION-TEXT")
        self.assertNotIn("FORGED-PROJECT", lines[0])
        self.assertNotIn("FORGED-QUESTION", lines[0])
        self.assertNotIn(TOKEN, lines[0])
        self.assertNotIn(".", row["ts"])

        status, payload, hdrs = self.post(answer="no", other_text="changed", note="nope")
        self.assertEqual(status, 409, payload)
        self.assertEqual(hdrs.get("connection"), "close")
        body = json.loads(payload)
        self.assertEqual(body["error"], "already answered")
        self.assertEqual(body["answer_summary"], with_note)
        with open(server.ANSWERS_FILE, encoding="utf-8") as fh:
            self.assertEqual(len([ln for ln in fh.read().splitlines() if ln]), 1)
        with open(server.QUESTIONS_FILE, encoding="utf-8") as fh:
            again = json.load(fh)
        self.assertEqual(again[1]["status"], "open")
        self.assertEqual(again[0]["answer_summary"], with_note)

        with open(server.LOG_FILE, encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("key=REDACTED", log)
        self.assertIn("ANSWER q1 = " + summary, log)
        self.assertNotIn("[note:", log)
        self.assertNotIn(NOTE, log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("FORGED-PROJECT", log)
        self.assertNotIn("SENTINEL-QUESTION-TEXT", log)
        self.assertNotIn("ANSWER q2", log)


if __name__ == "__main__":
    unittest.main()
