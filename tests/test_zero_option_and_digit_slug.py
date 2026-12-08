"""A zero option is kept, and a digits-only question does not slug to q.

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
        return "20261208-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-08T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class ZeroOptionAndDigitSlugTests(unittest.TestCase):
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

    def test_zero_option_is_kept_and_note_spaces_stay(self):
        # `if o.strip()` drops a blank segment and keeps "0". Stripping the
        # note the same way would eat the surrounding spaces.
        qid = self.run_ask(
            "--project", "loan",
            "--type", "choice",
            "--q", "Keep the zero?",
            "--opt", "0| |00",
            "--note", "  keep spaces  ",
        )
        self.assertEqual(qid, "20261208-100000-keep-the-zero")
        self.assertNotIn("?", qid)

        rows = self.questions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], qid)
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "choice")
        self.assertEqual(rows[0]["question"], "Keep the zero?")
        self.assertEqual(rows[0]["options"], ["0", "00"])
        self.assertNotIn("", rows[0]["options"])
        self.assertEqual(rows[0]["context"], "  keep spaces  ")
        self.assertNotEqual(rows[0]["context"], "keep spaces")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["created_ts"], "2026-12-08T10:00:00+00:00")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            raw = fh.read()
        self.assertIn("  keep spaces  ", raw)
        self.assertIn('"0"', raw)
        self.assertIn('"00"', raw)
        self.assertTrue(raw.endswith("\n"))

    def test_digits_only_question_slugs_to_the_digits(self):
        # Punctuation is removed, not turned into a word boundary. "2026?"
        # must stay the slug "2026", not the empty-slug fallback "q".
        qid = self.run_ask(
            "--project", "LOAN",
            "--type", "yesno",
            "--q", "2026?",
        )
        self.assertEqual(qid, "20261208-100000-2026")
        self.assertEqual(qid.split("-")[-1], "2026")
        self.assertNotEqual(qid.split("-")[-1], "q")
        self.assertNotIn("?", qid)

        rows = self.questions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], qid)
        self.assertEqual(rows[0]["question"], "2026?")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
