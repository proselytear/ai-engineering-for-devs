"""Regression checks for the differences students must be able to detect."""
from pathlib import Path
import os
import subprocess
import json
import random
import sys
import tempfile
import unittest

NOTES = Path(__file__).resolve().parents[1]
M17 = NOTES / "units/m17"
sys.path[:0] = [str(NOTES), str(M17)]
from costs import summary
from units.u03 import lab as tuning
from product import groups
from pairs import collect, context, digest, encode, envelope, grade, prompt, visible


class Acceptance(unittest.TestCase):
    def test_bad_suggestion_on_reachable_input(self):
        hits = [dict(kind="hit", reachable=True, accepted=True)] * 3
        abstain = dict(kind="abstain", reachable=False, accepted=True)
        counts = dict(base={"hits": 1}, prompt={"hits": 2},
                      lora=tuning.summary(hits + [abstain]))
        self.assertEqual(tuning.decide(counts, cost=10, budget=5), "candidate")
        wrong = dict(kind="wrong", reachable=True, accepted=False)
        counts["lora"] = tuning.summary(hits + [abstain, wrong])
        self.assertEqual(tuning.decide(counts, cost=10, budget=5), "keep-base")

    def test_restore_with_tmpdir_inside_git(self):
        with tempfile.TemporaryDirectory(dir=NOTES) as work:
            path = subprocess.check_output(
                [sys.executable, "-B", "app/reference/restore.py", "C"], cwd=NOTES,
                env=dict(os.environ, TMPDIR=work, TEMP=work, TMP=work), text=True, timeout=30)
            root = Path(path.strip())
            self.assertEqual(root.parent.resolve(), Path(work).resolve())
            java = (root / "src/main/java/notes/NotesController.java").read_text(encoding="utf-8")
            self.assertIn("MultiValueMap", java)
            self.assertIn("limit", java)

    def test_comparison_respects_id_order(self):
        cases = groups(json.loads((M17 / "demo.json").read_text(encoding="utf-8")))
        with tempfile.TemporaryDirectory() as work:
            row = next(r for r in collect(cases, "exact", work, visible, random.Random(17))
                       if r["group"] == 1 and r["field"] == "expected" and r["version"] == "H1")
        group = cases[1]
        self.assertEqual(grade(row, group, True), "зачёт")
        forecast, review = row["calls"]
        answer = json.loads(forecast["answer"])
        self.assertGreater(len(answer["ids"]), 1)
        answer["ids"].reverse()
        forecast["answer"] = encode(answer)
        review["prompt"] = prompt(context(group, group["expected"], forecast["answer"]))
        review["allowed"] = digest(review["prompt"])
        review["harness_hash"] = digest(envelope(review["prompt"]))
        self.assertEqual(grade(row, group, True), "прогноз")

    def test_include_failed_attempts(self):
        cost = summary(NOTES / "fixtures/costs.csv")
        self.assertEqual(cost["product"][:3], [4, 29, 6])
        self.assertEqual(str(cost["product"][3]), "0.21")
        self.assertEqual(cost["study"][-1], 1)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "attempts.csv"
            rows = (NOTES / "fixtures/costs.csv").read_text(encoding="utf-8").splitlines()
            path.write_text("\n".join(rows + [rows[-1]]), encoding="utf-8")
            with self.assertRaises(ValueError):
                summary(path)


if __name__ == "__main__":
    unittest.main()
