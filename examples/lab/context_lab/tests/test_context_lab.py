import copy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from context_lab import DATA, context, cosine, index, load, metrics, search, sessions
from context_lab.__main__ import demo
from context_lab.messages import read_pair


class ContextTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_trace_inputs_and_output(self):
        traces = sessions()
        vocab = traces["vocabulary"]
        a, b = traces["traces"]
        self.assertEqual(a["context"]["sources"], [])
        self.assertEqual(b["context"]["sources"], ["rule", "entry", "run"])
        for entry in (a, b):
            self.assertEqual(entry["output"], "".join(vocab[i] for i in entry["output_ids"]))
            self.assertEqual(entry["context"]["prompt"], "".join(vocab[i] for i in entry["input_ids"]))
            self.assertEqual(len(entry["input_ids"]), entry["context"]["input_tokens"])
        self.assertEqual((a["total_ms"], b["total_ms"]), (164, 338))

    def test_ranking_and_metrics(self):
        self.assertEqual(context(mode="vector")["sources"], ["run", "rule", "mail"])
        self.assertEqual(context(mode="identifier")["sources"], ["entry", "rule"])
        self.assertEqual(context(mode="identifier", identifier="cancel")["sources"], [])
        self.assertEqual(context(mode="identifier", identifier="preview")["sources"], ["entry"])
        self.assertAlmostEqual(cosine([2, 0], [1, 1]), 2 ** -0.5)
        with self.assertRaises(ValueError):
            cosine([0, 0], [1, 1])
        result = metrics(search(mode="vector")["hits"], {"entry", "rule", "run"})
        self.assertEqual(result["precision"], 2 / 3)
        self.assertEqual(result["recall"], 2 / 3)

    def test_scope_and_missing_policy(self):
        engineer, stats = index()
        self.assertEqual(stats["scope"], 3)
        self.assertEqual({e["id"] for e in engineer}, {"entry", "rule", "run", "mail"})
        self.assertEqual(context(role="viewer")["sources"], ["run", "mail"])
        self.assertEqual(search(policy=False)["hits"], [])
        self.assertEqual(search(role="stranger")["hits"], [])
        self.assertNotIn("администратору", json.dumps(context(), ensure_ascii=False))
        self.assertNotIn("run-43", context()["prompt"])

    def test_offline_and_stale_sources(self):
        copy_dir = self.root / "example"
        shutil.copytree(DATA, copy_dir)
        (copy_dir / "sources" / "rule.py.txt").write_text("return True", encoding="utf-8")
        self.assertEqual(context(data=copy_dir)["skipped"]["stale"], 1)
        self.assertEqual(context(data=copy_dir)["sources"], context(exclude=["rule"])["sources"])
        with self.assertRaises(ValueError):
            sessions(data=copy_dir)
        (copy_dir / "sources" / "queue.txt").unlink()
        self.assertEqual(context(data=copy_dir)["skipped"]["offline"], 1)
        with self.assertRaises(ValueError):
            context(exclude=["unknown"])

    def test_window(self):
        small = context(window=250)
        self.assertEqual(small["dropped"], ["run"])
        self.assertLessEqual(small["input_tokens"] + small["reserve"], small["window"])
        self.assertIn("run-42 queued", context()["prompt"])
        self.assertNotIn("run-42 queued", small["prompt"])
        with self.assertRaises(ValueError):
            context(window=90)

    def test_reject_unmatched_messages(self):
        for path, key, value in [(("response",), "id", 8), (("request",), "method", "tools/list"),
                                 (("request", "params"), "name", "cancel"),
                                 (("request", "params", "arguments"), "extra", True),
                                 (("response", "result"), "isError", True)]:
            pair = copy.deepcopy(load("mcp.json"))
            section = pair
            for name in path:
                section = section[name]
            section[key] = value
            with self.assertRaises(ValueError):
                read_pair(pair)

    def test_only_two_reads(self):
        report = demo(self.root)
        self.assertTrue(report["same_view"])
        actual = load("calls.json", self.root)
        self.assertEqual(actual["state"], "queued")
        self.assertEqual([x["proposal"]["tool"] for x in actual["effects"]], ["ci.read", "ci.read"])
        self.assertCountEqual([row["kind"] for row in actual["service_events"]
                               if row["kind"] != "queued"], ["read", "read"])
        self.assertEqual([r["operation"] for r in actual["effects"]],
                         [r["operation"] for r in actual["live_calls"]])
        with self.assertRaises(ValueError):
            demo(self.root)
