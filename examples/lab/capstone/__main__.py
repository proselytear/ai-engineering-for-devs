"""Итоговый проект. Запускайте команды из доверенного каталога lab."""
import argparse
from pathlib import Path
from subprocess import TimeoutExpired

from verification.manifest import encode

from . import project


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "check", "reuse", "decide", "incident"):
        cmd = commands.add_parser(action)
        cmd.add_argument("directory", type=Path)
        if action != "init":
            cmd.add_argument("name")
        if action == "check":
            cmd.add_argument("--previous")
            cmd.add_argument("--manual", action="store_true")
        if action == "decide":
            cmd.add_argument("--release", required=True)
            cmd.add_argument("--engineer", required=True)
            cmd.add_argument("--reject", action="store_true")
    args = parser.parse_args()
    root = args.directory.resolve()
    try:
        if args.action == "init":
            result = project.initialize(root)
        elif args.action == "check":
            result = project.check(root, args.name, args.previous, args.manual)
        elif args.action == "decide":
            result = project.decide(root, args.name, args.release, args.engineer, args.reject)
        elif args.action == "reuse":
            result = project.reuse(root, args.name)
        else:
            result = project.incident(root, args.name)
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, TimeoutExpired) as exc:
        result = {"passed": False, "error": str(exc)}
    print(encode(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
