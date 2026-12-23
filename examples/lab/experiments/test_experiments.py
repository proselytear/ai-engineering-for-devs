from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import incident, review, train
from .common import DATA, read, rows, write


class Lessons(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)

    def test_one_source_before_cutoff(self):
        data = rows(DATA / "train.csv")
        initial = train.aggregate(data)
        early = [r for r in data if int(r["observed"]) <= int(r["report"])]
        self.assertEqual(train.aggregate(early * 2), initial)
        self.assertEqual(len(initial), 30)
        self.assertEqual(sum(r["label"] is None for r in initial), 2)
        with self.assertRaises(ValueError):
            train.load("train", {"S001"})
        with self.assertRaises(ValueError):
            train.aggregate(data + [{**data[0], "status": "200"}])

    def test_threshold_is_fixed(self):
        train.prepare(self.directory)
        self.assertFalse((self.directory / "predictions.csv").exists())
        path = self.directory / "model.json"
        write(path, {**read(path), "threshold": 0.1})
        with self.assertRaises(ValueError):
            train.score(self.directory)

    def test_training_is_repeatable_and_holds_out_novel_cases(self):
        first = train.run(self.directory)
        with TemporaryDirectory() as repeat:
            self.assertEqual(first, train.run(Path(repeat)))
        with self.assertRaises(ValueError):
            train.score(self.directory)
        self.assertEqual(first["threshold"], 0.4)
        self.assertEqual(first["quality"]["rule"]["cost"], 12)
        self.assertEqual(first["quality"]["model"]["cost"], 5)
        self.assertEqual(first["transfer"]["rule"]["cases"], 4)
        self.assertEqual(first["transfer"]["rule"], first["transfer"]["model"])
        self.assertEqual(first["monitor"]["missing_start"], 4)
        self.assertEqual(first["monitor"]["active"], "rule")

    def test_reviewer_does_not_get_credit_for_incomplete_answers(self):
        summary = review.run(self.directory)
        self.assertTrue(summary["passed"])
        self.assertEqual(summary["decision"], "keep_baseline")
        self.assertEqual(summary["quality"]["candidate"], {"missed": 1, "false": 1, "unanswered": 0})
        self.assertEqual(summary["quality"]["unavailable"]["unanswered"], 3)
        runs = read(self.directory / "comparison.json")["runs"]
        self.assertEqual(runs["short_context"]["changed"], ["context"])
        self.assertEqual(runs["candidate"]["incomplete_attempts"], 1)
        self.assertEqual(runs["candidate"]["changed"], ["model"])
        records = read(DATA / "reviews.json")["baseline"]
        with self.assertRaises(ValueError):
            review.evaluate({**review.BASELINE, "revision": "new"}, records)
        with self.assertRaises(ValueError):
            review.evaluate(review.BASELINE, records, available=False)
        with self.assertRaises(ValueError):
            review.evaluate({**review.BASELINE, "route": "elsewhere"}, records)

    def test_incident_needs_linked_attempt(self):
        report = incident.run(self.directory)
        self.assertTrue(report["passed"])
        self.assertEqual(report["runs"]["run-42"]["attempts"], 2)
        self.assertEqual(report["runs"]["run-42"]["unique_events_received"], 1)
        self.assertEqual(report["trials"]["assistant"]["unfinished"], 1)
        events = rows(DATA / "events.csv")
        deployments = read(DATA / "deployments.json")
        for event in events:
            if event["run"] == "run-42" and event["event"] == "started":
                event["attempt"] = "unrelated"
        self.assertEqual(incident.diagnose(events, deployments, "demo", "run-42")["conclusion"], "unknown")
        trials = rows(DATA / "trials.csv")
        with self.assertRaises(ValueError):
            incident.compare(trials + [trials[0]])


if __name__ == "__main__":
    unittest.main()
