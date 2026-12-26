"""Run the new course in the existing offline job without service credentials."""
import json
import shutil
import tempfile
from pathlib import Path
import re
import subprocess
import sys
import unittest
from urllib.parse import urlparse, unquote


BASE = Path(__file__).resolve().parents[1] / "notes"


class Notes(unittest.TestCase):
    def run_cli(self, *args):
        process = subprocess.run([sys.executable, "-B", *args], cwd=BASE, capture_output=True,
                                 timeout=180, encoding="utf-8")
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

    def test_recorded_gateway_after_personal_review(self):
        # The exercise in M11 deliberately changes the student's instructions.
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "notes"
            shutil.copytree(BASE / "harness", work / "harness", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(BASE / "units/u06", work / "units/u06", ignore=shutil.ignore_patterns("__pycache__"))
            cmd = [sys.executable, "-B", "units/u06/lab.py"]
            personal = work / "harness/review.md"
            personal.write_text(personal.read_text(encoding="utf-8") + "\nСравни оба случая.", encoding="utf-8")
            before = personal.read_bytes()
            trial = subprocess.run(cmd, cwd=work, capture_output=True, timeout=30)
            self.assertEqual(trial.returncode, 0, trial.stderr)
            self.assertEqual(personal.read_bytes(), before)
            fixed = work / "harness/measurement.md"
            fixed.write_text("Другой текст", encoding="utf-8")
            mismatch = subprocess.run(cmd, cwd=work, capture_output=True, timeout=30)
            self.assertEqual(mismatch.returncode, 2)
            self.assertIn(b"measurement.md", mismatch.stderr)

    def test_examples(self):
        self.run_cli("course.py", "verify")

    def test_history(self):
        self.run_cli("-m", "unittest", "discover", "-s", "checks")
        self.run_cli("-m", "harness", "check")
        self.run_cli("pipeline.py", "check")

    def test_course(self):
        units = json.loads((BASE / "route.json").read_text(encoding="utf-8"))
        self.assertEqual(list(units), ["intro"] + [f"m{n:02}" for n in range(1, 19)] +
                         [f"u{n:02}" for n in range(1, 9)] + ["outro"])
        index = (BASE.parent / "README.md").read_text(encoding="utf-8")
        for unit in units:
            self.assertIn(f"](notes/units/{unit}/README.md)", index)
            for name in ("README.md", "lab.py"):
                self.assertTrue((BASE / "units" / unit / name).is_file())
        for path in BASE.rglob("*.md"):
            if any(part.startswith(".") or part == "target" for part in path.relative_to(BASE).parts):
                continue
            content = re.sub(r"\x60\x60\x60.*?\x60\x60\x60", "", path.read_text(encoding="utf-8"), flags=re.S)
            for href in re.findall(r"\]\(([^)\s]+)\)", content):
                target = urlparse(href)
                if target.scheme or not target.path:
                    continue
                actual = (path.parent / unquote(target.path)).resolve()
                self.assertTrue(actual.is_relative_to(BASE.parent) and actual.exists(), (path, href))
