"""choice/multi/dropdown must reject option strings that strip to nothing,
and answers.py must not invent a ledger or cursor when no answers exist.

Stdlib only. The scripts run against a temp copy so the repo tree stays clean.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


class BlankOptionsAndMissingLedgerTests(unittest.TestCase):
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

    def test_blank_option_strings_write_no_question(self):
        cases = [
            ("choice", "|"),
            ("choice", " | "),
            ("choice", "||"),
            ("multi", "|"),
            ("dropdown", " | | "),
        ]
        for qtype, opt in cases:
            cwd, script = self._copy_script("ask.py")
            proc = self._run(
                script,
                [
                    "--project",
                    "LOAN",
                    "--type",
                    qtype,
                    "--q",
                    "SENTINEL-QUESTION-TEXT",
                    "--opt",
                    opt,
                ],
                cwd,
            )
            questions = os.path.join(cwd, "questions.json")
            self.assertEqual(proc.returncode, 2, (qtype, opt, proc.stderr))
            self.assertIn("--opt is required", proc.stderr)
            self.assertFalse(os.path.exists(questions), (qtype, opt))
            self.assertFalse(os.path.exists(questions + ".tmp"), (qtype, opt))
            self.assertNotIn("SENTINEL-QUESTION-TEXT", proc.stdout)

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
                "A|B",
            ],
            cwd,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        questions = os.path.join(cwd, "questions.json")
        with open(questions, encoding="utf-8") as fh:
            rows = json.load(fh)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["options"], ["A", "B"])
        self.assertEqual(rows[0]["question"], "SENTINEL-QUESTION-TEXT")
        self.assertEqual(rows[0]["status"], "open")
        self.assertFalse(os.path.exists(questions + ".tmp"))

    def test_missing_ledger_prints_nothing_and_creates_no_files(self):
        cwd, script = self._copy_script("answers.py")
        proc = self._run(script, [], cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "# no new answers\n")
        self.assertFalse(os.path.exists(os.path.join(cwd, "answers.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(cwd, ".answers_cursor")))

        proc = self._run(script, ["--all"], cwd)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "# no new answers\n")
        self.assertFalse(os.path.exists(os.path.join(cwd, "answers.jsonl")))
        self.assertFalse(os.path.exists(os.path.join(cwd, ".answers_cursor")))
