from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from coordination import GRAPH, accepts, git, inspect_source, load
from coordination.__main__ import demo
from coordination.economics import MODES, arm, compare, reweight, summary


class CoordinationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.report = demo(cls.root)
        cls.observed = json.loads((cls.root / "observed.json").read_text(encoding="utf-8"))
        cls.costs = json.loads((cls.root / "synthetic.json").read_text(encoding="utf-8"))

    def test_graph_and_sessions(self):
        for index, mode in enumerate(MODES):
            run = self.observed[mode]
            self.assertEqual(sum(r["source"] == "replay" for r in run["trace"]), index)
            self.assertEqual(len(run["effects"]), 2)
            events = run["intervals"]
            self.assertEqual(set(events), set(GRAPH))
            for stage, dependencies in GRAPH.items():
                for prerequisite in dependencies:
                    self.assertLessEqual(events[prerequisite]["end_ns"], events[stage]["start_ns"])
            overlap = (max(events[role]["start_ns"] for role in ("author", "reviewer"))
                       < min(events[role]["end_ns"] for role in ("author", "reviewer")))
            self.assertEqual(overlap, mode == "two")
        self.assertEqual(len({run["contract"]["base"] for run in self.observed.values()}), 1)
        self.assertEqual(len({run["contract"]["final_revision"] for run in self.observed.values()}), 1)

    def test_independent_copies_and_banks(self):
        for mode, observation in self.observed.items():
            root = self.root / mode
            self.assertNotEqual(git(root / "author", "rev-parse", "--git-dir"),
                                git(root / "reviewer", "rev-parse", "--git-dir"))
            self.assertFalse((root / "author" / "checks.json").exists())
            self.assertEqual((root / "reviewer" / "preview.py").read_text(encoding="utf-8"),
                             load("records.json")["base"])
            for role, contribution in observation["contributions"].items():
                db = sqlite3.connect((root / f"{role}.sqlite").as_uri() + "?mode=ro", uri=True)
                try:
                    notes = db.execute("SELECT revision,observation FROM notes").fetchall()
                finally:
                    db.close()
                self.assertIn((contribution["revision"], contribution["operation"]), notes)
                other = "author" if role == "reviewer" else "reviewer"
                self.assertNotIn(observation["contributions"][other]["operation"], [r[1] for r in notes])

    def test_reject_stale_dirty_and_wrong_criterion(self):
        for mode, run in self.observed.items():
            self.assertTrue(run["initial"]["passed"])
            self.assertFalse(run["stale_accepted"])
            self.assertFalse(run["defect"]["passed"])
            failed = [r for r in run["defect"]["results"] if r["observed"] != r["expected"]]
            self.assertEqual([r["state"] for r in failed], ["cancelled"])
            folder = self.root / mode / "final"
            self.assertTrue(accepts(folder, run["final"], run["contract"]["criterion"]))
            self.assertFalse(accepts(folder, run["final"], "другое условие"))
            (folder / "extra").write_text("extra", encoding="utf-8")
            self.assertFalse(accepts(folder, run["final"], run["contract"]["criterion"]))

    def test_no_execution_or_reuse_of_existing_folder(self):
        with self.assertRaises(ValueError):
            inspect_source("def may_request(state, has_right):\n    return print(state)")
        with self.assertRaises(ValueError):
            demo(self.root)

    def test_charges_for_open_work_and_repeated_attempts(self):
        manual, one, two = self.costs["arms"]
        self.assertEqual(manual["total"]["calls"], 0)
        self.assertEqual(one["total"]["repeats"], 1)
        total = two["total"]
        self.assertEqual(total["elapsed_min"]["c2"], 120)
        self.assertEqual(total["per_accepted"], (80 * 100 + 93 * 4 + 36 * 12 + 10 * 25) / 3)
        self.assertEqual(total["open"], 1)
        self.assertEqual(total["attempts"], 5)
        assumptions = two["assumptions"]
        active = summary(load("economics.json")["modes"]["two"], assumptions, ["c2"])
        self.assertIsNone(active["per_accepted"])
        self.assertGreater(active["total"], 0)
        self.assertLess(total["per_accepted"], one["total"]["per_accepted"])
        adjusted = self.costs["same_mix"]["per_accepted"]
        self.assertGreater(adjusted["two"], adjusted["one"])

    def test_block_mismatched_comparisons(self):
        for section, key in [("contract", "base"), ("contract", "criterion"),
                             ("assumptions", "load"), ("assumptions", "service"),
                             ("assumptions", "rates"), ("assumptions", "quota_per_change")]:
            arms = deepcopy(self.costs["arms"])
            arms[2][section][key] = "changed"
            decision = compare(arms)
            self.assertEqual(decision["differences"], [key])
            self.assertIsNone(decision["per_accepted"])
            with self.assertRaises(ValueError):
                reweight(arms, {"simple": 1, "complex": 1})
        self.assertFalse(self.costs["mismatched"]["comparable"])

    def test_incomplete_or_unbounded_inputs(self):
        for field in ("observation_minutes", "quota_per_change"):
            data = load("economics.json")
            data["assumptions"][field] = 1
            with self.assertRaises(ValueError):
                arm(data, "two", self.observed["two"])
        data = load("economics.json")
        data["modes"]["manual"].pop("s2")
        with self.assertRaises(ValueError):
            arm(data, "manual", self.observed["manual"])
