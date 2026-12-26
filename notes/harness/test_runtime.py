"""Behavioural tests. Capture actions on the receiving side."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import Hooks, decision, read_spec, run, spec_path
from .runtime import ROOT, config


class HarnessTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.seen = []
        self.sent = []

    def attempt(self, *, read=read_spec, **options):
        def receive(rev):
            self.seen.append(rev)
            return read(rev)

        def reply(req):
            self.sent.append(req)
            return "Проверка"

        adapters = {key: options.pop(key) for key in ("policy", "retrieve", "memory", "review")
                    if key in options}
        return run(work=self.work, hooks=Hooks(read=receive, model=reply, **adapters), **options)

    def test_feature_reuse(self):
        for feature in ("A", "B", "C"):
            report = run(feature, work=self.work)
            self.assertEqual("ok", report["status"])
            self.assertEqual(feature, report["feature_trace_id"])
            self.assertEqual(decision(feature)["source"], report["source"])
            self.assertEqual(spec_path(report["spec_rev"]).name, Path(report["source"]).name)
            case = config("cases.json")[feature]
            self.assertEqual(report["answer"], case["reply"])
            skill = (ROOT / config("profiles.json")["auto"]["skill"]).read_text(encoding="utf-8")
            source = f"Источник {report['source']}\n{read_spec(report['spec_rev'])}"
            self.attempt(feature=feature)
            self.assertEqual(self.sent[-1]["text"], "\n\n".join((skill, source, case["question"])))

    def test_explicit_question_is_part_of_the_approved_packet(self):
        reviewed = []

        def policy(req):
            if req["action"] == "send":
                reviewed.append(req.copy())
            return True

        task = "Выбери различающий запрос и спрогнозируй ответ по коду."
        result = self.attempt(question=task, policy=policy, retrieve=lambda _: "Код",
                              memory=lambda _: "Обоснование")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(self.seen, ["B1"])
        self.assertEqual(reviewed, self.sent)
        prompt = self.sent[0]["text"]
        self.assertEqual(prompt.count(read_spec("B1")), 1)
        self.assertNotIn(config("cases.json")["B"]["question"], prompt)
        self.assertTrue(prompt.endswith("retrieve\nКод\n\nmemory\nОбоснование\n\n" + task))
        log = Path(result["log"]).read_text(encoding="utf-8")
        self.assertNotIn(task, log)
        sent = [row for row in map(json.loads, log.splitlines()) if row["event"] == "send_started"]
        self.assertEqual([row["sha256"] for row in sent], [sha256(prompt.encode()).hexdigest()])

    def test_explicit_question_cannot_bypass_guards(self):
        task = "Оцени работу контроллера"
        self.assertEqual(self.attempt(question=task, policy=lambda req: task not in req["text"])["reason"],
                         "send_policy")
        self.assertEqual(self.attempt(question=task, read=lambda _: read_spec("B2"))["reason"],
                         "content_mismatch")
        self.assertEqual(self.attempt(question=task, proposals=["B2"])["reason"], "wrong_revision")
        self.assertEqual(self.sent, [])
        for invalid in ("", " ", False, ["текст"]):
            with self.assertRaises(ValueError):
                self.attempt(question=invalid)
        with self.assertRaises(ValueError):
            run(work=self.work, question=task)

    def test_manual_auto_rollback(self):
        for profile in ("manual", "auto", "manual", "auto"):
            result = self.attempt(profile=profile)
            self.assertEqual(int(profile == "manual"), result["manual_choices"])
            self.assertEqual("ok", result["status"])
            self.assertIn(read_spec("B1"), self.sent[-1]["text"])
        self.assertEqual(["B1"] * 4, self.seen)
        self.assertEqual(4, len(self.sent))

    def test_unapproved_or_no_proposal(self):
        for proposals in ([], ["B2"], ["not-a-revision"]):
            self.assertEqual("denied", self.attempt(proposals=proposals)["status"])
        self.assertEqual([], self.seen)
        self.assertEqual([], self.sent)

    def test_budget_and_duplicate(self):
        for n, reason in [(0, "budget"), (1, "budget"), (2, "repeat")]:
            self.seen.clear()
            result = self.attempt(proposals=["B1", "B1"], budget=n)
            self.assertEqual(reason, result["reason"])
            self.assertEqual(["B1"] if n else [], self.seen)
        self.assertEqual([], self.sent)

    def test_substitution(self):
        rejected = self.attempt(read=lambda _: read_spec("B2"))
        self.assertEqual("content_mismatch", rejected["reason"])
        self.assertEqual(["B1"], self.seen)
        self.assertEqual([], self.sent)

    def test_policy_separates_read_and_send(self):
        self.assertEqual("read_policy", self.attempt(policy=lambda req: False)["reason"])
        self.assertEqual([], self.seen)
        result = self.attempt(policy=lambda req: "PRIVATE" not in req["text"],
                              memory=lambda req: "PRIVATE")
        self.assertEqual("send_policy", result["reason"])
        self.assertEqual(["B1"], self.seen)
        self.assertEqual([], self.sent)

    def test_fail_closed_and_no_retry(self):
        self.assertEqual("read_policy", self.attempt(policy=lambda req: "yes")["reason"])

        def outage(_):
            raise TimeoutError("SENSITIVE-EXAMPLE")

        x = self.attempt(policy=outage)
        self.assertEqual("error", x["status"])
        self.assertEqual([], self.seen)
        y = self.attempt(read=outage)
        self.assertEqual("read_error", y["reason"])
        self.assertEqual(["B1"], self.seen)
        self.assertNotIn("SENSITIVE-EXAMPLE", Path(y["log"]).read_text(encoding="utf-8"))
        self.assertEqual([], self.sent)

    def test_context_and_review(self):
        result = self.attempt(retrieve=lambda req: "Код", memory=lambda req: "Приём",
                              review=lambda report: False)
        self.assertIn("Код", self.sent[0]["text"])
        self.assertIn("Приём", self.sent[0]["text"])
        self.assertNotIn("Приём", Path(result["log"]).read_text(encoding="utf-8"))
        self.assertEqual("review", result["reason"])
        self.assertEqual("denied", result["status"])

    def test_immutable_policy_payload(self):
        def replace(req):
            req["text"] = "подмена"
            return True

        self.attempt(policy=replace)
        self.assertIn(read_spec("B1"), self.sent[0]["text"])

    def test_identity_across_attempts(self):
        a = self.attempt(task_id="review-B")
        b = self.attempt(task_id="review-B")
        self.assertEqual(a["task_id"], b["task_id"])
        self.assertNotEqual(a["run_id"], b["run_id"])
        self.assertNotEqual(a["trace_id"], b["trace_id"])
        events = [json.loads(row) for row in Path(a["log"]).read_text(encoding="utf-8").splitlines()]
        self.assertTrue(all(row["run_id"] == a["run_id"] for row in events))
        self.assertEqual(len(events), len(set(row["span_id"] for row in events)))
        self.assertEqual("finish", events[-1]["event"])

    def test_live_route(self):
        with patch("harness.runtime.ollama", return_value="ответ") as mock:
            self.assertEqual("denied", run(work=self.work, live=True, recipient="other")["status"])
            mock.assert_not_called()
            self.assertEqual("ответ", run(work=self.work, live=True)["answer"])
            mock.assert_called_once()

    def test_invalid_budget(self):
        for invalid in (-1, 0.5, True):
            with self.assertRaises(ValueError):
                run(work=self.work, budget=invalid)
