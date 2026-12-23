from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from verification.manifest import read
from .flow import fixture, mix_control, run, unique, verdict


class Flow(unittest.TestCase):
    def test_controlled_pair(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp) / "flow"
            report = run(directory)
            off, on = [read(directory / f"{mode}.json") for mode in ("off", "on")]
        self.assertTrue(report["passed"] and report["hypothesis_supported"])
        self.assertEqual(report["gain_pp"], 40)
        self.assertEqual(off["input"], on["input"])
        self.assertEqual([d["status"] for d in off["decisions"]], [405, 405, 405])
        self.assertEqual([d["status"] for d in on["decisions"]], [409, 200, 200])
        self.assertFalse(any(on["guards"].values()))
        self.assertEqual(len(on["duplicates"]), 1)
        self.assertEqual(len(on["jobs"]), 14)
        self.assertEqual(on["groups"]["all"]["changes"], 10)
        self.assertEqual(on["wait"], {"started_changes": 9, "without_start": 1, "median_s": 1540})
        self.assertEqual(off["wait"]["median_s"], 3830)
        rows = {(r["project"], r["branch"], r["change_id"]): r for r in on["rows"]}
        self.assertIn(("demo", "side", "B"), rows)
        self.assertIn(("peer", "main", "B"), rows)
        b = rows["demo", "main", "B"]
        self.assertEqual(b["update_no"], 3)
        self.assertEqual(b["outcomes"], {"b3": "pass", "b3-short": "incomplete"})
        self.assertTrue(rows["demo", "main", "A"]["timely"])
        self.assertEqual(rows["demo", "main", "F"]["verdict_s"], 3600)
        self.assertEqual(rows["demo", "main", "I"]["observed_without_start_s"], 3600)
        self.assertFalse(rows["demo", "main", "G"]["timely"])
        self.assertFalse(rows["demo", "main", "D"]["timely"])

    def test_short_window_blocks_comparison(self):
        with TemporaryDirectory() as tmp:
            report = run(Path(tmp) / "short", 12500)
        self.assertFalse(report["passed"] or report["comparable"] or report["hypothesis_supported"])
        self.assertIsNone(report["gain_pp"])
        self.assertEqual(report["modes"]["on"]["groups"]["all"]["short_windows"], 2)

    def test_cancelled_incomplete_and_duplicate(self):
        stream = fixture()
        task = {**stream["events"][0], "cancelled": True, "start": None, "finish": None}
        self.assertEqual(verdict(task, stream["required"], 3600), "cancelled")
        task.update(cancelled=False, start=0, finish=9, checks={"unit": "pass"})
        self.assertEqual(verdict(task, stream["required"], 3600), "incomplete")
        stream["events"].append({**stream["events"][0], "duration": 30})
        with self.assertRaises(ValueError):
            unique(stream)

    def test_reference_mix(self):
        control = mix_control()
        self.assertEqual(control["first_percent"], 60)
        self.assertEqual(control["second_percent"], 75)
        self.assertEqual(control["second_at_first_mix_percent"], 60)


if __name__ == "__main__":
    unittest.main()
