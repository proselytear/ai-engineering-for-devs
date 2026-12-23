"""Локальные опыты М19, М20 и М21 на вымышленных данных."""
import argparse
from pathlib import Path

from verification.manifest import encode

from . import incident, review, train


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("train", "score", "review", "incident"):
        cmd = commands.add_parser(action)
        cmd.add_argument("directory", type=Path)
        if action == "train":
            cmd.add_argument("--prepare", action="store_true", help="остановиться перед итоговой проверкой")
    args = parser.parse_args()
    try:
        if args.action == "score":
            result = train.score(args.directory)
        else:
            args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
            if args.action == "train":
                result = train.run(args.directory, args.prepare)
            else:
                result = (review if args.action == "review" else incident).run(args.directory)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        result = {"passed": False, "error": str(exc)}
    print(encode(result))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
