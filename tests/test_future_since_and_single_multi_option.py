"""A future --since hides every dated row, and a multi question may have one option.

Stdlib only. The scripts run against a temp copy so the repo tree stays clean.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


class FutureSinceAndSingleMultiOptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _copy_script(self, name):
        dest_dir = tempfile.mkdtemp(dir=self.tmp.name)
        src = os.path.join(os.path.dirname(os.path.dirname(__file__)), name)
        dest = os.path.join(dest_dir, name)
        shutil.copy(src, dest)
        return dest_dir, dest

    def _run(self, script, args, cwd):
        return subprocess.run(
            [sys.executable, script, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_future_since_prints_nothing_and_leaves_cursor(self):
        cwd, script = self._copy_script("answers.py")
        ledger = os.path.join(cwd, "answers.jsonl")
        cursor = os.path.join(cwd, ".answers_cursor")
        rows = [
            {"ts": "2026-12-01T00:00:00", "id": "q1", "answer": "OLD-ROW-SHOULD-STAY-HIDDEN"},
            {"ts": "2026-12-02T00:00:00", "id": "q2", "answer": "ALSO-HIDDEN"},
        ]
        with open(ledger, "w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")
        with open(cursor, "w", encoding="utf-8") as fh:
            fh.write("2026-12-01T00:00:00\n")
        with open(ledger, encoding="utf-8") as fh:
            before = fh.read()

        proc = self._run(script, ["--since", "2099-01-01T00:00:00"], cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "# no new answers\n")
        self.assertNotIn("OLD-ROW-SHOULD-STAY-HIDDEN", proc.stdout)
        self.assertNotIn("ALSO-HIDDEN", proc.stdout)
        with open(cursor, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "2026-12-01T00:00:00\n")
        with open(ledger, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)

    def test_single_multi_option_is_stored(self):
        cwd, script = self._copy_script("ask.py")
        proc = self._run(
            script,
            [
                "--project",
                "LOAN",
                "--type",
                "multi",
                "--q",
                "SENTINEL-QUESTION-TEXT",
                "--opt",
                "OnlyMulti",
            ],
            cwd,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        questions = os.path.join(cwd, "questions.json")
        with open(questions, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["options"], ["OnlyMulti"])
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[0]["type"], "multi")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertFalse(os.path.exists(questions + ".tmp"))
        self.assertNotIn("SENTINEL-QUESTION-TEXT", proc.stderr)

        proc = self._run(
            script,
            [
                "--project",
                "loan",
                "--type",
                "choice",
                "--multi",
                "--q",
                "SECOND-QUESTION-TEXT",
                "--opt",
                " OnlyChoice ",
            ],
            cwd,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(questions, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["options"], ["OnlyChoice"])
        self.assertEqual(rows[1]["type"], "multi")
        self.assertEqual(rows[1]["project"], "LOAN")
        self.assertEqual(rows[0]["status"], "open")
        self.assertFalse(os.path.exists(questions + ".tmp"))


if __name__ == "__main__":
    unittest.main()
