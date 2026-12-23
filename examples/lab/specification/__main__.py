import argparse
import json
from pathlib import Path

from .audit import ROOT, check


def main():
    parser = argparse.ArgumentParser(description='Сверить задачи и проверки S1 со спецификацией')
    command = parser.add_subparsers(dest='command', required=True).add_parser('check')
    source = command.add_mutually_exclusive_group()
    source.add_argument('--before', action='store_true', help='Проверить исходный черновик')
    source.add_argument('--work', type=Path, help='Каталог со своими tasks.md и checks.md')
    args = parser.parse_args()
    directory = ROOT / 'before' if args.before else args.work or ROOT
    result = check(directory)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
