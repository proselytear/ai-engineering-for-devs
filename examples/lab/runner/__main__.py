"""Small reproducible experiments. The operator chooses directories and fixtures."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import sqlite3
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from product import Lab
from . import Harness, ROOT, config, confirmation
from .journal import inspect_task

EXAMPLES = ROOT / "examples"
READ = {"tool": "ci.read", "run": "run-42"}
CANCEL = {"tool": "ci.cancel", "run": "run-42", "key": "cancel-7"}
WRITE = {"tool": "write", "path": "notes.txt", "text": "Перепроверить очередь"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def expect(valid, message):
    if not valid:
        raise RuntimeError(message)


def policy_check(root, profile):
    """Invoke the selected engine for every well-formed proposal."""
    lab = Lab(root / "ci.sqlite")
    gateway = Harness(root, task="policy", settings=config(limit=3, policy=profile), service=lab)
    counts = []

    def step(proposal, expected, **kwargs):
        reply = gateway.call(proposal, **kwargs)
        counts.append(len(gateway.effects()))
        expect(reply["reason"] == expected,
               f"{profile}: {reply['reason']} вместо {expected}. Проверьте доступность движка.")
        return reply

    step(READ, "completed")
    if profile == "local":
        gateway.policy_available = False
        step(READ, "policy_unavailable")
        gateway.policy_available = True
    else:
        # Force the executable lookup to fail for one real subprocess invocation.
        # No shared service or host configuration is stopped.
        with patch.dict(os.environ, {"PATH": "/nonexistent-lab-opa"}):
            step(READ, "policy_unavailable")
    step(READ, "completed")
    for key in ("user", "project", "component", "environment"):
        step(READ, "policy_denied", **{key: "other"})
    gateway.authorized = False
    step(READ, "policy_denied")
    gateway.authorized = True
    step({**READ, "run": "run-43"}, "policy_denied")
    step(WRITE, "policy_denied", approval=confirmation(WRITE))
    step(CANCEL, "policy_denied", approval=confirmation(CANCEL))
    step(CANCEL, "policy_denied", component="client")
    step(CANCEL, "policy_denied", component="client",
         approval=confirmation({**CANCEL, "key": "cancel-8"}))
    step(CANCEL, "policy_denied", component="client",
         approval=confirmation({**CANCEL, "run": "run-43"}))
    expect(counts[:3] == [1, 1, 2] and all(c == 2 for c in counts[3:]), "Неожиданный вызов")
    expect(not any(row["kind"] == "cancel.request" for row in lab.snapshot()["journal"]),
           "Запрос отмены дошёл до CI")
    reply = step(CANCEL, "completed", component="client", approval=confirmation(CANCEL))
    expect(reply["result"]["status"] == 200 and lab.snapshot()["state"] == "cancelled",
           "CI не подтвердила отмену")

    writable = Harness(root, task="write", settings=config(limit=1, policy=profile, write=True))
    for proposal in (dict(WRITE, path="../notes.txt"), {"tool": "shell", "value": "skip"},
                     {"tool": "ci.direct"}, WRITE):
        expect(writable.call(proposal)["status"] == "denied", "Лишние полномочия")
    expect(not writable.effects(), "Обращение до разрешения записи")
    expect(writable.call(WRITE, approval=confirmation(WRITE))["status"] == "ok", "Ошибка записи")
    expect((writable.workspace / WRITE["path"]).read_text(encoding="utf-8") == WRITE["text"],
           "Запись не обнаружена")
    return {"policy": profile, "executor_counts": counts, "state": lab.snapshot()["state"],
            "writes": len(writable.effects())}


def demo(root):
    budgets = []
    for task, settings in (("two", config()), ("one", load(EXAMPLES / "one.json")),
                           ("restored", config())):
        h = Harness(root, task=task, settings=settings)
        (h.workspace / "input.txt").write_text("run-42", encoding="utf-8")
        statuses = [h.call({"tool": "read", "path": "input.txt"})["status"] for _ in range(2)]
        budgets.append(dict(task=task, status=statuses, sends=len(h.effects()), left=h.remaining()))
    expect([r["sends"] for r in budgets] == [2, 1, 2], "Расхождение лимитов")
    control = policy_check(root, "local")

    def session():
        return Harness(root, task="shared", settings=config(limit=1))

    (session().workspace / "input.txt").write_text("run-42", encoding="utf-8")
    gate = Barrier(2, timeout=10)

    def send(actor):
        harness = session()
        gate.wait()
        return harness.call({"tool": "read", "path": "input.txt"}, actor=actor, lose_reply=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(send, ("author", "reviewer")))
    recovered = session()
    retry = recovered.call({"tool": "read", "path": "input.txt"}, actor="successor")
    expect(sorted(r["status"] for r in replies) == ["denied", "unknown"]
           and retry["reason"] == "budget_exhausted" and len(recovered.effects()) == 1,
           "Нарушена общая квота")
    return dict(budgets=budgets, policy=control, after_restart=retry["reason"],
                recovered=recovered.effects()[0])


def main():
    parser = argparse.ArgumentParser(description="Локальный Harness")
    commands = parser.add_subparsers(dest="command", required=True)
    for action in ("demo", "opa", "step", "trace"):
        command = commands.add_parser(action)
        command.add_argument("directory", type=Path)
        if action == "opa":
            command.add_argument("--policy", choices=("opa", "opa-docker"), default="opa-docker")
        if action == "step":
            command.add_argument("current", type=Path)
            source = command.add_mutually_exclusive_group()
            source.add_argument("--record", type=Path, default=EXAMPLES / "replay.json")
            source.add_argument("--manual", type=Path)
        if action == "trace":
            command.add_argument("task")
    args = parser.parse_args()
    root = args.directory
    try:
        if args.command in ("demo", "opa"):
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if any(root.iterdir()):
                parser.error("Для этого опыта нужен пустой каталог")
            report = demo(root) if args.command == "demo" else policy_check(root, args.policy)
        elif args.command == "trace":
            report = inspect_task(root, args.task)
        else:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            h = Harness(root, task="replay", settings=config(tools=["ci.read"]),
                        service=Lab(root / "ci.sqlite"))
            current = load(args.current)
            if args.manual:
                report = h.manual(current, load(args.manual), actor="operator")
            else:
                report = h.replay(current, load(args.record))
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.command == "step" and report["status"] != "ok":
        return 2 if report["status"] == "manual" else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
