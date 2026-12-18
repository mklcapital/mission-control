"""Question text is stored verbatim, and the answer poll keeps extra fields.

Stdlib only. Nothing listens on a port.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest

import answers
import ask


class FrozenNow:
    def astimezone(self):
        return self

    def strftime(self, _fmt):
        return "20261218-100000"

    def isoformat(self, timespec="seconds"):
        return "2026-12-18T10:00:00+00:00"


class FrozenDateTime:
    @staticmethod
    def now():
        return FrozenNow()


class VerbatimQuestionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, ask, "QUESTIONS_FILE", ask.QUESTIONS_FILE)
        self.addCleanup(setattr, ask, "LOCK_FILE", ask.LOCK_FILE)
        self.addCleanup(setattr, ask, "datetime", ask.datetime)
        ask.QUESTIONS_FILE = os.path.join(self.tmp.name, "questions.json")
        ask.LOCK_FILE = os.path.join(self.tmp.name, ".queue.lock")
        ask.datetime = FrozenDateTime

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

    def test_whitespace_question_and_newline_note_stay_verbatim(self):
        # Spaces are not a slug source, and a leading newline in the note
        # must stay inside one JSON string rather than being stripped.
        question = "   "
        note = "\nNOTE-SECRET"
        qid = self.run_ask("--project", "loan", "--type", "yesno", "--q", question, "--note", note)
        self.assertEqual(qid, "20261218-100000-q")
        self.assertNotIn(" ", qid)
        self.assertNotIn("NOTE-SECRET", qid)

        with open(ask.QUESTIONS_FILE, encoding="utf-8") as fh:
            raw = fh.read()
        rows = json.loads(raw)
        self.assertEqual(len(rows), 1)
        stored = rows[0]
        self.assertEqual(stored["id"], qid)
        self.assertEqual(stored["question"], question)
        self.assertNotEqual(stored["question"], "")
        self.assertEqual(stored["context"], note)
        self.assertEqual(stored["project"], "LOAN")
        self.assertNotEqual(stored["project"], "loan")
        self.assertEqual(stored["type"], "yesno")
        self.assertEqual(stored["options"], [])
        self.assertEqual(stored["status"], "open")
        self.assertEqual(raw.count('"id"'), 1)
        self.assertIn("\\nNOTE-SECRET", raw)
        self.assertNotIn("\nNOTE-SECRET", raw)
        self.assertFalse(os.path.exists(ask.QUESTIONS_FILE + ".tmp"))


class ExtraAnswerFieldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(setattr, answers, "ANSWERS_FILE", answers.ANSWERS_FILE)
        self.addCleanup(setattr, answers, "CURSOR_FILE", answers.CURSOR_FILE)
        answers.ANSWERS_FILE = os.path.join(self.tmp.name, "answers.jsonl")
        answers.CURSOR_FILE = os.path.join(self.tmp.name, ".answers_cursor")
        row = {
            "ts": "2026-12-18T10:00:00+00:00",
            "id": "q1",
            "answer": "yes",
            "audit": "AUDIT-KEEP",
        }
        with open(answers.ANSWERS_FILE, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def run_answers(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        old = sys.argv
        sys.argv = ["answers.py", *args]
        try:
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                answers.main()
        finally:
            sys.argv = old
        return stdout.getvalue(), stderr.getvalue()

    def test_poll_keeps_unknown_fields_and_then_advances(self):
        # The poll is a pass-through of the ledger. Dropping an unknown
        # field would hide audit data a writer stored next to the answer.
        out, err = self.run_answers()
        self.assertEqual(err, "")
        row = json.loads(out.strip())
        self.assertEqual(row["id"], "q1")
        self.assertEqual(row["answer"], "yes")
        self.assertEqual(row["audit"], "AUDIT-KEEP")
        self.assertNotIn("\\u", out)
        with open(answers.CURSOR_FILE, encoding="utf-8") as fh:
            cursor = fh.read()
        self.assertEqual(cursor, "2026-12-18T10:00:00+00:00\n")

        out2, err2 = self.run_answers()
        self.assertEqual(out2, "")
        self.assertIn("# no new answers", err2)
        self.assertNotIn("AUDIT-KEEP", err2)
        with open(answers.CURSOR_FILE, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), cursor)


if __name__ == "__main__":
    unittest.main()
