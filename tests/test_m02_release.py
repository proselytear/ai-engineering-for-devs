"""Проверки комплекта М02 с позиции участника и автора."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from harness import m02
from scripts import package
from scripts.m02_cases import cases


class ModuleTwoRelease(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "dist/m02"
        for name in package.M02_CODE + package.M02_LESSONS + package.M02_REVIEW:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.ROOT / name, target)

    def test_isolated_archive_and_replay(self):
        (self.root / ".env").write_text("nothing")
        package.build(self.root, module="m02")
        unpack = self.root / "workspace"
        with zipfile.ZipFile(self.out / "m02-start.zip") as bundle:
            self.assertEqual(set(bundle.namelist()),
                             set(package.M02_CODE + package.M02_LESSONS + ["README.md"]))
            self.assertNotIn("](review.md)", bundle.read("modules/m02/check.md").decode())
            bundle.extractall(unpack)
        self.assertFalse((unpack / "orders").exists())
        self.assertFalse((unpack / "modules/m01").exists())

        def cli(*args, expected=0):
            p = subprocess.run([sys.executable, "-B", "-S", "course.py", *args],
                               cwd=unpack, capture_output=True, text=True, timeout=10)
            self.assertEqual(p.returncode, expected, p.stdout + p.stderr)
            return p.stdout

        cli("doctor", "m02")
        run_id = re.search(r"ID ([0-9a-f]{12})", cli("start", "m02"))[1]
        run = unpack / ".runs" / run_id
        example = json.loads((self.root / "modules/m02/example.json").read_bytes())
        card = json.loads((run / "attempt.json").read_bytes())
        self.assertEqual(card["files"], example["files"])
        self.assertEqual(card["sourceSha256"], example["sourceSha256"])
        card["reviews"] = example["reviews"]
        (run / "attempt.json").write_text(json.dumps(card), encoding="utf-8")
        cli("check", "m02", run_id, expected=1)
        result = json.loads((run / "report.json").read_bytes())["results"]
        self.assertEqual(result["A"]["status"], "SCHEMA_ERROR")
        self.assertIn("unknowns", result["A"]["issues"][0])
        for key, decision in (("B", "unsupported"), ("C", "supported")):
            self.assertEqual(result[key]["status"], "REVIEW")
            self.assertEqual(result[key]["manual"]["decision"], decision)
        cli("stop", "m02", run_id)

        single_id = re.search(r"ID ([0-9a-f]{12})", cli("replay", "m02", "B"))[1]
        reports = []
        for _ in range(3):
            cli("check", "m02", single_id)
            reports.append((unpack / ".runs" / single_id / "report.json").read_bytes())
        self.assertEqual(len(set(reports)), 1)
        self.assertIsNone(json.loads(reports[0])["results"]["B"]["manual"])

    def test_integrity_and_separate_review(self):
        package.build(self.root, module="m02")
        first = (self.out / "SHA256SUMS").read_bytes()
        package.build(self.root, module="m02")
        self.assertEqual(first, (self.out / "SHA256SUMS").read_bytes())
        for line in first.decode().splitlines():
            sha, filename = line.split()
            self.assertEqual(sha, hashlib.sha256((self.out / filename).read_bytes()).hexdigest())
        manifest = json.loads((self.out / "manifest.json").read_bytes())
        self.assertEqual(manifest["version"], m02.VERSION)
        for file in ("m02-review.zip", "m02-offline.zip"):
            with zipfile.ZipFile(self.out / file) as bundle:
                self.assertTrue(set(package.M02_REVIEW).issubset(bundle.namelist()))
                self.assertEqual(set(bundle.namelist()), set(manifest["archives"][file]["files"]))

    def test_bad_fixture_cannot_be_packaged(self):
        data = self.root / "modules/m02/data"
        shutil.copyfile(data / "B.json", data / "A.json")
        with self.assertRaisesRegex(ValueError, "A.json"):
            package.build(self.root, module="m02")

    def test_same_observations_and_unrelated_order(self):
        evidence = json.loads((m02.MODULE / "data/evidence.json").read_bytes())
        self.assertEqual([row["id"] for row in evidence], [f"L{i}" for i in range(1, 8)])
        for file in ("client.jsonl", "server.jsonl", "orders.json"):
            source = package.ROOT / "modules/m01/data/lost-response" / file
            self.assertEqual(source.read_bytes(), (m02.MODULE / "data" / file).read_bytes())
        self.assertEqual(evidence[-1]["source"], "other-session.json#14")
        self.assertIn("14", evidence[-1]["text"])
        self.assertNotIn("41", evidence[-1]["text"])

    def test_cases_in_the_offline_exercise(self):
        rows = cases()
        self.assertEqual([r["result"]["status"] for r in rows],
                         ["SCHEMA_ERROR", "REVIEW", "REVIEW", "REFERENCE_ERROR", "REVIEW"])
        for row in rows[3:]:
            self.assertEqual(row["answer"]["claim"], rows[2]["answer"]["claim"])
        self.assertEqual(rows[4]["result"]["sources"][0]["id"], "L7")

    def test_question_text_and_key_alignment(self):
        bank = json.loads((package.ROOT / "course/questions.json").read_bytes())
        answers = json.loads((package.ROOT / "course/answers.json").read_bytes())
        check = (m02.MODULE / "check.md").read_text(encoding="utf-8")
        review = (m02.MODULE / "review.md").read_text(encoding="utf-8")
        for q in (r for r in bank if r["lesson"] == "m02-check"):
            key = next(a for a in answers if a["id"] == q["id"])
            self.assertIn(q["question"], check)
            for letter, item in zip("АБВ", q["options"]):
                self.assertIn(f"- {letter}. {item}", check)
            self.assertIn(key["answer"], review)
            self.assertIn(key["why"], review)
            self.assertNotIn(key["why"], check)
