from multiprocessing import get_context
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from product import Lab
from runner import Harness, config, confirmation, recording
from runner.journal import inspect_task

READ = {"tool": "read", "path": "input.txt"}
WRITE = {"tool": "write", "path": "result.txt", "text": "изменение"}
CANCEL = {"tool": "ci.cancel", "run": "run-42", "key": "cancel-7"}


def send(root, actor, ready):
    h = Harness(root, settings=config(limit=1))
    ready.wait(timeout=10)
    h.call(READ, actor=actor, lose_reply=True)


def crash(root):
    h = Harness(root, settings=config(limit=1))
    with patch.object(h._journal, "receive", side_effect=lambda *args: os._exit(12)):
        h.call(READ)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_race_and_recover(self):
        h = Harness(self.root, settings=config(limit=1))
        (h.workspace / "input.txt").write_text("ok", encoding="utf-8")
        ctx = get_context("spawn")
        barrier = ctx.Barrier(2)
        workers = [ctx.Process(target=send, args=(self.root, actor, barrier)) for actor in ("a", "b")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=20)
            self.assertEqual(worker.exitcode, 0)
        restored = Harness(self.root, settings=config(limit=1))
        self.assertCountEqual([e["status"] for e in restored.trace()], ["denied", "unknown"])
        lost, = [e for e in restored.trace() if e["status"] == "unknown"]
        self.assertIsNone(lost["result"])
        self.assertEqual(restored.lookup(lost["operation"])["executor"]["result"]["text"], "ok")
        self.assertEqual(restored.call(READ, actor="c")["reason"], "budget_exhausted")
        self.assertEqual(len(restored.effects()), 1)
        self.assertEqual(restored.remaining(), 0)
        with self.assertRaises(ValueError):
            Harness(self.root, settings=config(limit=100))

    def test_crash_between_reservation_and_delivery(self):
        worker = get_context("spawn").Process(target=crash, args=(self.root,))
        worker.start()
        worker.join(timeout=20)
        self.assertEqual(worker.exitcode, 12)
        restored = Harness(self.root, settings=config(limit=1))
        self.assertEqual(restored.trace()[0]["reason"], "reserved")
        self.assertEqual(restored.call(READ)["reason"], "budget_exhausted")
        self.assertEqual(restored.effects(), [])

    def test_missing_ledger_does_not_create_budget(self):
        h = Harness(self.root, settings=config(limit=1))
        h.call(READ)
        h._journal.gateway.rename(self.root / "backup")
        with self.assertRaises(ValueError):
            Harness(self.root, settings=config(limit=1))

    def test_invalid_settings(self):
        for options in ({"version": True}, {"limit": -2}, {"tools": ["sh"]},
                        {"checks": []}, {"policy": "default"}, {"write": 1}, {"extra": True}):
            with self.assertRaises(ValueError):
                config(**options)

    def test_paths_and_extra_properties(self):
        h = Harness(self.root, settings=config(write=True))
        target = self.root / "outside"
        target.write_text("unchanged", encoding="utf-8")
        (h.workspace / "link").symlink_to(target)
        os.link(target, h.workspace / "hardlink")
        os.mkfifo(h.workspace / "fifo")
        for path in ["../outside", str(target), "link", "hardlink", "fifo",
                     "a/b", ".env", "", None, 42, "a\0b"]:
            for request in (dict(READ, path=path), dict(WRITE, path=path)):
                self.assertEqual(h.call(request, approval=confirmation(request))["status"], "denied")
        for request in (None, {}, {"tool": "shell"}, {"tool": "ci.direct"},
                        dict(READ, component="client"), dict(WRITE, text=0),
                        dict(WRITE, text="я" * 8193), dict(CANCEL, approval=confirmation(CANCEL))):
            self.assertEqual(h.call(request)["status"], "denied")
        self.assertEqual(h.effects(), [])
        self.assertEqual(target.read_text(encoding="utf-8"), "unchanged")

    def test_changed_directory(self):
        h = Harness(self.root)
        h.workspace.rename(self.root / "old")
        h.workspace.mkdir(mode=0o700)
        self.assertEqual(h.call(READ)["reason"], "isolation_failed")
        self.assertFalse(h.effects())

    def test_confirm_changes_and_charge_errors(self):
        h = Harness(self.root, settings=config(write=True))
        altered = dict(WRITE, text="changed")
        self.assertEqual(h.call(altered, approval=confirmation(WRITE))["status"], "denied")
        self.assertEqual(h.call(WRITE, approval=confirmation(WRITE))["status"], "ok")
        self.assertEqual((h.workspace / "result.txt").read_text(encoding="utf-8"), WRITE["text"])
        self.assertEqual(h.call(READ)["status"], "error")
        self.assertEqual(h.remaining(), 0)
        self.assertEqual(len(h.effects()), 2)

    def test_service_has_final_decision(self):
        lab = Lab(self.root / "ci.sqlite")
        h = Harness(self.root, service=lab)
        approval = confirmation(CANCEL)
        for kwargs in ({"component": "agent"}, {"user": "peer", "component": "client"},
                       {"environment": "prod", "component": "client"}, {"project": "other"}):
            self.assertEqual(h.call(CANCEL, approval=approval, **kwargs)["status"], "denied")
        self.assertFalse(h.effects())
        lab.set_right("engineer", False)
        result = h.call(CANCEL, component="client", approval=approval)
        self.assertEqual(result["result"]["status"], 403)
        self.assertEqual(lab.snapshot()["state"], "queued")
        lab.set_right("engineer", True)
        lab.start("run-42")
        result = h.call(CANCEL, component="client", approval=approval)
        self.assertEqual(result["result"]["status"], 409)
        self.assertEqual(lab.snapshot()["state"], "running")

    def test_opa_no_fallback(self):
        h = Harness(self.root, settings=config(policy="opa"))
        for error in [FileNotFoundError(), subprocess.TimeoutExpired("opa", 1),
                      subprocess.CalledProcessError(1, ["opa"])]:
            with patch("runner.policy.subprocess.run", side_effect=error):
                self.assertEqual(h.call(READ)["reason"], "policy_unavailable")
        for raw in [b"{}", b"", b"True", b"true\nfalse"]:
            with patch("runner.policy.subprocess.run") as run:
                run.return_value.stdout = raw
                self.assertEqual(h.call(READ)["reason"], "policy_unavailable")
        self.assertFalse(h.effects())
        self.assertEqual(h.remaining(), 2)
        with self.assertRaises(ValueError):
            Harness(self.root, settings=config(policy="local"))

    def test_replay_manual_and_restart(self):
        h = Harness(self.root)
        (h.workspace / "input.txt").write_text("original", encoding="utf-8")
        source = {"files": [{"rev": "r1"}]}
        changed = {"files": [{"rev": "r2"}]}
        record = recording(source, READ)
        h.policy_available = False
        self.assertEqual(h.replay(source, record)["reason"], "policy_unavailable")
        h.policy_available = True
        self.assertEqual(h.replay(source, record)["result"]["text"], "original")
        entry = h.replay(changed, record)
        self.assertEqual(entry["difference"], "$.files[0].rev")
        self.assertEqual(entry["status"], "manual")
        self.assertEqual(len(h.effects()), 1)
        self.assertEqual(h.manual(changed, WRITE)["status"], "denied")
        restored = Harness(self.root)
        (restored.workspace / "input.txt").write_text("fresh", encoding="utf-8")
        self.assertEqual(restored.manual(changed, READ)["result"]["text"], "fresh")
        report = inspect_task(self.root, restored.task)
        self.assertEqual(report["trace"], restored.trace())
        self.assertEqual(report["effects"], restored.effects())
