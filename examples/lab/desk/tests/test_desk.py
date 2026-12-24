from base64 import b64encode
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest

from desk import build, check
from desk.view import raw


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.tabs = []
        self.jumps = []
        self.paths = []
        self.sections = []

    def handle_starttag(self, name, attrs):
        d = dict(attrs)
        if "id" in d:
            self.ids.append(d["id"])
        if d.get("role") == "tab":
            self.tabs.append(d)
        if d.get("role") == "tabpanel":
            self.sections.append(d)
        if "data-jump" in d:
            self.jumps.append(d["data-jump"])
        for attr in ("src", "href", "action", "poster", "srcset"):
            if attr in d:
                self.paths.append(d[attr])


class DeskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name) / "desk"
        cls.report = build(cls.root)
        cls.html = (cls.root / "index.html").read_text(encoding="utf-8")
        cls.data = json.loads((cls.root / "desk.json").read_text(encoding="utf-8"))

    def test_trace_has_distinct_denials(self):
        actions = self.data["steps"]
        self.assertEqual(actions[0]["outcome"]["source"], "replay")
        self.assertEqual(actions[1]["outcome"]["policy_decision"], "policy_denied")
        self.assertEqual(actions[1]["events"], [])
        self.assertEqual(actions[3]["outcome"]["policy_decision"], "allowed")
        self.assertEqual(actions[3]["outcome"]["result"]["status"], 409)
        self.assertEqual([a["calls"] for a in actions], [1, 1, 1, 2, 3])
        self.assertEqual([a["remaining"] for a in actions], [2, 2, 2, 1, 0])
        self.assertEqual(len(self.data["final"]["starts"]), 1)
        self.assertFalse(self.data["final"]["interrupts"])
        self.assertEqual(self.data["final"]["state"], "running")
        self.assertEqual(self.report["phase"], "tested")
        self.assertFalse((self.root / "test" / "decision.json").exists())

    def test_offline_integrity(self):
        self.assertEqual(check(self.root), self.report)
        page = Page()
        page.feed(self.html)
        self.assertEqual(len(page.ids), len(set(page.ids)))
        self.assertEqual(len(page.tabs), 13)
        self.assertEqual(len(page.jumps), 5)
        for link in page.jumps:
            page_id, file_id = link.split(",")
            self.assertIn(f"t-page-{page_id}", page.ids)
            self.assertIn(f"t-file-{file_id}", page.ids)
        self.assertCountEqual([t["aria-controls"] for t in page.tabs], [p["id"] for p in page.sections])
        self.assertCountEqual([p["aria-labelledby"] for p in page.sections], [t["id"] for t in page.tabs])
        self.assertEqual(page.paths, [])
        self.assertNotIn("@import", self.html)
        self.assertIn("default-src 'none'", self.html)
        script, = re.findall(r"<script>(.*?)</script>", self.html, re.S)
        script_hash = b64encode(sha256(script.encode()).digest()).decode()
        self.assertIn("script-src 'sha256-" + script_hash + "'", self.html)
        self.assertNotIn("fetch(", script)
        self.assertNotIn("<script>", raw("test", "</pre><script>alert()</script>"))

    def test_report_and_code(self):
        for text in ("без подключения к IDE", "worker.py", "runner/policy.py", "product/service.py",
                     "C1-worker-2", "C2", "C3", "delivery", "not_queued", self.report["revision"]):
            self.assertIn(text, self.html)
        for operation in self.data["executor"]:
            self.assertIn(operation["operation"], self.html)
        self.assertEqual(self.html.count('class="line hit"'), 4)
        self.assertEqual(self.html.count('class="pass"'), 9)

    def test_stale_outputs(self):
        for path, replacement in (("desk.json", dict(self.data, revision="other")),
                                  ("test/product.json", {"passed": True}),
                                  ("test/bundle/product/worker.py", "new code"),
                                  ("index.html", "different file")):
            file = self.root / path
            original = file.read_bytes()
            try:
                file.write_text(json.dumps(replacement), encoding="utf-8")
                with self.assertRaises(ValueError):
                    check(self.root)
            finally:
                file.write_bytes(original)
        self.assertEqual(check(self.root), self.report)
        with self.assertRaises(FileExistsError):
            build(self.root)
