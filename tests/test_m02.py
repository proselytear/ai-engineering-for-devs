"""Проверки М02 на записях курса. Рабочие папки участника не затрагиваются."""

import copy
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.m02 import classify, decode, index_evidence, validate_schema
from harness import m02


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class Rules(unittest.TestCase):
    def setUp(self):
        data = m02.MODULE / "data"
        self.schema = decode((m02.MODULE / "response.schema.json").read_bytes())
        self.rows = decode((data / "evidence.json").read_bytes())
        self.evidence = index_evidence(self.rows)
        self.answer = decode((data / "C.json").read_bytes())

    def grade(self, answer):
        raw = json.dumps(answer, ensure_ascii=False).encode()
        return classify(raw, self.schema, self.evidence)

    def test_strict_json(self):
        for raw in (b'{', b'{}{}', b'\xff', b'{"a":1,"a":2}', b'{"a":{"x":1,"\\u0078":2}}',
                    b'NaN', b'Infinity', b'-Infinity', b'1e400', b'"\\ud800"'):
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    decode(raw)
                self.assertEqual(classify(raw, self.schema, self.evidence)["status"], "SCHEMA_ERROR")

    def test_invalid_values_do_not_reach_reference_checks(self):
        invalid = {
            "claim": ["", " \t", 41, True, None, {}],
            "evidenceIds": [[], "L2", [2], [True], [[]], ["L2", "L2"], ["L0"], ["L2\n"], ["L02"]],
            "unknowns": [None, [""], [1], ["x", "x"], [{}]],
            "nextStep": ["CHECK_PAYMENT", "refund", False],
            "extra": ["unexpected"],
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    result = self.grade({**self.answer, field: value})
                    self.assertEqual(result["status"], "SCHEMA_ERROR")
                    self.assertEqual(result["references"], "SKIPPED")
                    self.assertIn(field, " ".join(result["issues"]))

    def test_unknown_reference_and_existing_unrelated_reference(self):
        absent = self.grade({**self.answer, "evidenceIds": ["L2", "L999"]})
        self.assertEqual(absent["status"], "REFERENCE_ERROR")
        self.assertEqual(absent["schema"], "PASS")
        self.assertIn("L999", absent["issues"][0])
        wrong_order = self.grade({**self.answer, "evidenceIds": ["L7"]})
        self.assertEqual(wrong_order["status"], "REVIEW")
        self.assertEqual(wrong_order["sources"], [self.evidence["L7"]])

    def test_schema_drives_the_result(self):
        self.schema["properties"]["nextStep"]["enum"] = ["no_action"]
        self.assertEqual(self.grade(self.answer)["status"], "SCHEMA_ERROR")
        changed = {**self.answer, "nextStep": "no_action", "unknowns": []}
        self.assertEqual(self.grade(changed)["status"], "REVIEW")

    def test_unknown_or_malformed_rules_are_not_ignored(self):
        for path, key, value in [
            ((), "allOf", []), ((), "additionalProperties", 0), ((), "required", ["claim", "claim"]),
            (("properties", "claim"), "minLength", True),
            (("properties", "unknowns"), "minItems", 1.0),
            (("properties", "unknowns"), "uniqueItems", 1),
            (("properties", "unknowns", "items"), "maxLength", 5),
            (("properties", "nextStep"), "enum", [True, "no_action"]),
            (("properties", "evidenceIds", "items"), "pattern", ".+"),
        ]:
            with self.subTest(path=path, key=key), self.assertRaises(ValueError):
                schema = copy.deepcopy(self.schema)
                rule = schema
                for field in path:
                    rule = rule[field]
                rule[key] = value
                validate_schema(schema)

    def test_duplicate_source_ids_are_ambiguous(self):
        with self.assertRaises(ValueError):
            index_evidence(self.rows + [self.rows[0]])


class Practice(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        runs = patch.object(m02, "RUNS", self.base / ".runs")
        runs.start()
        self.addCleanup(runs.stop)

    def cli(self, action, *, record=None, run_id=None, code=0):
        options = SimpleNamespace(action=action, module="m02", record=record, id=run_id)
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            actual = m02.main(options)
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def begin(self, name=None):
        output = self.cli("start" if name is None else "replay", record=name)
        run_id = re.search(r"^ID ([0-9a-f]{12})$", output, re.MULTILINE).group(1)
        return m02.RUNS / run_id

    def test_one_run_three_responses_and_identical_reports(self):
        run = self.begin()
        card = decode((run / "attempt.json").read_bytes())
        self.assertEqual(card["version"], "m02-v1.0.0")
        self.assertEqual(card["sourceSha256"], m02.revision())
        for name, sha in card["files"].items():
            self.assertEqual(sha, hashlib.sha256((run / name).read_bytes()).hexdigest())
        reports = []
        for _ in range(3):
            self.cli("check", run_id=run.name, code=1)
            reports.append((run / "report.json").read_bytes())
        self.assertEqual(len(set(reports)), 1)
        rows = decode(reports[0])["results"]
        self.assertEqual([rows[n]["status"] for n in "ABC"], ["SCHEMA_ERROR", "REVIEW", "REVIEW"])
        self.assertIn("unknowns", rows["A"]["issues"][0])
        self.assertIsNone(rows["B"]["manual"])
        self.assertIsNone(rows["C"]["manual"])

    def test_replay_is_a_new_copy_and_decision_is_separate(self):
        first, second = self.begin("B"), self.begin("B")
        self.assertNotEqual(first, second)
        self.assertFalse((first / "C.json").exists())
        card = decode((first / "attempt.json").read_bytes())
        decision = {"decision": "unsupported", "reason": "В L2 и L3 нет сведений о платеже."}
        card["reviews"]["B"] = decision
        write(first / "attempt.json", card)
        self.cli("check", run_id=first.name)
        row = decode((first / "report.json").read_bytes())["results"]["B"]
        self.assertEqual(row["manual"], decision)
        self.assertEqual(row["status"], "REVIEW")
        self.cli("stop", run_id=first.name)
        self.assertTrue((first / "closed.json").is_file())
        self.assertEqual(decode((first / "attempt.json").read_bytes()), card)
        self.assertFalse((second / "closed.json").exists())

    def test_decision_cannot_silently_follow_an_edited_answer(self):
        run = self.begin("C")
        card = decode((run / "attempt.json").read_bytes())
        card["reviews"]["C"] = {"decision": "supported", "reason": "Сопоставил заказ с L2."}
        write(run / "attempt.json", card)
        self.cli("check", run_id=run.name)
        answer = decode((run / "C.json").read_bytes())
        write(run / "C.json", {**answer, "evidenceIds": ["L7"]})
        self.assertIn("изменён", self.cli("check", run_id=run.name, code=2))
        self.assertEqual(decode((run / "attempt.json").read_bytes()), card)
        card["reviews"]["C"] = {"decision": "", "reason": ""}
        write(run / "attempt.json", card)
        self.cli("check", run_id=run.name)
        refreshed = decode((run / "attempt.json").read_bytes())
        self.assertNotEqual(refreshed["reviewSha256"], card["reviewSha256"])
        self.assertEqual(refreshed["files"], card["files"])
        report = decode((run / "report.json").read_bytes())["results"]["C"]
        self.assertEqual(report["responseSha256"], refreshed["reviewSha256"]["C"])
        self.assertIsNone(report["manual"])

    def test_decision_needs_a_reason(self):
        run = self.begin("C")
        card = decode((run / "attempt.json").read_bytes())
        for decision, reason in [("supported", " "), ("unknown", "почему"), ("", "текст"), (1, True)]:
            card["reviews"]["C"] = {"decision": decision, "reason": reason}
            write(run / "attempt.json", card)
            self.cli("check", run_id=run.name, code=2)

    def test_edited_answer_is_checked_by_content(self):
        run = self.begin("A")
        valid = decode((m02.MODULE / "data/C.json").read_bytes())
        write(run / "A.json", {**valid, "evidenceIds": ["L999"]})
        self.assertIn("A REFERENCE_ERROR", self.cli("check", run_id=run.name, code=1))
        write(run / "A.json", valid)
        self.assertIn("A REVIEW", self.cli("check", run_id=run.name))
        write(run / "evidence.json", [])
        self.cli("check", run_id=run.name, code=2)

    def test_invalid_paths_and_another_module(self):
        self.cli("replay", record="../A", code=2)
        for name in ("..", "../abcdef123456", "/outside", "", "AAAAAAAAAAAA"):
            self.cli("check", run_id=name, code=2)
        run = self.begin("C")
        card = decode((run / "attempt.json").read_bytes())
        write(run / "attempt.json", {**card, "records": ["../C"]})
        self.cli("check", run_id=run.name, code=2)
        write(run / "attempt.json", {**card, "task": "m01"})
        self.cli("stop", run_id=run.name, code=2)
        self.assertFalse((run / "closed.json").exists())

    def test_invalid_card_is_an_error_not_an_answer_classification(self):
        run = self.begin("A")
        original = decode((run / "attempt.json").read_bytes())
        for key in ("id", "task", "version", "sourceSha256", "files", "reviews", "reviewSha256"):
            with self.subTest(key=key):
                write(run / "attempt.json", {**original, key: False})
                self.cli("check", run_id=run.name, code=2)

    def test_cli_from_minimal_module_without_m01_or_installed_packages(self):
        required = ["course.py", "harness/m02.py", "evals/m02.py", "modules/m02/response.schema.json"]
        required += [f"modules/m02/data/{name}.json" for name in ("A", "B", "C", "evidence")]
        for name in required:
            target = self.base / name
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(m02.ROOT / name, target)

        def command(*args):
            run = subprocess.run(
                [sys.executable, "-B", "-S", "course.py", *args], cwd=self.base,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            return run.stdout

        output = command("replay", "m02", "C")
        run_id = re.search(r"^ID ([0-9a-f]{12})$", output, re.MULTILINE).group(1)
        self.assertIn("C REVIEW", command("check", "m02", run_id))
        command("stop", "m02", run_id)

    def test_symlinks_cannot_read_or_overwrite_an_external_file(self):
        run = self.begin("B")
        outside = self.base / "untouched"
        outside.write_bytes(b"{}")
        try:
            (run / "report.json").symlink_to(outside)
        except (NotImplementedError, OSError):
            self.skipTest("Создание символьной ссылки недоступно")
        self.cli("check", run_id=run.name, code=2)
        self.assertEqual(outside.read_bytes(), b"{}")
        (run / "report.json").unlink()
        (run / "B.json").unlink()
        (run / "B.json").symlink_to(outside)
        self.cli("check", run_id=run.name, code=2)
        self.assertEqual(outside.read_bytes(), b"{}")
