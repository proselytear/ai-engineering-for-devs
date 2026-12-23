"""Проверка локального комплекта и учебная поставка без сети."""
import argparse
from pathlib import Path
from subprocess import TimeoutExpired

from . import release
from .manifest import encode, read
from .reviewer import grade


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("test", "decide", "rollout", "rollback", "recover", "status", "review"):
        p = commands.add_parser(action)
        p.add_argument("path", type=Path, help="каталог опыта или файл ответов для review")
        if action == "test":
            p.add_argument("--mutant", choices=["old", "duplicate"], default="good")
        elif action == "decide":
            p.add_argument("--release", required=True)
            p.add_argument("--engineer", required=True)
            p.add_argument("--reject", action="store_true")
        elif action == "rollout":
            p.add_argument("--incident", action="store_true")
    args = parser.parse_args()
    directory = args.path.resolve()
    try:
        if args.action == "test":
            response = release.test(directory, args.mutant)
        elif args.action == "decide":
            response = release.decide(directory, args.release, args.engineer, args.reject)
        elif args.action == "rollout":
            response = release.rollout(directory, args.incident)
        elif args.action == "review":
            response = grade(read(directory))
        elif args.action == "status":
            response = read(directory / "status.json")
        else:
            response = getattr(release, args.action)(directory)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, TimeoutExpired) as exc:
        response = {"passed": False, "error": str(exc)}
    print(encode(response))
    return 0 if response["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
