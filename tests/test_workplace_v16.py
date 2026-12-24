"""M03. Synthetic session records and Git output, no editor or student code."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "lab"), *sys.path]):
    import check
    from checks.early import probes


class Workplace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.state = self.project / "state"
        self.ctx = check.Context(self.project, self.state, {})
        self.file = self.project / "var/workplace.json"
        self.file.parent.mkdir()
        base, commit = "a" * 40, "b" * 40
        self.diff = ("diff", base, commit, "--", "m03.py")
        self.history = [("merge-base", "--is-ancestor", base, commit),
                        ("merge-base", "--is-ancestor", commit, "HEAD")]
        self.fresh = [("diff", commit, "HEAD", "--", "m03.py"),
                      ("diff", commit, "--", "m03.py")]
        self.output = dict.fromkeys(self.history + self.fresh, b"")
        self.output[self.diff] = b"+filter\r\n"
        sources = {}
        for path in ("m03.py", "app/queue.py", "README.md"):
            raw = path.encode() + b"\r\n"
            self.output["show", base + ":" + path] = raw
            sources[path] = sha256(raw).hexdigest()
        self.data = dict(product="Редактор А", version="1.2", method="native", session="local-17",
                         question="Как выбрать ветку?", proposal="Проверить branch", base=base,
                         commit=commit, sources=sources, diff_sha256=sha256(self.output[self.diff]).hexdigest())
        git = patch.object(subprocess, "run", side_effect=self.git)
        git.start()
        self.addCleanup(git.stop)

    def git(self, args, *, text, **kwargs):
        self.assertEqual(args[0], "git")
        result = self.output[tuple(args[1:])]
        if result is None:
            return subprocess.CompletedProcess(args, 1, "", "unrelated")
        value = result.decode().replace("\r\n", "\n") if text else result
        return subprocess.CompletedProcess(args, 0, value, value[:0])

    def record(self, **changes):
        self.file.write_text(json.dumps(dict(self.data, **changes)), encoding="utf-8")
        return probes.workplace(self.ctx)

    def test_native_session_is_manual_for_each_client(self):
        for product in ("Редактор А", "Редактор Б"):
            observed = self.record(product=product)
            self.assertEqual((observed["status"], observed["method"]), ("manual", "native"))
            self.assertEqual((observed["product"], observed["version"]), (product, "1.2"))
            self.assertEqual(observed["proof"], self.data["diff_sha256"])
            self.assertEqual(observed["session_sha256"], sha256(self.file.read_bytes()).hexdigest())
            for key in ("question", "proposal", "session"):
                self.assertNotIn(key, observed)

    def test_absent_invalid_and_copied_sessions(self):
        self.assertEqual(probes.workplace(self.ctx)["status"], "missing")
        self.file.write_text("{", encoding="utf-8")
        self.assertEqual(probes.workplace(self.ctx)["status"], "missing")
        for key in ("product", "version", "question", "proposal", "session"):
            with self.subTest(field=key):
                self.assertEqual(self.record(**{key: " "})["status"], "missing")
        for change in (dict(method="terminal"), dict(product="IDE"), dict(version=0),
                       dict(commit="123"), dict(base="HEAD"), dict(diff_sha256="0" * 64),
                       dict(sources={}), dict(sources=dict(self.data["sources"], extra="0"))):
            with self.subTest(change=change):
                self.assertEqual(self.record(**change)["status"], "missing")
        for path in self.data["sources"]:
            sources = dict(self.data["sources"], **{path: "0" * 64})
            self.assertEqual(self.record(sources=sources)["status"], "missing")

    def test_unrelated_or_stale_commit_and_empty_diff(self):
        for command in self.history + self.fresh:
            with self.subTest(command=command), patch.dict(
                self.output, {command: None if command in self.history else b"changed"}
            ):
                self.assertEqual(self.record()["status"], "missing")
        self.output[self.diff] = b""
        self.assertEqual(self.record(diff_sha256=sha256(b"").hexdigest())["status"], "missing")

    def test_report_rechecks_the_optional_record_only(self):
        observed = self.record(product="Редактор <А>")
        records = {3: dict(components=dict(IDE="manual", Ollama="replay", Terminal="local", Git="local"),
                           observed=dict(ide=observed)),
                   16: dict(components=dict(Orca="manual"), observed=dict(orca=dict(version="2")))}
        active = {3: self.state, 16: self.state}
        why = dict.fromkeys(range(24), "нет попытки")
        with patch.object(check, "folder", return_value=self.state), \
                patch.object(check, "actual", return_value=(active, why, records)):
            html = check.report(self.project)
            self.assertIn("Редактор &lt;А&gt; 1.2", html.read_text())
            original = check.read(html.with_suffix(".json"))
            self.assertEqual(original["products"]["IDE"]["observation"], observed)
            self.record(product="Редактор <А>", session="local-18")
            check.report(self.project)
            changed = check.read(html.with_suffix(".json"))
            self.assertNotIn("Редактор", html.read_text())
            self.assertFalse(changed["products"]["IDE"]["current"])
            self.assertEqual(changed["modules"][3]["components"]["IDE"], "missing")
            self.assertEqual(changed["products"]["Orca"], original["products"]["Orca"])
            self.assertEqual(changed["current"], [3, 16])
            self.assertEqual(changed["required"], original["required"])


if __name__ == "__main__":
    unittest.main()
