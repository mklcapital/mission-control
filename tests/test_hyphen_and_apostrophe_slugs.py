"""Hyphens and apostrophes leave the question id and stay in the question text.

Stdlib only. The server is not started.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

import ask


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261205-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-05T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class HyphenAndApostropheSlugTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, ask, "QUESTIONS_FILE", ask.QUESTIONS_FILE)
        self.addCleanup(setattr, ask, "LOCK_FILE", ask.LOCK_FILE)
        self.addCleanup(setattr, ask, "datetime", ask.datetime)
        self.addCleanup(setattr, ask.time, "time", ask.time.time)
        ask.QUESTIONS_FILE = os.path.join(self.tmp.name, "questions.json")
        ask.LOCK_FILE = os.path.join(self.tmp.name, ".queue.lock")
        ask.datetime = FrozenDateTime
        ask.time.time = lambda: 1700000000.0

    def run_ask(self, *args):
        stdout = io.StringIO()
        old = sys.argv
        sys.argv = ["ask.py", *args]
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                ask.main()
        finally:
            sys.argv = old
        return stdout.getvalue().strip()

    def questions(self):
        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def test_apostrophe_joins_the_word_and_the_question_stays_verbatim(self):
        # Removing the apostrophe as a word break would make `don't` into
        # `don` + `t` and a different id from `dont`.
        qid = self.run_ask("--project", "LOAN", "--type", "yesno", "--q", "don't ship it now")
        self.assertEqual(qid, "20261205-100000-dont-ship-it-now")
        self.assertNotIn("don't", qid)
        self.assertNotIn("don-t", qid)
        item = self.questions()[0]
        self.assertEqual(item["question"], "don't ship it now")
        self.assertEqual(item["id"], qid)
        self.assertEqual(item["project"], "LOAN")
        self.assertEqual(item["type"], "yesno")
        self.assertEqual(item["options"], [])
        self.assertEqual(item["context"], "")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))

    def test_a_hyphenated_question_collides_with_the_joined_slug(self):
        # `pre-approved` and `preapproved` are one id. The second row must not
        # reuse it, and both question strings stay verbatim.
        first = self.run_ask(
            "--project", "LOAN", "--type", "yesno", "--q", "pre-approved now?")
        second = self.run_ask(
            "--project", "LOAN", "--type", "yesno", "--q", "preapproved now?")
        self.assertEqual(first, "20261205-100000-preapproved-now")
        self.assertNotEqual(second, first)
        self.assertTrue(second.startswith(first + "-"), second)
        self.assertNotIn("pre-approved", first)
        self.assertNotIn("pre-approved", second)
        rows = self.questions()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], first)
        self.assertEqual(rows[0]["question"], "pre-approved now?")
        self.assertEqual(rows[1]["id"], second)
        self.assertEqual(rows[1]["question"], "preapproved now?")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["status"], "open")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
