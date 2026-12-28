"""A choice question may have one option, and a ledger of blank lines is empty.

Stdlib only. The scripts run against a temp copy so the repo tree stays clean.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


class SingleOptionAndBlankLedgerTests(unittest.TestCase):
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

    def test_single_choice_option_is_stored(self):
        cwd, script = self._copy_script("ask.py")
        proc = self._run(
            script,
            [
                "--project",
                "LOAN",
                "--type",
                "choice",
                "--q",
                "SENTINEL-QUESTION-TEXT",
                "--opt",
                "Only",
            ],
            cwd,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        questions = os.path.join(cwd, "questions.json")
        with open(questions, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["options"], ["Only"])
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[0]["type"], "choice")
        self.assertEqual(rows[0]["status"], "open")
        self.assertEqual(rows[0]["project"], "LOAN")
        self.assertFalse(os.path.exists(questions + ".tmp"))
        self.assertNotIn("SENTINEL-QUESTION-TEXT", proc.stderr)

        proc = self._run(
            script,
            [
                "--project",
                "LOAN",
                "--type",
                "dropdown",
                "--q",
                "SECOND-QUESTION-TEXT",
                "--opt",
                " OnlyDrop ",
            ],
            cwd,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(questions, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["options"], ["OnlyDrop"])
        self.assertEqual(rows[1]["type"], "dropdown")
        self.assertEqual(rows[0]["status"], "open")

    def test_blank_ledger_lines_print_nothing_and_create_no_cursor(self):
        cwd, script = self._copy_script("answers.py")
        ledger = os.path.join(cwd, "answers.jsonl")
        with open(ledger, "w", encoding="utf-8") as fh:
            fh.write("\n\n  \n\t\n")
        with open(ledger, encoding="utf-8") as fh:
            before = fh.read()

        proc = self._run(script, [], cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "# no new answers\n")
        self.assertFalse(os.path.exists(os.path.join(cwd, ".answers_cursor")))
        with open(ledger, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)

        proc = self._run(script, ["--all"], cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "# no new answers\n")
        self.assertFalse(os.path.exists(os.path.join(cwd, ".answers_cursor")))
        with open(ledger, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), before)

        proc = self._run(script, ["--peek"], cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "# no new answers\n")
        self.assertFalse(os.path.exists(os.path.join(cwd, ".answers_cursor")))


if __name__ == "__main__":
    unittest.main()
