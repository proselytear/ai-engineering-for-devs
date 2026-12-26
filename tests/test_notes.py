"""Run the new course in the existing offline job without service credentials."""
import json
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
