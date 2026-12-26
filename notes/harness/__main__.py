"""Run from the notes directory with python3 -m harness."""
import argparse
import json
from pathlib import Path
import unittest

from . import run


def main():
    parser = argparse.ArgumentParser(description="Проверка одной редакции требования")
    sub = parser.add_subparsers(dest="command", required=True)
    attempt = sub.add_parser("run", help="выполнить один запуск")
    attempt.add_argument("--feature", choices=["A", "B", "C"], default="B")
    attempt.add_argument("--profile", choices=["manual", "auto"], default="auto")
    attempt.add_argument("--rev", action="append", help="предложение чтения, можно повторить")
    attempt.add_argument("--recipient", default="local")
    attempt.add_argument("--task-id")
    attempt.add_argument("--budget", type=int)
    attempt.add_argument("--work", type=Path)
    attempt.add_argument("--live", action="store_true", help="вызвать локальную Ollama")
    attempt.add_argument("--student", action="store_true", help="подключить правила из start")
    sub.add_parser("check", help="проверить эталонную среду без вызова модели")
    args = parser.parse_args()
    if args.command == "check":
        suite = unittest.defaultTestLoader.loadTestsFromName("harness.test_runtime")
        return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
    try:
        result = run(args.feature, profile=args.profile, live=args.live, proposals=args.rev,
                     budget=args.budget, work=args.work, task_id=args.task_id,
                     recipient=args.recipient, student=args.student)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return {"ok": 0, "denied": 2, "error": 1}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
