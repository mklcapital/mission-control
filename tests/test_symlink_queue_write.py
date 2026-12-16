"""ask.py must not write through a symlinked questions.json.

Stdlib only. The queue, the lock, and the outside file are in a temp dir.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

import ask


OUTSIDE = '[{"id":"OUTSIDE-ROW","question":"OUTSIDE-FILE-MARKER"}]\n'


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261216-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-16T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class SymlinkQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, ask, "QUESTIONS_FILE", ask.QUESTIONS_FILE)
        self.addCleanup(setattr, ask, "LOCK_FILE", ask.LOCK_FILE)
        self.addCleanup(setattr, ask, "datetime", ask.datetime)
        self.addCleanup(setattr, ask.time, "time", ask.time.time)
        self.outside = os.path.join(self.tmp.name, "outside.json")
        with open(self.outside, "w", encoding="utf-8") as fh:
            fh.write(OUTSIDE)
        ask.QUESTIONS_FILE = os.path.join(self.tmp.name, "questions.json")
        os.symlink(self.outside, ask.QUESTIONS_FILE)
        ask.LOCK_FILE = os.path.join(self.tmp.name, ".queue.lock")
        ask.datetime = FrozenDateTime
        ask.time.time = lambda: 1700000000.5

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

    def test_replace_does_not_overwrite_the_symlink_target(self):
        # open() follows the link on read. The atomic replace must swap the
        # symlink itself, not write the new question into the outside file.
        question = "Ship it now"
        qid = self.run_ask("--project", "loan", "--type", "yesno", "--q", question)
        self.assertEqual(qid, "20261216-100000-ship-it-now")

        with open(self.outside, encoding="utf-8") as fh:
            outside = fh.read()
        self.assertEqual(outside, OUTSIDE)
        self.assertNotIn(question, outside)
        self.assertNotIn(qid, outside)
        self.assertFalse(os.path.islink(ask.QUESTIONS_FILE))
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertGreaterEqual(len(rows), 1)
        stored = rows[-1]
        self.assertEqual(stored["id"], qid)
        self.assertEqual(stored["question"], question)
        self.assertEqual(stored["project"], "LOAN")
        self.assertNotEqual(stored["project"], "loan")
        self.assertEqual(stored["type"], "yesno")
        self.assertEqual(stored["options"], [])
        self.assertEqual(stored["status"], "open")
        self.assertNotIn("OUTSIDE-FILE-MARKER", stored["question"])


if __name__ == "__main__":
    unittest.main()
