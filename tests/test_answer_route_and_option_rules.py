"""Answer writes stay on POST /api/answer, and choice questions need options.

GET must not record an answer. A chunked POST with no Content-Length must not
answer either: the handler only reads a declared length. ask.py must refuse
choice and multi questions that have no options, so the queue never stores a
card the page cannot render.

Stdlib only. The server binds localhost and writes only inside a temp dir.
"""

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

import server


TOKEN = "unit-test-key"
ASK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ask.py")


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


def raw_request(host, port, request_bytes):
    sock = socket.create_connection((host, port), timeout=5)
    try:
        sock.sendall(request_bytes)
        chunks = []
        while True:
            piece = sock.recv(4096)
            if not piece:
                break
            chunks.append(piece)
        return b"".join(chunks)
    finally:
        sock.close()


class AnswerRouteTests(unittest.TestCase):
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

    def test_get_answer_route_does_not_record_an_answer(self):
        status, body, hdrs = http_request(
            self.host, self.port, "GET",
            "/api/answer?key=%s&id=q1&answer=yes&note=NOTE-SECRET" % TOKEN,
        )
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body.decode("utf-8")), {"error": "not found"})
        self.assertEqual(hdrs.get("connection"), "close")
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "open")
        self.assertEqual(queue[1]["status"], "open")
        self.assertNotIn("NOTE-SECRET", body.decode("utf-8"))
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("ANSWER q1", log)

        payload = json.dumps({"id": "q1", "answer": "yes", "note": "NOTE-SECRET"})
        status, body, hdrs = http_request(
            self.host, self.port, "POST",
            "/api/answer?key=%s" % TOKEN,
            body=payload,
            headers={"Content-Type": "application/json"},
        )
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
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "answered")
        self.assertEqual(queue[0]["answer_summary"], "yes [note: NOTE-SECRET]")
        self.assertEqual(queue[1]["status"], "open")

    def test_chunked_post_without_content_length_does_not_answer(self):
        body = json.dumps({"id": "q1", "answer": "yes", "note": "NOTE-SECRET"})
        chunk = "%x\r\n%s\r\n0\r\n\r\n" % (len(body.encode("utf-8")), body)
        request = (
            "POST /api/answer?key=%s HTTP/1.1\r\n"
            "Host: %s\r\n"
            "Transfer-Encoding: chunked\r\n"
            "Content-Type: application/json\r\n"
            "Connection: close\r\n"
            "\r\n"
            "%s"
        ) % (TOKEN, self.host, chunk)
        raw = raw_request(self.host, self.port, request.encode("utf-8"))
        text = raw.decode("utf-8", "replace")
        self.assertIn("400", text.split("\r\n", 1)[0])
        self.assertIn("bad content-length", text)
        self.assertIn("Connection: close", text)
        self.assertFalse(os.path.exists(server.ANSWERS_FILE))
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "open")
        self.assertEqual(queue[1]["status"], "open")
        self.assertNotIn("NOTE-SECRET", text)
        log = self._log()
        self.assertIn("key=REDACTED", log)
        self.assertNotIn(TOKEN, log)
        self.assertNotIn("ANSWER q1", log)

        payload = json.dumps({"id": "q1", "answer": "yes"})
        status, _body, _hdrs = http_request(
            self.host, self.port, "POST",
            "/api/answer?key=%s" % TOKEN,
            body=payload,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        queue = self._queue()
        self.assertEqual(queue[0]["status"], "answered")
        self.assertEqual(queue[1]["status"], "open")


class AskOptionRuleTests(unittest.TestCase):
    def test_choice_and_multi_without_options_write_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "ask.py")
            with open(ASK, encoding="utf-8") as src, open(script, "w", encoding="utf-8") as dst:
                dst.write(src.read())
            for qtype in ("choice", "multi", "dropdown"):
                proc = subprocess.run(
                    [
                        sys.executable, script,
                        "--project", "LOAN",
                        "--type", qtype,
                        "--q", "Pick one",
                        "--note", "NOTE-SECRET",
                    ],
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("--opt is required", proc.stderr)
                self.assertFalse(os.path.exists(os.path.join(tmp, "questions.json")))
                self.assertFalse(os.path.exists(os.path.join(tmp, "questions.json.tmp")))
                self.assertNotIn("NOTE-SECRET", proc.stdout)
