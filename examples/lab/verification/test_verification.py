import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import release
from .deployment import mismatches
from .manifest import read, write
from .reviewer import comparison, grade


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "run"

    def approve(self):
        status = release.test(self.directory)
        self.assertEqual(status["phase"], "tested")
        return release.decide(self.directory, status["release"], "operator")

    def test_controls_and_assistant_are_independent(self):
        self.approve()
        report = read(self.directory / "product.json")
        self.assertTrue(report["passed"])
        self.assertEqual(report["cases"]["delivery"]["counts"]["deliveries"], 2)
        self.assertEqual(report["cases"]["delivery"]["counts"]["notifications"], 1)
        self.assertTrue(read(self.directory / "harness.json")["passed"])
        self.assertTrue(read(self.directory / "controls.json")["passed"])
        self.assertEqual(comparison()["decision"], "keep_baseline")
        self.assertEqual(grade({"R1": [], "R2": None, "R3": ["C2"]})["unanswered"], 1)

    def test_mutants_blocked(self):
        for variant, name in (("old", "C1"), ("duplicate", "C3")):
            directory = self.directory / variant
            report = release.test(directory, variant)
            self.assertEqual(report["product"], [name])
            self.assertEqual(report["phase"], "blocked")
            with self.assertRaises(ValueError):
                release.decide(directory, report["release"], "operator")

    def test_no_implicit_consent(self):
        directory = self.directory
        status = release.test(directory)
        with self.assertRaises(ValueError):
            release.rollout(directory)
        with self.assertRaises(ValueError):
            release.decide(directory, status["release"], "agent")
        with self.assertRaises(ValueError):
            release.decide(directory, "sha256:wrong", "operator")
        release.decide(directory, status["release"], "operator", reject=True)
        with self.assertRaises(ValueError):
            release.rollout(directory)
        self.assertFalse((directory / "canary.db").exists())

    def test_evidence_and_policy_must_match(self):
        self.approve()
        directory = self.directory
        files = release.sources(release.LAB)
        policy = next(name for name in files if name.endswith(".rego"))
        with patch("verification.release.sources", side_effect=[files, {**files, policy: "changed"}]):
            with self.assertRaisesRegex(ValueError, "harness"):
                release.rollout(directory)
        for name in ("product.json", "decision.json", "bundle/product/worker.py"):
            target = directory / name
            original = target.read_bytes()
            if name.endswith(".json"):
                write(target, {**json.loads(original), "edit": True})
            else:
                target.write_bytes(original + b"\n")
            with self.assertRaises(ValueError):
                release.rollout(directory)
            target.write_bytes(original)
        self.assertFalse((directory / "canary.db").exists())

    def test_manual_rollback(self):
        self.approve()
        self.assertEqual(release.rollout(self.directory)["phase"], "deployed")
        self.assertEqual(release.rollback(self.directory)["phase"], "rolled_back")
        audit = read(self.directory / "rollback.json")["audit"]
        self.assertEqual(audit["canary"]["probe"], 405)
        self.assertTrue(audit["full"]["unchanged"])
        with self.assertRaises(ValueError):
            release.recover(self.directory)

    def test_fault_and_regression(self):
        self.approve()
        status = release.rollout(self.directory, incident=True)
        self.assertTrue(status["passed"])
        self.assertEqual(status["phase"], "rolled_back")
        self.assertEqual(status["difference"][0]["instance"], "worker-2")
        recovery = release.recover(self.directory)
        self.assertEqual(recovery["phase"], "recovered")
        self.assertEqual(recovery["starts_after_cancel"], {"incident": 1, "repaired": 0})
        report = read(self.directory / "regression.json")
        self.assertEqual(report["alarms"][0]["instance"], "worker-1")
        self.assertEqual(report["alarms"][0]["observed"], status["difference"][0]["observed"])
        self.assertEqual(report["sample"]["counts"]["starts"], 0)
        self.assertEqual(len(mismatches({"a": 1}, {"b": 1})), 2)
        with self.assertRaises(ValueError):
            release.rollout(self.directory)


if __name__ == "__main__":
    unittest.main()
