"""Локальный прогон. Реальные OPA и Ollama проверяются отдельно через CLI."""
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from harness import read_spec, run
from pipeline import Profile, check, connect, execute, main

LOCAL = Profile(mcp=True, retrieve=True, memory=True)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)

    def test_components_feed_one_model_call(self):
        prompts = []
        hooks = replace(connect(LOCAL), model=lambda req: prompts.append(req) or "ok")
        result = run(hooks=hooks, work=self.work)
        self.assertEqual((result["status"], result["sends"]), ("ok", 1))
        prompt, = prompts
        self.assertIn(read_spec("B1"), prompt["text"])
        self.assertIn("[B1 harness/specs/B1.md", prompt["text"])
        self.assertNotIn("PRIVATE-15", prompt["text"])
        from units.m15.adapter import HINT
        self.assertIn("\nmemory\n" + HINT + "\n\n", prompt["text"])
        self.assertNotIn("без учёта регистра", prompt["text"])
        self.assertNotIn(read_spec("B2"), prompt["text"])
        log = Path(result["log"]).read_text(encoding="utf-8")
        rows = [json.loads(line) for line in log.splitlines()]
        self.assertEqual({row["trace_id"] for row in rows}, {prompt["trace_id"]})
        self.assertEqual([row["event"] for row in rows if row.get("size", 0) > 0],
                         ["retrieve", "memory", "send_started", "reply"])
        self.assertNotIn("Пустой q", log)
        self.assertNotIn("PRIVATE-15", log)

    def test_revocation_stops_actual_target(self):
        with patch("units.m09.adapter.read", wraps=read_spec) as read, \
                patch("harness.runtime.ollama") as model:
            for action, expected in (("read", 0), ("send", 1)):
                read.reset_mock()
                result = execute(LOCAL, revoke=action, live=True, work=self.work)
                self.assertEqual(result["reason"], action + "_policy")
                self.assertEqual(read.call_count, expected)
                model.assert_not_called()

    def test_default_check_is_offline(self):
        with patch("socket.socket", side_effect=AssertionError) as socket, \
                patch("subprocess.Popen", side_effect=AssertionError) as process, \
                patch("units.m15.adapter.experiment", side_effect=AssertionError) as bank, \
                redirect_stdout(StringIO()):
            self.assertEqual(main(["check"]), 0)
            for external in (socket, process, bank):
                external.assert_not_called()

    def test_memory_revocation_skips_lookup(self):
        with patch("units.m15.adapter.experiment") as lookup:
            profile = Profile(live_bank=True)
            result = execute(profile, revoke="memory", work=self.work)
            self.assertEqual(result["status"], "ok")
            lookup.assert_not_called()
            rows = map(json.loads, Path(result["log"]).read_text(encoding="utf-8").splitlines())
            self.assertEqual([r["size"] for r in rows if r["event"] == "memory"], [0])

    def test_live_bank_failure_blocks_final_generation(self):
        with patch("units.m15.adapter.experiment", side_effect=RuntimeError) as lookup, \
                patch("harness.runtime.ollama") as model:
            result = execute(Profile(live_bank=True), live=True, work=self.work)
            self.assertEqual((result["reason"], result["sends"]), ("memory_error", 0))
            lookup.assert_called_once_with(live_bank=True)
            model.assert_not_called()

    def test_mcp_failure_has_no_fallback(self):
        with patch("units.m09.adapter.read", side_effect=RuntimeError("test")):
            result = execute(LOCAL, work=self.work)
        self.assertEqual((result["reason"], result["sends"]), ("read_error", 0))

    def test_bad_revision_never_reaches_policy_or_tool(self):
        with patch("units.m09.adapter.read") as read, patch("units.m12.adapter.policy") as opa:
            result = execute(replace(LOCAL, opa=True), rev="B2", work=self.work)
            self.assertEqual(result["reason"], "wrong_revision")
            read.assert_not_called()
            opa.assert_not_called()

    def test_policy_must_allow_send_separately(self):
        with patch("units.m12.adapter.policy", side_effect=[True, False]) as opa:
            result = execute(replace(LOCAL, opa=True), work=self.work)
        self.assertEqual([call.args[0]["action"] for call in opa.call_args_list], ["read", "send"])
        self.assertIn("memory\n", opa.call_args_list[1].args[0]["text"])
        self.assertEqual((result["reason"], result["sends"]), ("send_policy", 0))

    def test_missing_student_work_is_observable(self):
        with patch("harness.start.rules.select", side_effect=NotImplementedError):
            result = execute(Profile(student=True), work=self.work)
        self.assertEqual(result["reason"], "student_rule_missing")
        with patch("units.m14.student.choose", return_value=[]):
            result = execute(Profile(student_retrieve=True), work=self.work)
        self.assertEqual((result["reason"], result["sends"]), ("retrieve_error", 0))

    def test_foreign_components_rejected_before_io(self):
        for name in ("mcp", "retrieve", "memory", "opa", "student_opa", "student_retrieve",
                     "live_bank", "student_memory"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                execute(Profile(**{name: True}), "C", work=self.work)
        self.assertFalse((self.work / "runs").exists())

    def test_a_single_stale_fragment_fails_the_check(self):
        def leaking_run(*args, **kwargs):
            if args == ("C",):
                hooks = kwargs["hooks"]

                def stale(req):
                    req["text"] += "B1"
                    return hooks.model(req)

                kwargs["hooks"] = replace(hooks, model=stale)
            return run(*args, **kwargs)

        with patch("pipeline.run", side_effect=leaking_run), redirect_stdout(StringIO()) as output:
            self.assertEqual(check(Profile()), 1)
        self.assertIn("FAIL Вход C", output.getvalue())

    def test_clean_transition_in_same_process(self):
        with redirect_stdout(StringIO()) as output:
            status = check(LOCAL)
        self.assertEqual(status, 0, output.getvalue())
        self.assertIn("OK C1 complete 1 1", output.getvalue())


if __name__ == "__main__":
    unittest.main()
