from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from verification.manifest import read, write
from . import project
from .gateway import HERE


class Capstone(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "student"
        project.initialize(self.root)
        self.work = self.root / "project"
        self.results = self.root / "attempts"
        self.correct = read(HERE / "solution" / "recipe.json")

    def test_isolated_starter_and_defect(self):
        self.assertEqual(list((self.root / "memory").iterdir()), [])
        self.assertFalse(any(self.work.glob("*.py")))
        (self.work / "runner.py").write_text("raise RuntimeError('не загружать')")
        status = project.check(self.root, "broken")
        self.assertFalse(status["passed"])
        self.assertEqual(status["test"], "tested")
        self.assertIn("run", status["failed"])
        with self.assertRaises(ValueError):
            project.reuse(self.root, "broken")
        with self.assertRaises(ValueError):
            project.check(self.root, "../invalid")
        with self.assertRaises(FileExistsError):
            project.initialize(self.root)

    def test_no_execution_or_source_override(self):
        write(self.work / "recipe.json", {**self.correct, "script": "custom.py"})
        with self.assertRaises(ValueError):
            project.check(self.root, "extras")
        write(self.work / "recipe.json", self.correct)
        write(self.work / "ticket.json", {})
        with self.assertRaises(ValueError):
            project.check(self.root, "changed")

    def test_repeat_with_different_source(self):
        write(self.work / "recipe.json", self.correct)
        first = project.check(self.root, "first")
        self.assertEqual(first["phase"], "tested")
        self.assertTrue(project.reuse(self.root, "first")["passed"])
        with self.assertRaises(ValueError):
            project.decide(self.root, "first", first["release"], "operator")
        write(self.work / "recipe.json", {**self.correct, "allow": []})
        self.assertIn("policy", project.reuse(self.root, "first")["different"])
        write(self.work / "recipe.json", {**self.correct, "source": "ledger"})
        with self.assertRaises(ValueError):
            project.check(self.root, "early", "first")
        stale = project.reuse(self.root, "first")
        self.assertFalse(stale["passed"])
        self.assertEqual(stale["different"], ["input", "source_digest"])
        retry = project.check(self.root, "retry", "first")
        self.assertEqual(retry["phase"], "manual_required")
        mismatch = read(self.results / "retry" / "gateway.json")["mismatch"]
        self.assertEqual((mismatch["difference"], mismatch["sent"]), ("$.source", 0))
        write(self.work / "manual.json", read(HERE / "solution" / "manual.json"))
        final = project.check(self.root, "final", "first", True)
        self.assertTrue(final["passed"])
        self.assertEqual(final["revision"], first["revision"])
        self.assertNotEqual(first["release"], final["release"])
        with self.assertRaises(ValueError):
            project.decide(self.root, "final", first["release"], "operator")
        with self.assertRaises(ValueError):
            project.decide(self.root, "final", final["release"], "agent")
        project.decide(self.root, "final", final["release"], "operator")
        write(self.work / "manual.json", {})
        with self.assertRaises(ValueError):
            project.incident(self.root, "final")
        write(self.work / "manual.json", read(HERE / "solution" / "manual.json"))
        result = project.incident(self.root, "final")
        self.assertEqual(result["phase"], "recovered")
        self.assertEqual(result["starts_after_cancel"], {"incident": 1, "repaired": 0})
        self.assertEqual(result["api"], "v1")


if __name__ == "__main__":
    unittest.main()
