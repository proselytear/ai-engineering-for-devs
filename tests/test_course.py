"""Проверки из корня курса. M01_LIVE=1 добавляет два запуска Orders."""

import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules/m01"
sys.path.insert(0, str(ROOT))

import course
from evals.m01 import differences
from harness import attempt, live


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


class CourseCLI(unittest.TestCase):
    def setUp(self):
        # Даже при ошибке проверки не трогаем настоящие попытки ученика.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runs = Path(temp.name) / ".runs"
        runs = patch.object(attempt, "RUNS", self.runs)
        runs.start()
        self.addCleanup(runs.stop)

    def cli(self, *args, expected=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = course.main(list(args))
            except SystemExit as exc:
                code = exc.code
        text = out.getvalue() + err.getvalue()
        self.assertEqual(code, expected, f"{args}\n{text}")
        return text

    def begin(self, *args):
        output = self.cli(*args)
        match = re.search(r"^ID ([0-9a-f]{12})$", output, re.MULTILINE)
        self.assertIsNotNone(match, output)
        run = self.runs / match[1]
        card = read_json(run / "attempt.json")
        self.assertEqual(card["id"], run.name)
        self.assertEqual(card["task"], "m01")
        self.assertEqual(card["version"], read_json(ROOT / "course/catalog.yml")["modules"][0]["version"])
        self.assertRegex(card["sourceSha256"], r"^[0-9a-f]{64}$")
        self.assertIn(card["sourceSha256"], output)
        self.assertIn(f"check m01 {run.name}", output)
        return run

    def replay(self):
        return self.begin("replay", "m01", "A")

    def test_replay_preserves_input_and_student_notes(self):
        with patch.object(live, "run", side_effect=AssertionError("replay запустил Orders")):
            run = self.replay()
        card = read_json(run / "attempt.json")
        self.assertEqual((card["mode"], card["scenario"]), ("replay", "lost-response"))
        self.assertEqual(card["input"]["body"], {"sku": "BOOK", "quantity": 2})
        source = MODULE / "data/lost-response"
        self.assertEqual(card["answer"], (source / "agent-A.txt").read_text(encoding="utf-8").strip())
        self.assertEqual(set(card["files"]), {"before.json", "client.jsonl", "server.jsonl", "orders.json"})
        for name, digest in card["files"].items():
            data = (run / name).read_bytes()
            self.assertEqual(data, (source / name).read_bytes())
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
        card.update(forecast="Пока не знаю", observations=["client.jsonl, строка 1"],
                    hypotheses=["версия 1", "версия 2"], question="Повтор?", verdict="Черновик")
        write_json(run / "attempt.json", card)
        self.assertIn("PASS", self.cli("check", "m01", run.name))
        report = read_json(run / "report.json")
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["actual"], {"orders": [41, 42], "client": ["timeout", 201]})
        self.assertEqual(report["expected"], report["actual"])
        self.assertEqual(report["before"], [])
        self.assertEqual(report["after"], read_json(run / "orders.json"))
        self.assertEqual(report["differences"], [])
        self.assertEqual(report["checkSha256"], card["sourceSha256"])
        second = self.replay()
        self.assertNotEqual(run, second)
        self.cli("stop", "m01", run.name)
        self.assertEqual(read_json(run / "closed.json"), {"closed": True, "id": run.name})
        self.assertFalse((second / "closed.json").exists())
        self.assertEqual(read_json(run / "attempt.json"), card)
        self.assertEqual(read_json(run / "report.json"), report)

    def test_changed_observation_reports_first_difference(self):
        run = self.replay()
        path = run / "client.jsonl"
        rows = path.read_text(encoding="utf-8").splitlines()
        rows[0] = json.dumps({**json.loads(rows[0]), "result": 201})
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        output = self.cli("check", "m01", run.name, expected=1)
        report = read_json(run / "report.json")
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["actual"]["client"], [201, 201])
        self.assertEqual(report["expected"]["client"], ["timeout", 201])
        diff, = report["differences"]
        self.assertIn("client.jsonl", diff["source"])
        self.assertIn(diff["source"], output)
        self.assertEqual((diff["field"], diff["expected"], diff["actual"]), ("result", "timeout", 201))

    def test_missing_order_fails_even_when_client_received_confirmation(self):
        run = self.replay()
        orders = run / "orders.json"
        write_json(orders, read_json(orders)[:1])
        self.cli("check", "m01", run.name, expected=1)
        report = read_json(run / "report.json")
        self.assertEqual(report["actual"]["orders"], [41])
        self.assertEqual(report["differences"][0]["source"], "orders.json")

    def test_orders_can_match_while_delivery_differs(self):
        examples = {}
        for scenario in ("lost-response", "two-purchases"):
            directory = MODULE / "data" / scenario
            facts = {Path(name).stem: attempt.read(directory / name) for name in attempt.FILES}
            self.assertEqual(list(differences(scenario, facts)), [])
            examples[scenario] = facts
        incident, control = examples["lost-response"], examples["two-purchases"]
        for field in ("before", "server", "orders"):
            self.assertEqual(incident[field], control[field])
        self.assertEqual(incident["client"][0]["result"], "timeout")
        self.assertEqual(control["client"][0]["orderId"], 41)
        self.assertEqual(incident["client"][1], control["client"][1])
        mismatch = list(differences("lost-response", control))
        self.assertTrue(mismatch)
        self.assertTrue(all(d["source"].startswith("client.jsonl") for d in mismatch))

    def test_missing_or_unreadable_input_replaces_old_pass_with_error(self):
        for name, invalid in (("orders.json", "{}"), ("client.jsonl", "{"),
                              ("server.jsonl", "null\n"), ("before.json", None)):
            with self.subTest(name=name):
                run = self.replay()
                self.cli("check", "m01", run.name)
                path = run / name
                if invalid is None:
                    path.unlink()
                else:
                    path.write_text(invalid, encoding="utf-8")
                self.cli("check", "m01", run.name, expected=2)
                report = read_json(run / "report.json")
                self.assertEqual(report["status"], "ERROR")
                self.assertTrue(report["reason"])

    def test_foreign_card_and_unknown_scenario_are_rejected(self):
        for field in ("version", "task", "id", "scenario"):
            with self.subTest(field=field):
                run = self.replay()
                path = run / "attempt.json"
                write_json(path, {**read_json(path), field: "unknown"})
                self.cli("check", "m01", run.name, expected=2)
                self.assertEqual(read_json(run / "report.json")["status"], "ERROR")

    def test_bad_arguments_do_not_start_a_run(self):
        for args in (("replay", "m01", "B"), ("start", "m01", "--scenario", "bad"),
                     ("start", "m03"), ("start", "m02", "--scenario", "two-purchases"),
                     ("check", "m01", "abcdef012345"), ("stop", "m01", "..")):
            with self.subTest(args=args):
                self.cli(*args, expected=2)
        self.assertFalse(self.runs.exists())
        self.assertFalse((self.runs.parent / "closed.json").exists())

    def test_m01_does_not_replace_a_report_or_close_an_attempt_of_m02(self):
        run = self.runs / "abcdef012345"
        run.mkdir(parents=True)
        write_json(run / "attempt.json", {"task": "m02", "id": run.name})
        write_json(run / "report.json", {"task": "m02"})
        for action in ("stop", "check"):
            self.cli(action, "m01", run.name, expected=2)
        self.assertFalse((run / "closed.json").exists())
        self.assertEqual(read_json(run / "report.json"), {"task": "m02"})

    def test_doctor_without_java_points_to_manual_exercise(self):
        with patch.object(sys, "version_info", (3, 11, 0)), patch.object(live, "_java_homes", return_value=[]):
            output = self.cli("doctor", "m01", expected=2)
        self.assertIn("JDK 21", output)
        self.assertIn("modules/m01/check.md", output)
        self.assertFalse(self.runs.exists())

    @unittest.skipUnless(os.environ.get("M01_LIVE") == "1", "Для запуска Orders задайте M01_LIVE=1")
    def test_live_scenarios_match_recordings(self):
        self.cli("doctor", "m01")
        for scenario in ("lost-response", "two-purchases"):
            with self.subTest(scenario=scenario):
                args = [] if scenario == "lost-response" else ["--scenario", scenario]
                run = self.begin("start", "m01", *args)
                card = read_json(run / "attempt.json")
                self.assertEqual((card["mode"], card["scenario"]), ("start", scenario))
                for name in card["files"]:
                    recorded = MODULE / "data" / scenario / name
                    self.assertEqual(attempt.read(run / name), attempt.read(recorded), name)
                self.cli("check", "m01", run.name)
                self.assertEqual(read_json(run / "report.json")["status"], "PASS")
                self.cli("stop", "m01", run.name)


class CourseMaterials(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modules = read_json(ROOT / "course/catalog.yml")["modules"]
        cls.questions = read_json(ROOT / "course/questions.json")
        cls.answers = read_json(ROOT / "course/answers.json")

    def test_catalog_structure_and_question_links(self):
        ids = [f"m{n:02}" for n in range(1, 29)]
        self.assertEqual([m["id"] for m in self.modules], ids)
        self.assertEqual([m["previous"] for m in self.modules], [None, *ids[:-1]])
        lessons = [lesson for m in self.modules for lesson in m["lessons"]]
        self.assertEqual(len(lessons), 192)
        self.assertEqual(len({lesson["id"] for lesson in lessons}), 192)
        self.assertEqual(len({lesson["source"] for lesson in lessons}), 192)
        self.assertEqual(Counter(l["kind"] for l in lessons),
                         {"Лекция": 136, "Практикум": 26, "Этап проекта": 2, "Самопроверка": 28})
        for module in self.modules:
            rows = module["lessons"]
            self.assertEqual([r["position"] for r in rows], list(range(1, len(rows) + 1)))
            self.assertEqual(rows[-1]["id"], module["id"] + "-check")
            self.assertEqual(len(rows[-1]["questions"]), 2)
        refs = [(qid, l["id"]) for l in lessons for qid in l["questions"]]
        self.assertEqual(len(refs), 56)
        self.assertEqual(len({qid for qid, _ in refs}), 56)
        self.assertCountEqual(refs, [(q["id"], q["lesson"]) for q in self.questions])
        self.assertCountEqual([qid for qid, _ in refs], [a["id"] for a in self.answers])
        answers = {a["id"]: a for a in self.answers}
        for q in self.questions:
            self.assertEqual(len(q["options"]), 3)
            self.assertEqual(len(set(q["options"])), 3)
            self.assertIn(answers[q["id"]]["answer"], q["options"])
            self.assertTrue(answers[q["id"]]["why"].strip())

    def test_ready_lesson_titles_match_the_catalog(self):
        self.assertEqual(self.modules[0]["status"], "ready")
        for module in self.modules:
            if module["status"] != "ready":
                continue
            for lesson in module["lessons"]:
                with self.subTest(lesson=lesson["id"]):
                    text = (ROOT / lesson["source"]).read_text(encoding="utf-8")
                    self.assertEqual(re.findall(r"^# (.+)$", text, re.MULTILINE), [lesson["title"]])

    def test_m01_keys_and_visible_options(self):
        check = (MODULE / "check.md").read_text(encoding="utf-8")
        review = (MODULE / "review.md").read_text(encoding="utf-8")
        for number, expected in enumerate(("А", "Б"), 1):
            qid = f"m01-q{number:02}"
            q = next(q for q in self.questions if q["id"] == qid)
            a = next(a for a in self.answers if a["id"] == qid)
            options = "\n".join(f"- {k}. {v}" for k, v in zip("АБВ", q["options"]))
            self.assertIn(q["question"] + "\n\n" + options, check)
            self.assertEqual(a["answer"], q["options"]["АБВ".index(expected)])
            self.assertIn(f"{number}. {expected}. {a['answer']}", review)
            self.assertIn(a["why"], review)
            self.assertNotIn(a["why"], check)

    def test_relative_links_in_learning_materials(self):
        pages = list(ROOT.glob("*.md"))
        for directory in ("modules", "harness", "orders"):
            pages.extend((ROOT / directory).rglob("*.md"))
        for page in pages:
            text = page.read_text(encoding="utf-8")
            prose = re.sub(r"^```.*?^```\s*$", "", text, flags=re.MULTILINE | re.DOTALL)
            for url in re.findall(r"\]\(([^)\s]+)\)", prose):
                link = urlsplit(url)
                if link.scheme or link.netloc or not link.path:
                    continue
                with self.subTest(page=page.relative_to(ROOT), link=url):
                    target = (page.parent / unquote(link.path)).resolve()
                    self.assertTrue(target.is_relative_to(ROOT))
                    self.assertTrue(target.exists(), f"Нет цели ссылки {url}")


if __name__ == "__main__":
    unittest.main()
