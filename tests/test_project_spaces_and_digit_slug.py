"""Project chips keep surrounding spaces, and digits stay in the question id.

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
        return "20261206-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-06T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class ProjectSpaceAndDigitSlugTests(unittest.TestCase):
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

    def test_spaced_project_stays_distinct_and_digits_survive_the_slug(self):
        # Uppercasing must not strip. " loan " and "LOAN" are different chips.
        # The sixth word is dropped; the digit in "Room 2" stays in the id.
        spaced = self.run_ask(
            "--project", " loan ",
            "--type", "yesno",
            "--q", "Room 2 ready now please go",
        )
        plain = self.run_ask(
            "--project", "LOAN",
            "--type", "yesno",
            "--q", "Other item",
        )
        self.assertEqual(spaced, "20261206-100000-room-2-ready-now-please")
        self.assertIn("-2-", spaced)
        self.assertNotIn("go", spaced)
        self.assertNotIn("Room", spaced)
        self.assertEqual(plain, "20261206-100000-other-item")
        self.assertNotEqual(plain, spaced)

        rows = self.questions()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], spaced)
        self.assertEqual(rows[0]["project"], " LOAN ")
        self.assertNotEqual(rows[0]["project"], "LOAN")
        self.assertNotEqual(rows[0]["project"], " loan ")
        self.assertEqual(rows[0]["question"], "Room 2 ready now please go")
        self.assertEqual(rows[0]["type"], "yesno")
        self.assertEqual(rows[0]["options"], [])
        self.assertEqual(rows[0]["context"], "")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[1]["id"], plain)
        self.assertEqual(rows[1]["project"], "LOAN")
        self.assertEqual(rows[1]["question"], "Other item")
        self.assertEqual(rows[1]["status"], "open")
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


if __name__ == "__main__":
    unittest.main()
